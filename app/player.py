"""Serialized, server-side playback control. MPD I/O never runs in SQL transactions."""
import logging
import threading
import time
import uuid
from .activity import record
from .playback_state import PlaybackState, SleepTimer, ReentrantPlayerLock, PlayerError, MPDUnavailable
from .playback_queue import QueueStore, episode, random_candidates
from .announcements import AnnouncementQueue, Speech
from copy import deepcopy

log = logging.getLogger(__name__)
MPD_RECONCILE_SECONDS = 30


class Player:
    def __init__(self, db, mpd, notifications, clock=time.time, media=None, *,
                 tts_transition_delay_ms=0, mpd_queue_cleanup_delay_ms=0, playback_diagnostics=False):
        self.db, self.mpd, self.notifications, self.clock = db, mpd, notifications, clock
        self.media = media
        self.tts_transition_delay_ms = tts_transition_delay_ms
        self.mpd_queue_cleanup_delay_ms = mpd_queue_cleanup_delay_ms
        self.playback_diagnostics = bool(playback_diagnostics or tts_transition_delay_ms or mpd_queue_cleanup_delay_ms)
        self.title_handoff_due = None
        self.title_handoff_song_id = None
        self.playback_probe = None
        self.lock = ReentrantPlayerLock()
        self.runtime = PlaybackState(db, lambda: self.clock())
        self.sleep_timer = SleepTimer(self.runtime.saved, lambda: self.clock())
        self.queue_store = QueueStore(db)
        self.mode = db.get("favorites_only", False)
        self.error = "Verbindung zu MPD wird aufgebaut"
        self.last_song = {}
        self.previous_state = None
        self.previous_elapsed = 0
        self.previous_duration = 0
        self.last_checkpoint = 0
        self.undo = None
        self.stop_event = threading.Event()
        self.thread = None
        self.monitor_wake = threading.Event()
        self.speech = Speech(lambda: self.notifications, self.lock, self.stop_event, lambda: self._read())
        self.announcement_queue = AnnouncementQueue(db, self.saved.get('intro', {}).get('announcement_id'))

    @property
    def announcements(self):
        return self.announcement_queue.jobs

    @property
    def announcement_lock(self):
        return self.announcement_queue.worker_lock

    @property
    def saved(self):
        return self.runtime.saved

    @property
    def status(self):
        return self.runtime.status

    @status.setter
    def status(self, value):
        self.runtime.status = value

    @property
    def status_at(self):
        return self.runtime.status_at

    @status_at.setter
    def status_at(self, value):
        self.runtime.status_at = value

    @property
    def revision(self):
        return self.queue_store.revision

    def _elapsed(self):
        return self.runtime.elapsed()

    def _invalidate_tts(self):
        self.speech.invalidate()
        self._cancel_title_handoff('new_intent')
        self.playback_probe = None

    def _cancel_title_handoff(self, reason):
        if self.title_handoff_due is not None:
            log.info('playback-diag handoff_cancelled reason=%s', reason)
        self.title_handoff_due = None
        self.title_handoff_song_id = None

    def _observe_playback_probe(self, status, song):
        if self.playback_probe is None:
            return
        started, expected_id, offsets = self.playback_probe
        if song.get('id') != expected_id:
            self.playback_probe = None
            return
        now = time.monotonic()
        if now >= started + offsets[0]:
            log.info('playback-diag podcast_sample song_id=%s since_start_ms=%.1f state=%s elapsed_s=%.3f duration_s=%.3f mpd_error=%s',
                     expected_id, (now - started) * 1000, status['state'], status['elapsed'],
                     status['duration'], bool(status['mpd_error']))
            while offsets and now >= started + offsets[0]:
                offsets.pop(0)
            if not offsets:
                self.playback_probe = None

    def _request_tts(self, text):
        return self.speech.request(text)

    def _tts_timeout(self, text, status=None):
        return self.speech.timeout(text, status)

    def _checkpoint_current_mpd_position(self, expected_song):
        """Checkpoint at handoff, but never overwrite a newer external MPD source."""
        status, song = self._read()
        if (status['state'] in ('play', 'pause') and song.get('file')
                and (song.get('file'), song.get('id')) != expected_song):
            # The monitor might not have seen an external MPD client yet.
            log.info('TTS-Übergang verworfen: externe MPD-Quellenänderung')
            self.sync()
            return False
        if (self.saved.get('intro') or not self.saved.get('episode_id') or not self.last_song
                or status['state'] not in ('play', 'pause') or status['mpd_error']):
            return True
        self.status, self.last_song = status, song
        self._checkpoint()
        return True

    def _wait_for_tts_audio(self, url):
        return self.speech.wait_for_audio(url)

    def episode(self, episode_id):
        return episode(self.db, episode_id)

    def queue(self):
        return self.queue_store.items()

    def persist(self):
        self.runtime.persist()

    def remaining(self):
        return self.sleep_timer.remaining()

    def _timer_suspended(self):
        return self.sleep_timer.suspended()

    def state(self):
        with self.lock:
            ep = None
            intro = self.saved.get("intro")
            waiting = self.saved.get('waiting_download')
            current_id = waiting['episode_id'] if waiting else intro["episode_id"] if intro else self.saved["episode_id"]
            if current_id:
                try:
                    ep = self.episode(current_id)
                except PlayerError:
                    pass
            restorable_announcement = bool(intro and intro.get('kind') in ('mode', 'custom'))
            return {**self.status, "phase": "announcement" if intro else "episode",
                    "announcement_kind": intro.get('kind', 'title') if intro else None,
                    "announcement_text": intro.get('text', ep['title'] if ep else '') if intro else '',
                    "waiting_download": bool(waiting),
                    "elapsed": 0 if waiting else intro["position"] if intro else self._elapsed(),
                    "duration": ep["duration"] if (intro or waiting) and ep else intro.get('display_duration', 0) if restorable_announcement else self.status["duration"],
                    "current": ep, "queue": self.queue(), "revision": self.revision,
                    "source_kind": intro["source_kind"] if intro else self.saved.get("source_kind", "remote"),
                    "favorites_only": self.mode, "error": self.error,
                    "undo_available": self.undo is not None,
                    "when_queue_empty": self.saved['when_queue_empty'],
                    "sleep_mode": self.saved['timer_seconds'] > 0 and self.saved['when_queue_empty'] != 'stop',
                    "timer": {"enabled": self.saved["timer_seconds"] > 0,
                              "minutes": self.saved["timer_seconds"] / 60,
                              "remaining": self.remaining(), "run_active": self.saved["run_active"],
                              "suspended": self._timer_suspended()}}

    def _queue_changed(self):
        self.queue_store.changed()
        self.undo = None

    def enqueue(self, episode_id):
        with self.lock:
            ep = self.episode(episode_id)
            if ep['source_type'] == 'web' and self.media and self.media.downloads:
                self.media.downloads.start_download(ep)
            if self.queue_store.contains(episode_id):
                return False
            self.queue_store.append(episode_id)
            self._queue_changed()
            return True

    def reorder(self, ids, revision):
        with self.lock:
            self.queue_store.reorder(ids, revision)
            self._queue_changed()

    def remove(self, episode_id=None):
        with self.lock:
            if self.saved.get('waiting_download', {}).get('episode_id') == episode_id or episode_id is None:
                self.saved.pop('waiting_download', None)
                self.persist()
            self.queue_store.remove(episode_id)
            self._queue_changed()

    def retry(self, episode_id):
        with self.lock:
            ep = self.episode(episode_id)
            if ep['source_type'] == 'web' and self.media and self.media.downloads:
                self.media.downloads.start_download(ep)
            self.queue_store.error(episode_id, "")
            self._queue_changed()

    def sleep_defaults(self):
        return self.db.get('sleep_defaults', {'minutes': 15, 'when_queue_empty': 'random_unheard'})

    def _begin_run(self):
        self.sleep_timer.begin()

    def _restart_sleep_timer(self):
        self.sleep_timer.restart()

    def _freeze(self):
        self.sleep_timer.freeze()

    def _checkpoint(self, *, estimate=False):
        if self.saved.get("intro"):
            return
        episode_id = self.saved["episode_id"]
        if episode_id and self.last_song and self.status["state"] != "error":
            elapsed = self._elapsed() if estimate else self.status.get('elapsed', 0)
            duration = self.status.get("duration", 0)
            self.db.execute("UPDATE episodes SET position=?,duration=CASE WHEN ?>0 THEN ? ELSE duration END WHERE id=?", (elapsed, duration, duration, episode_id))

    def _read(self):
        status, song = self.mpd.snapshot()
        return {"state": status.get("state", "stop"), "elapsed": float(status.get("elapsed", 0)),
                "duration": float(status.get("duration", 0)), "volume": int(status.get("volume", -1)),
                "mpd_error": status.get("error", "")}, song

    def _adopt(self, status, song):
        # External MPD clients may change the song. Never save their position onto the old episode.
        file = song.get("file", "")
        if file and self.last_song and file != self.last_song.get('file'):
            self._invalidate_tts()
        matched = self.db.one("SELECT id FROM episodes WHERE url=? ORDER BY id LIMIT 1", (file,)) if file else None
        if file and file == self.saved.get("source_url") and self.saved["episode_id"]:
            matched = self.db.one("SELECT id FROM episodes WHERE id=?", (self.saved["episode_id"],))
        elif file and self.media and (local_id := self.media.match_url(file)):
            matched = self.db.one("SELECT id FROM episodes WHERE id=?", (local_id,))
        episode_id = matched["id"] if matched else None
        if episode_id != self.saved["episode_id"]:
            # A cancelled announcement restores metadata only; its interrupted
            # source was paused and must not gain any estimated playback time.
            self._checkpoint(estimate=self.previous_state is not None)
            self.saved["episode_id"] = episode_id
            self.saved['activity_run'] = uuid.uuid4().hex
            self.saved["song_id"] = song.get("id")
            self.saved["source_url"] = file
            self.saved["source_kind"] = "local" if self.media and self.media.match_url(file) else "remote"
            self.undo = None
            if episode_id and status["state"] == "play":
                self.db.execute("UPDATE episodes SET last_started=?,completed=0 WHERE id=?", (self.clock(), episode_id))
            self.persist()

    def sync(self):
        with self.lock:
            try:
                status, song = self._read()
                self._observe_playback_probe(status, song)
                if self._sync_download(status, song):
                    return
                if self.saved.get("intro") and self._sync_intro(status, song):
                    self.notifications.publish(self.status["state"])
                    return
                ended = (status["state"] == "stop" and self.previous_state == "play"
                         and self.previous_duration > 0 and self._elapsed() >= self.previous_duration - 2
                         and not status["mpd_error"] and self.saved["episode_id"] is not None
                         and (not song or song.get("file") == self.last_song.get("file")))
                if not ended:
                    self._adopt(status, song)
                else:
                    # MPD may reset elapsed or clear currentsong on EOF. Preserve the final
                    # position before start_episode checkpoints the outgoing episode.
                    status["elapsed"] = self.previous_duration
                    song = self.last_song
                self.status, self.last_song, self.error = status, song, ""
                # Retain an elapsed deadline through outages. The pause is retried until successful.
                expired = self.saved["deadline"] is not None and self.remaining() <= 0
                if expired:
                    if status["state"] == "play":
                        self.mpd.call("pause", 1)
                    self.status["state"] = "pause" if song else "stop"
                    self.saved.update(run_active=False, remaining=0, deadline=None)
                    self._checkpoint()
                    self.persist()
                elif status["state"] == "pause" and self.saved["deadline"] is not None:
                    self._freeze()
                    self.persist()
                elif status["state"] == "play" and self.saved["deadline"] is None:
                    resumed = self.previous_state in ('pause', 'stop')
                    self._begin_run()
                    if resumed:
                        self._restart_sleep_timer()
                    if self.saved["timer_seconds"] > 0:
                        self.saved["deadline"] = self.clock() + self.saved["remaining"]
                    self.persist()
                # A natural end must be observed at the end of the SAME episode, without an MPD error.
                if ended and not expired:
                    ep = self.saved["episode_id"]
                    with self.db.connect() as conn:
                        conn.execute("UPDATE episodes SET completed=1,position=duration WHERE id=?", (ep,))
                        run = self.saved.setdefault('activity_run', uuid.uuid4().hex)
                        record(conn, 'completed', episode_id=ep, target='mpd', key=f'mpd:{ep}:{run}')
                    self._advance(natural=True)
                elif status["mpd_error"] and self.previous_state == "play" and not expired:
                    ep = self.saved["episode_id"]
                    if ep and not self.queue_store.contains(ep):
                        self.queue_store.failed_front(ep, status["mpd_error"])
                        self._queue_changed()
                    self.error = "MPD konnte die aktuelle Episode nicht abspielen."
                    self._advance(natural=True)
                elif status["state"] == "stop" and self.saved["run_active"]:
                    self._freeze()
                    self.saved["run_active"] = False
                    self.persist()
                if self.clock() - self.last_checkpoint >= 5 and self.status["state"] in ("play", "pause"):
                    self._checkpoint()
                    self.last_checkpoint = self.clock()
                self.previous_state = self.status["state"]
                self.previous_elapsed = self.status["elapsed"]
                self.previous_duration = self.status["duration"]
            except Exception as exc:
                self._cancel_title_handoff('mpd_read_failed')
                self.playback_probe = None
                self.status["state"] = "error"
                self.error = str(exc) if isinstance(exc, PlayerError) else "MPD nicht erreichbar oder Befehl fehlgeschlagen"
                log.warning("MPD-Abgleich oder Wiedergabeübergang fehlgeschlagen", exc_info=True)
            self.notifications.publish(self.status["state"])

    def _sync_download(self, status, song):
        waiting = self.saved.get('waiting_download')
        if not waiting:
            return False
        # An external/manual resume wins over the pending automatic handoff.
        if status['state'] == 'play':
            self.saved.pop('waiting_download', None)
            self.persist()
            return False
        self.status, self.last_song = status, song
        self.status['state'] = 'pause'
        self.error = ''
        id_ = waiting['episode_id']
        task = self.db.one('SELECT state FROM downloads WHERE episode_id=?', (id_,))
        if not self.db.one('SELECT 1 FROM episodes WHERE id=?', (id_,)):
            self.saved.pop('waiting_download', None)
            self.persist()
            return False
        if task and task['state'] == 'ready':
            self.saved.pop('waiting_download', None)
            self.start_episode(id_, from_start=waiting.get('from_start', False), restart_timer=False)
        elif not task or task['state'] in ('failed', 'error', 'cancelled', 'deleted', 'missing'):
            self.saved.pop('waiting_download', None)
            self.queue_store.error(id_, "Download fehlgeschlagen oder abgebrochen")
            self._queue_changed()
            self._advance(natural=True)
        self.persist()
        return True

    def start_episode(self, episode_id, from_start=False, *, announce=True, position_override=None, restart_timer=False, freeze_timer=False, title_handoff=False):
        with self.lock:
            self._invalidate_tts()
            if self.saved.get('intro', {}).get('kind') in ('mode', 'custom'):
                self._interrupt_announcement()
            self._checkpoint()
            ep = self.episode(episode_id)
            downloads = self.media.downloads if self.media else None
            if ep['source_type'] == 'web' and downloads:
                task = downloads.start_download(ep)
                if task['state'] != 'ready':
                    if self.status['state'] == 'play': self.mpd.call('pause', 1)
                    self._freeze()
                    if restart_timer: self._restart_sleep_timer()
                    self.saved['waiting_download'] = {'episode_id': episode_id, 'from_start': from_start}
                    self.saved['run_active'] = False
                    self.status['state'] = 'pause'
                    self.error = ''
                    self.persist()
                    return
            self.saved.pop('waiting_download', None)
            position = position_override if position_override is not None else (0 if from_start or ep["completed"] else ep["position"])
            source_url, source_kind = ep["url"], "remote"
            if self.media:
                try:
                    source_url, source_kind = self.media.playback_url(ep)
                except ValueError as exc:
                    raise PlayerError(str(exc)) from exc
            # The HTTP call must not block API controls or the MPD monitor.
            # A command arriving during generation invalidates this handoff.
            expected_song = (self.last_song.get('file'), self.last_song.get('id'))
            audio_url, current = self._request_tts(ep['title']) if announce else (None, True)
            if not current:
                return
            # MPD may have advanced while the URL was being generated. Keep the
            # outgoing podcast's *actual* position, not the pre-request sample.
            if announce:
                try:
                    if not self._checkpoint_current_mpd_position(expected_song):
                        return
                except Exception:
                    log.warning('MPD-Position vor TTS-Wechsel konnte nicht gelesen werden', exc_info=True)
            # Automatic transitions retain their deadline, including TTS generation.
            # A manual wake action instead starts a new period at confirmed playback.
            if not restart_timer and self.saved["deadline"] is not None and self.remaining() <= 0:
                if self.status["state"] == "play":
                    self.mpd.call("pause", 1)
                self._freeze()
                self.saved.update(run_active=False, remaining=0)
                self.status["state"] = "pause" if self.last_song else "stop"
                self.persist()
                return
            def start_source(url, at=None):
                options = {'cleanup_delay_ms': self.mpd_queue_cleanup_delay_ms} if title_handoff and self.mpd_queue_cleanup_delay_ms else {}
                started = time.monotonic()
                song_id = self.mpd.start(url, position if at is None else at, **options)
                status, song = self._read()
                # MPD may still be buffering. Do not mark started before observing play.
                end = time.monotonic() + 2
                while status["state"] != "play" and not status["mpd_error"] and time.monotonic() < end:
                    time.sleep(.1)
                    status, song = self._read()
                if status["state"] != "play" or status["mpd_error"]:
                    raise PlayerError("MPD konnte die Episode nicht starten")
                if title_handoff and self.playback_diagnostics:
                    log.info('playback-diag podcast_play_observed song_id=%s since_start_ms=%.1f elapsed_s=%.3f',
                             song_id, (time.monotonic() - started) * 1000, status['elapsed'])
                    self.playback_probe = (started, song_id, [.25, .5, 1, 2, 3])
                    self.monitor_wake.set()
                return song_id, status, song

            if audio_url:
                try:
                    song_id, status, song = start_source(audio_url, 0)
                    status, song = self._wait_for_tts_audio(audio_url)
                except Exception as exc:
                    log.warning('Titelansage nicht abspielbar (%s); Episode wird direkt gestartet', 'MPD-Audiodauer 0 Sekunden' if '0 Sekunden' in str(exc) else type(exc).__name__)
                else:
                    timeout = self._tts_timeout(ep['title'], status)
                    self.saved.update(episode_id=None, song_id=song_id, source_url=audio_url, source_kind='announcement',
                        intro={'episode_id': episode_id, 'position': position, 'source_kind': source_kind,
                               'restart_timer': restart_timer, 'freeze_timer': freeze_timer,
                               'url': audio_url, 'timeout_remaining': timeout, 'timeout_at': self.clock() + timeout})
                    if restart_timer:
                        self._restart_sleep_timer()
                    self.undo = None
                    self.status, self.last_song, self.error = status, song, ''
                    self.previous_state, self.previous_elapsed, self.previous_duration = status['state'], status['elapsed'], status['duration']
                    self.persist()
                    self.notifications.publish('play')
                    return
            try:
                try:
                    song_id, status, song = start_source(source_url)
                except Exception:
                    if source_kind != "local" or not ep["url"] or ep.get("source_type") == "web":
                        raise
                    # A missing file or an unreachable local source must not prevent
                    # streaming a feed episode. Keep its identity and saved position.
                    self.mpd.snapshot()
                    source_url, source_kind = ep["url"], "remote"
                    song_id, status, song = start_source(source_url)
            except Exception as exc:
                try:
                    self.mpd.snapshot()
                except Exception as connection_error:
                    raise MPDUnavailable("MPD ist nicht erreichbar. Warteschlange bleibt unverändert.") from connection_error
                raise PlayerError("Episode konnte nicht gestartet werden") from exc
            self.saved.pop("intro", None)
            self._begin_run()
            if restart_timer:
                self._restart_sleep_timer()
            if self.saved["deadline"] is None and self.saved["timer_seconds"]:
                self.saved["deadline"] = self.clock() + self.saved["remaining"]
            self.saved.update(episode_id=episode_id, song_id=song_id, source_url=source_url, source_kind=source_kind)
            self.saved['activity_run'] = uuid.uuid4().hex
            self.db.execute("UPDATE episodes SET last_started=?,completed=0,position=? WHERE id=?", (self.clock(), position, episode_id))
            if self.queue_store.contains(episode_id):
                self.queue_store.remove(episode_id)
                self._queue_changed()
            self.undo = None
            self.status, self.last_song, self.error = status, song, ""
            self.previous_state = "play"
            self.previous_elapsed, self.previous_duration = status["elapsed"], status["duration"]
            self.persist()
            self.notifications.publish("play")

    def _sync_intro(self, status, song):
        intro = self.saved['intro']
        file = song.get('file', '')
        if (intro.get('kind') in ('mode', 'custom') and intro.get('restoring')
                and (not file or file in (intro['url'], intro['resume']['song'].get('file')))):
            # A restore may have selected the original source before a connection failed.
            # Complete it instead of mistaking our own selection for an external change.
            self._finish_announcement()
            return True
        if file and (file != intro['url'] or (self.title_handoff_due is not None
                     and song.get('id') and song['id'] != self.title_handoff_song_id)):
            self._cancel_title_handoff('external_source')
            # Another MPD client selected a source. Cancel the pending transition.
            if intro.get('kind') in ('mode', 'custom'):
                if intro.get('kind') == 'custom':
                    self._cancel_announcements()
                self._restore_announcement_metadata(intro)
                # The external source also supersedes any interrupted title announcement.
            self.saved.pop('intro', None)
            self.previous_state = None
            self.persist()
            return False
        if intro.get('kind') == 'custom' and intro.get('waiting_next'):
            self.status, self.last_song, self.error = status, song, ''
            self.announcement_queue.wake.set()
            return True
        self.status, self.last_song, self.error = status, song, ''
        if status['state'] == 'play' and self.previous_state == 'pause' and intro.get('kind') != 'custom':
            self._restart_sleep_timer()
        expired = self.saved['deadline'] is not None and self.remaining() <= 0
        if expired:
            if status['state'] == 'play':
                self.mpd.call('pause', 1)
            self.status['state'] = 'pause' if song else 'stop'
            self.saved.update(run_active=False, remaining=0, deadline=None)
        if self.status['state'] != 'play' and intro['timeout_at'] is not None:
            intro['timeout_remaining'] = max(0, intro['timeout_at'] - self.clock())
            intro['timeout_at'] = None
        if self.status['state'] == 'pause' and self.saved['deadline'] is not None:
            self._freeze()
        if self.title_handoff_due is not None:
            if expired or status['state'] != 'stop' or status['mpd_error'] or (
                    song.get('id') and song['id'] != self.title_handoff_song_id):
                self._cancel_title_handoff('mpd_state_changed_or_timer_expired')
            elif self.stop_event.is_set():
                self._cancel_title_handoff('shutdown')
                return True
            elif time.monotonic() >= self.title_handoff_due:
                log.info('playback-diag handoff_delay_elapsed delay_ms=%d', self.tts_transition_delay_ms)
                self.title_handoff_due = self.title_handoff_song_id = None
                self._finish_intro(title_handoff=True)
                return True
            else:
                return True
        if status['mpd_error'] and not expired:
            if intro.get('kind') == 'custom':
                self._end_announcement_job(intro.get('announcement_id'), 'failed', 'MPD konnte die Ansage nicht abspielen')
            log.warning('Ansage mit MPD-Fehler beendet; Wiedergabeübergang wird ausgeführt')
            self._finish_intro()
            return True
        # An accepted custom queue can finish its interrupted handoff after restart.
        ended = status['state'] == 'stop' and (self.previous_state == 'play' or (intro.get('kind') == 'custom' and self.previous_state is None))
        if status['state'] == 'play' and not expired:
            if intro['timeout_at'] is None:
                intro['timeout_at'] = self.clock() + intro['timeout_remaining']
            if intro.get('kind') not in ('mode', 'custom') and not intro.get('restart_timer') and not intro.get('freeze_timer') and self.saved['run_active'] and self.saved['timer_seconds'] and self.saved['deadline'] is None:
                self.saved['deadline'] = self.clock() + self.saved['remaining']
            if self.clock() >= intro['timeout_at']:
                if intro.get('kind') == 'custom':
                    self._end_announcement_job(intro.get('announcement_id'), 'failed', 'Zeitlimit der Ansage erreicht')
                log.warning('Zeitlimit der Ansage erreicht; Wiedergabeübergang wird ausgeführt')
                self._finish_intro()
                return True
        if ended and not expired:
            title = intro.get('kind', 'title') == 'title'
            if title and self.playback_diagnostics:
                log.info('playback-diag title_ended song_id=%s previous_elapsed_s=%.3f duration_s=%.3f',
                         song.get('id', self.saved.get('song_id')), self.previous_elapsed, self.previous_duration)
            if title and self.tts_transition_delay_ms:
                self.title_handoff_due = time.monotonic() + self.tts_transition_delay_ms / 1000
                self.title_handoff_song_id = song.get('id') or self.saved.get('song_id')
                self.previous_state = 'stop'
                self.persist()
                self.monitor_wake.set()
                log.info('playback-diag handoff_delay_started delay_ms=%d', self.tts_transition_delay_ms)
            else:
                self._finish_intro(title_handoff=title)
            return True
        self.previous_state = self.status['state']
        self.previous_elapsed, self.previous_duration = status['elapsed'], status['duration']
        self.persist()
        return True

    def _finish_intro(self, *, title_handoff=False):
        intro = self.saved['intro']
        if intro.get('kind') in ('mode', 'custom'):
            self._finish_announcement()
            return
        if self.status['state'] in ('play', 'pause'):
            self.mpd.call('stop')
        self.saved.pop('intro')
        self.saved.update(episode_id=None, song_id=None, source_url=None)
        self.status.update(state='stop', elapsed=0, duration=0)
        self.last_song = {}
        self.previous_state = 'stop'
        self.persist()
        try:
            self.start_episode(intro['episode_id'], announce=False, position_override=intro['position'],
                               restart_timer=intro.get('restart_timer', False), title_handoff=title_handoff)
        except MPDUnavailable:
            raise
        except PlayerError:
            if self.db.one('SELECT 1 FROM episodes WHERE id=?', (intro['episode_id'],)):
                self.queue_store.failed_front(intro["episode_id"], "Episode konnte nicht gestartet werden")
                self._queue_changed()
            self._advance(natural=True, restart_timer=intro.get('restart_timer', False))

    def random_episode(self, exclude=()):
        candidates = random_candidates(self.db, favorites_only=self.mode,
            selection=self.saved['when_queue_empty'], exclude=exclude,
            current=self.saved["episode_id"], limit=1, full=True)
        return candidates[0] if candidates else None

    def _advance(self, natural=False, *, restart_timer=False, freeze_timer=False):
        failures = []
        def timer_expired():
            if restart_timer or self.saved["deadline"] is None or self.remaining() > 0:
                return False
            if self.status["state"] == "play":
                self.mpd.call("pause", 1)
            self._freeze()
            self.saved.update(run_active=False, remaining=0)
            self.status["state"] = "pause"
            self.persist()
            return True
        if timer_expired():
            return
        for ep in self.queue():
            if timer_expired():
                return
            if ep["queue_error"]:
                failures.append(ep["id"])
                continue
            try:
                self.start_episode(ep["id"], restart_timer=restart_timer, freeze_timer=freeze_timer)
                return
            except MPDUnavailable:
                raise
            except PlayerError:
                self.queue_store.error(ep["id"], "Episode konnte nicht gestartet werden")
                self._queue_changed()
                failures.append(ep["id"])
        # Natural EOF and explicit Next share the same queue-then-random policy.
        for _ in range(5 if self.saved['when_queue_empty'] != 'stop' else 0):
            if timer_expired():
                return
            ep = self.random_episode(failures)
            if not ep:
                break
            try:
                self.start_episode(ep["id"], from_start=True, restart_timer=restart_timer, freeze_timer=freeze_timer)
                return
            except MPDUnavailable:
                raise
            except PlayerError:
                failures.append(ep["id"])
        if not natural:
            raise PlayerError("Keine abspielbare Episode vorhanden")
        self.saved["run_active"] = False
        self._freeze()
        self.persist()
        self.status["state"] = "stop"
        self.error = ""

    def random_enabled(self, enabled):
        with self.lock:
            self.saved['when_queue_empty'] = self.sleep_defaults()['when_queue_empty'] if enabled else 'stop'
            self.persist()

    def next(self):
        with self.lock:
            self._invalidate_tts()
            if self.saved['timer_seconds'] > 0 and self.remaining() <= 0:
                return
            if self.saved.get('intro', {}).get('kind') in ('mode', 'custom'):
                self._interrupt_announcement()
            if self.saved.get("intro"):
                self.saved['intro']['restart_timer'] = False
                self._finish_intro()
                return
            snapshot = {"episode_id": self.saved["episode_id"], "position": self.status["elapsed"],
                        "queue": self.queue(), "playing": self.status["state"] == "play"}
            timer_before = {key: self.saved[key] for key in ('remaining', 'deadline')}
            self._freeze()
            try:
                self._advance(restart_timer=False, freeze_timer=True)
            except Exception:
                self.saved.update(timer_before)
                self.persist()
                raise
            snapshot["revision"] = self.revision
            self.undo = snapshot if snapshot["episode_id"] else None

    def undo_next(self):
        with self.lock:
            self._invalidate_tts()
            if not self.undo or self.undo["revision"] != self.revision:
                raise PlayerError("Keine unveränderte Überspringaktion zum Rückgängigmachen")
            old = self.undo
            displaced = self.saved["episode_id"]
            self.start_episode(old["episode_id"], restart_timer=True)
            self.seek(old["position"])
            wanted = [r for r in old["queue"] if r["id"] != old["episode_id"]]
            if displaced and displaced != old["episode_id"] and displaced not in [r["id"] for r in wanted]:
                wanted.insert(0, {"id": displaced, "queue_error": ""})
            self.queue_store.replace(wanted)
            self._queue_changed()
            if not old["playing"]:
                self.pause()

    def command(self, action, *, timer='keep', when_queue_empty='keep', episode_id=None, from_start=False):
        """Execute a remote/UI command and optional run timer under the same lock.

        Manual API start/resume restarts the selected period; Next retains remaining time. UI resume uses
        timer=preserve; timer=default selects the configured sleep duration. Repeated Play while already playing remains a no-op.
        """
        with self.lock:
            waiting = self.saved.get('waiting_download')
            if waiting and action in ('pause', 'toggle', 'normal', 'next', 'episode'):
                self.saved.pop('waiting_download', None)
                if action == 'next':
                    self.queue_store.error(waiting["episode_id"], "Manuell übersprungen")
                self.persist()
                if action in ('pause', 'toggle'):
                    return
            self.sync()
            self._require_mpd()
            if action == 'normal':
                if self.status['state'] == 'play' or self.title_handoff_due is not None:
                    self.pause()
                self.timer(0)
                self.saved['when_queue_empty'] = 'stop'
                self.persist()
                return
            sleep = action == 'sleep'
            toggles_pause = action == 'toggle' and self.title_handoff_due is not None
            starts = sleep or action in ('episode', 'next') or (action in ('play', 'toggle') and self.status['state'] != 'play' and not toggles_pause)
            timer_keys = ('timer_seconds', 'remaining', 'deadline', 'preset_pending', 'when_queue_empty')
            before = {k: self.saved[k] for k in timer_keys if k in self.saved}
            if starts and (timer == 'default' or sleep):
                self.timer(self.sleep_defaults()['minutes'] * 60)
            if starts and (when_queue_empty != 'keep' or sleep):
                self.saved['when_queue_empty'] = self.sleep_defaults()['when_queue_empty'] if sleep or when_queue_empty == 'default' else when_queue_empty
                self.persist()
            try:
                if sleep:
                    self.play()
                elif action == 'episode':
                    self.start_episode(episode_id, from_start, restart_timer=True)
                elif action in ('play', 'toggle'):
                    if action == 'toggle' and (self.status['state'] == 'play' or self.title_handoff_due is not None):
                        self.pause()
                    else:
                        self.play(restart_timer=timer != 'preserve' or (self.saved['timer_seconds'] > 0 and self.remaining() <= 0))
                else:
                    {'pause': self.pause, 'next': self.next, 'undo': self.undo_next}[action]()
            except Exception:
                if starts and (timer == 'default' or when_queue_empty != 'keep' or sleep):
                    for key in timer_keys:
                        self.saved.pop(key, None)
                    self.saved.update(before)
                    self.persist()
                raise

    def _require_mpd(self):
        if self.status['state'] == 'error':
            raise MPDUnavailable(self.error or 'MPD ist nicht erreichbar')

    def seek_to(self, position=None, offset=None):
        with self.lock:
            self.sync()
            self._require_mpd()
            # The command uses the freshly read MPD sample, not the display estimate.
            intro = self.saved.get('intro')
            elapsed = intro['position'] if intro else self.status['elapsed']
            target = position if position is not None else elapsed + offset
            self.seek(target)

    def set_volume(self, value, *, relative=False):
        with self.lock:
            self.sync()
            self._require_mpd()
            if self.status['volume'] < 0:
                raise PlayerError('MPD stellt keine regelbare Lautstärke bereit', code='mixer_unavailable')
            self.volume(self.status['volume'] + value if relative else value)

    def play(self, *, restart_timer=True):
        with self.lock:
            self._invalidate_tts()
            self.sync()
            if self.status["state"] == "error":
                raise PlayerError(self.error)
            if self.status["state"] == "play":
                return
            if self.saved.get('intro'):
                if self.status['state'] == 'pause' and self.last_song:
                    self.mpd.call('pause', 0)
                    if restart_timer:
                        self._restart_sleep_timer()
                    self.sync()
                elif self.status['state'] == 'stop':
                    if restart_timer:
                        self._restart_sleep_timer()
                    self._finish_intro()
                return
            if self.status["state"] == "pause" and self.last_song:
                self.mpd.call("pause", 0)
                self._begin_run()
                if restart_timer:
                    self._restart_sleep_timer()
                if self.saved["timer_seconds"]:
                    self.saved["deadline"] = self.clock() + self.saved["remaining"]
                self.persist()
                self.sync()
            elif self.saved.get('episode_id') and (self.saved['when_queue_empty']=='stop' or not self.episode(self.saved['episode_id'])['completed']):
                self.start_episode(self.saved['episode_id'], restart_timer=restart_timer)
            else:
                self._advance(restart_timer=restart_timer)

    def pause(self):
        with self.lock:
            pending = self.title_handoff_due is not None
            self._invalidate_tts()
            if pending:
                # The title has ended; there is no playing MPD song to pause.
                self._freeze()
                self.persist()
                self.notifications.publish('stop')
                return
            self.mpd.call("pause", 1)
            self.sync()
            self._checkpoint()

    def toggle(self):
        with self.lock:
            self.sync()
            self.pause() if self.status["state"] == "play" or self.title_handoff_due is not None else self.play()

    def seek(self, position):
        with self.lock:
            if self.title_handoff_due is None:
                self._invalidate_tts()
            if self.saved.get('intro'):
                intro = self.saved['intro']
                if intro.get('kind') in ('mode', 'custom') and not intro['resume']['song']:
                    raise PlayerError('Keine aktive Episode')
                duration = self.episode(intro['episode_id'])['duration'] if intro['episode_id'] else intro.get('display_duration', 0)
                intro['position'] = max(0, min(position, duration)) if duration else max(0, position)
                if intro.get('kind') in ('mode', 'custom'):
                    original_intro = intro['resume']['playback'].get('intro')
                    if original_intro:
                        original_intro['position'] = intro['position']
                    else:
                        intro['resume']['status']['elapsed'] = intro['position']
                self.persist()
                return
            if not self.last_song:
                raise PlayerError("Keine aktive Episode")
            duration = self.status["duration"]
            position = max(0, min(position, duration)) if duration else max(0, position)
            self.mpd.call("seekcur", str(position))
            self.status["elapsed"] = position
            self.status_at = self.clock()
            self._checkpoint()
            self.previous_elapsed = position

    def volume(self, value):
        with self.lock:
            self.mpd.call("setvol", max(0, min(100, value)))
            self.status["volume"] = max(0, min(100, value))

    def set_mode(self, favorite):
        with self.lock:
            changed = self.mode != favorite
            self.mode = favorite
            self.db.put("favorites_only", favorite)
            if changed:
                self._invalidate_tts()
                try:
                    self._announce_mode('Favoriten' if favorite else 'Normal')
                except Exception:
                    # A failed announcement must not undo the successfully changed mode.
                    self.sync()
                    log.warning('Modusansage nicht verfügbar; Modus wurde trotzdem geändert', exc_info=True)

    def _restore_announcement_metadata(self, intro):
        """Restore identities without checkpointing announcement seconds onto an episode."""
        resume = intro['resume']
        self.saved.pop('intro', None)
        self.saved.update(deepcopy(resume['playback']))
        self.status, self.last_song = dict(resume['status']), dict(resume['song'])

    def _interrupt_announcement(self):
        # A manual episode change must not briefly resume the old podcast first.
        intro = self.saved['intro']
        self.mpd.call('stop')
        if intro.get('kind') == 'custom':
            self._cancel_announcements()
        self._restore_announcement_metadata(intro)
        self.previous_state = self.status['state']
        self.persist()

    def announcement_status(self, id_=None):
        with self.lock:
            return self.announcement_queue.status(id_)

    def announce(self, text):
        with self.lock:
            settings = getattr(self.notifications, 'settings', None)
            if settings is not None and hasattr(settings, 'tts_audio_url') and not settings.tts_audio_url:
                raise PlayerError('TTS_AUDIO_URL ist nicht konfiguriert', code='tts_not_configured', status_code=503)
            return self.announcement_queue.enqueue(text)

    def _end_announcement_job(self, id_, state='done', error=''):
        self.announcement_queue.finish(id_, state, error)

    def _cancel_announcements(self):
        self.announcement_queue.cancel()

    def process_announcements(self):
        # One worker generates speech; the MPD monitor and API controls keep running.
        if not self.announcement_lock.acquire(blocking=False):
            return False
        job = None
        try:
            with self.lock:
                intro = self.saved.get('intro')
                if intro and not (intro.get('kind') == 'custom' and intro.get('waiting_next')):
                    return False
                job = self.announcement_queue.next_queued()
                if job is None:
                    return False
                job['state'] = 'generating'
                self.announcement_queue.save()
            try:
                audio = self.notifications.title_audio(job['text'])
                if not audio:
                    raise PlayerError('Keine TTS-Audiodatei erhalten. TTS_AUDIO_URL prüfen.', code='tts_unavailable', status_code=502)
                with self.lock:
                    if self.stop_event.is_set():
                        if job['state'] == 'generating':
                            job['state'] = 'queued'
                            self.announcement_queue.save()
                        return False
                    if job['state'] == 'cancelled':
                        return True
                    self.sync()
                    self._require_mpd()
                    intro = self.saved.get('intro')
                    if intro and not (intro.get('kind') == 'custom' and intro.get('waiting_next')):
                        job['state'] = 'queued'
                        self.announcement_queue.save()
                        return False
                    job['state'] = 'playing'
                    self.announcement_queue.save()
                    self._start_announcement(job['text'], audio, kind='custom', strict=True, job_id=job['id'])
            except Exception as exc:
                with self.lock:
                    # A concurrent manual source change wins over generated audio.
                    if job['state'] != 'cancelled':
                        job.update(state='failed', error=str(exc) if isinstance(exc, PlayerError) else 'Ansage konnte nicht erzeugt oder abgespielt werden', finished=time.time())
                        self.announcement_queue.save()
                    intro = self.saved.get('intro', {})
                    if intro.get('waiting_next') and not self.announcement_queue.has_pending():
                        self._finish_announcement()
                log.warning('Ansage fehlgeschlagen', exc_info=True)
            return True
        finally:
            self.announcement_lock.release()

    def start_announcement_worker(self):
        self.announcement_queue.start(self.process_announcements, self.stop_event)

    def _announce_mode(self, text):
        if (self.announcement_lock.locked() or self.saved.get('intro', {}).get('kind') == 'custom'
                or self.announcement_queue.has_pending()):
            # Mode changes still speak, but join an existing announcement batch.
            self.announce(text)
            return
        audio, current = self._request_tts(text)
        if not current or not audio:
            return
        self._start_announcement(text, audio, kind='mode')

    def _start_announcement(self, text, audio, *, kind, strict=False, job_id=None):
        if kind == 'custom':
            self._invalidate_tts()
        self.sync()
        self._require_mpd()
        current = self.saved.get('intro')
        display = self.state()
        if current and current.get('kind') in ('mode', 'custom'):
            # Repeated mode changes replace the speech, never stack return contexts.
            resume = deepcopy(current['resume'])
        else:
            self._checkpoint()
            resume = {'playback': {k: deepcopy(self.saved[k]) for k in
                      ('episode_id', 'song_id', 'source_url', 'source_kind', 'activity_run', 'intro') if k in self.saved},
                      'status': dict(self.status), 'song': dict(self.last_song)}
        was_playing = self.status['state'] == 'play'
        self._freeze()
        original_intro = resume['playback'].get('intro')
        if original_intro and original_intro['timeout_at'] is not None:
            original_intro['timeout_remaining'] = max(0, original_intro['timeout_at'] - self.clock())
            original_intro['timeout_at'] = None
        timeout = self._tts_timeout(text)
        intro = {'kind': kind, 'text': text, 'announcement_id': job_id, 'episode_id': display['current']['id'] if display['current'] else None,
                 'position': display['elapsed'], 'display_duration': display['duration'],
                 'source_kind': display['source_kind'], 'url': audio, 'resume': resume,
                 'timeout_remaining': timeout, 'timeout_at': self.clock() + timeout}
        self.saved['intro'] = intro
        # Persist the return context before touching the MPD playlist.
        self.persist()
        try:
            # The return context is already durable if pausing or the next read fails.
            if was_playing:
                self.mpd.call('pause', 1)
                paused, paused_song = self._read()
                if (not current or current.get('kind') not in ('mode', 'custom')) and paused_song:
                    resume['status']['elapsed'] = paused['elapsed']
                    resume['song'] = paused_song
                    if not current:
                        intro['position'] = paused['elapsed']
                    self.persist()
            self.mpd.start(audio, 0)
            status, song = self._wait_for_tts_audio(audio)
            intro['timeout_remaining'] = self._tts_timeout(text, status)
            intro['timeout_at'] = self.clock() + intro['timeout_remaining']
        except Exception as exc:
            if strict and job_id:
                self._end_announcement_job(job_id, 'failed', 'MPD konnte die Ansage nicht abspielen')
            log.warning('TTS-Abspielen fehlgeschlagen (Typ: %s)', type(exc).__name__)
            try:
                self._finish_announcement()
            except Exception as restore_error:
                if strict:
                    raise MPDUnavailable('Ansage fehlgeschlagen; Wiederherstellung der Wiedergabe steht noch aus') from restore_error
                raise
            if strict:
                raise PlayerError('MPD konnte die Ansage nicht starten', code='announcement_failed', status_code=502) from exc
            log.warning('Ansage konnte nicht gestartet werden; vorherige Wiedergabe wiederhergestellt')
            return
        self.status, self.last_song, self.error = status, song, ''
        self.previous_state, self.previous_elapsed, self.previous_duration = status['state'], status['elapsed'], status['duration']
        self.persist()
        self.notifications.publish('play')

    def _finish_announcement(self):
        intro = self.saved['intro']
        if intro.get('kind') == 'custom' and not intro.get('restoring'):
            self._end_announcement_job(intro.get('announcement_id'))
            if self.announcement_queue.has_pending():
                if self.status['state'] in ('play', 'pause'):
                    self.mpd.call('stop')
                intro.update(waiting_next=True, timeout_at=None)
                self.status, self.last_song = self._read()
                self.previous_state = self.status['state']
                self.persist()
                self.announcement_queue.wake.set()
                return
        resume = intro['resume']
        wanted = resume['status']['state']
        source = resume['song'].get('file')
        # Keep the context persisted until MPD restoration succeeds, for outage retries.
        intro['restoring'] = True
        self.persist()
        if source and wanted in ('play', 'pause'):
            if 'restore_song_id' not in intro:
                # Do not reload/reseek on each monitor tick while MPD buffers.
                intro['restore_song_id'] = self.mpd.start(source, resume['status']['elapsed'], paused=wanted == 'pause')
                intro['restore_timeout_at'] = self.clock() + 120
                self.persist()
            song_id = intro['restore_song_id']
            status, song = self._read()
            if status['mpd_error']:
                intro.pop('restore_song_id', None)
                self.persist()
                raise PlayerError('MPD konnte die Episode nach der Ansage nicht fortsetzen: ' + status['mpd_error'])
            if status['state'] != wanted or song.get('file') != source or song.get('id') != song_id:
                if self.clock() >= intro['restore_timeout_at']:
                    intro.pop('restore_song_id', None)
                    self.persist()
                    raise PlayerError('Zeitlimit beim Fortsetzen nach der Ansage erreicht')
                # Buffering is a transition, not a disconnected MPD. Keep the
                # return context and frozen timer until the source is confirmed.
                self.status, self.last_song, self.error = status, song, ''
                self.persist()
                return
        else:
            self.mpd.call('clear')
            song_id = None
            status, song = self._read()
        self._restore_announcement_metadata(intro)
        self.saved['song_id'] = song_id
        if not song and not self.saved.get('intro'):
            self.saved.update(episode_id=None, source_url=None)
        original_intro = self.saved.get('intro')
        if original_intro:
            original_intro['timeout_at'] = self.clock() + original_intro['timeout_remaining'] if wanted == 'play' else None
        self.saved['deadline'] = (self.clock() + self.saved['remaining']
                                  if wanted == 'play' and self.saved['timer_seconds'] and self.saved['run_active'] and not self._timer_suspended() else None)
        self.status, self.last_song, self.error = status, song, ''
        self.previous_state, self.previous_elapsed, self.previous_duration = status['state'], status['elapsed'], status['duration']
        self.persist()
        self.notifications.publish(status['state'])

    def timer(self, seconds=None, extend=0):
        with self.lock:
            self.sleep_timer.configure(self.status["state"], seconds, extend)
            self.persist()

    def delete_episodes(self, ids):
        with self.lock:
            self._invalidate_tts()
            if self.saved.get('waiting_download', {}).get('episode_id') in ids:
                self.saved.pop('waiting_download', None)
            if self.saved["episode_id"] in ids or self.saved.get("intro", {}).get("episode_id") in ids:
                if self.saved.get('intro', {}).get('kind') == 'custom':
                    self._cancel_announcements()
                self.mpd.call("stop")
                self._freeze()
                self.saved.pop("intro", None)
                self.saved.update(episode_id=None, song_id=None, run_active=False)
                self.status.update(state="stop", elapsed=0, duration=0)
                self.last_song = {}
                self.previous_state = "stop"
                self.persist()
                self.notifications.publish("stop")
            with self.db.connect() as db:
                db.executemany("DELETE FROM episodes WHERE id=?", [(i,) for i in ids])
            self._queue_changed()

    def start_monitor(self):
        events = getattr(self.mpd, 'start_events', None)
        if events:
            events(self.monitor_wake.set)
        def loop():
            next_sync = 0
            while not self.stop_event.is_set():
                changed = self.monitor_wake.is_set()
                if changed:
                    self.monitor_wake.clear()
                with self.lock:
                    intro = self.saved.get('intro', {})
                    deadline = self.saved.get('deadline')
                    timeout = intro.get('timeout_at')
                    due = ((deadline is not None and self.clock() >= deadline)
                           or (timeout is not None and self.clock() >= timeout))
                    now = time.monotonic()
                    probe_due = (self.playback_probe[0] + self.playback_probe[2][0]
                                 if self.playback_probe else float('inf'))
                    handoff_due = self.title_handoff_due if self.title_handoff_due is not None else float('inf')
                    if changed or due or intro.get('restoring') or now >= min(next_sync, probe_due, handoff_due):
                        self.sync()
                        next_sync = time.monotonic() + (MPD_RECONCILE_SECONDS if events else 1)
                    elif self.clock() - self.last_checkpoint >= 5:
                        self._checkpoint(estimate=True)
                        self.last_checkpoint = self.clock()
                    next_wake = min(next_sync,
                                    self.title_handoff_due if self.title_handoff_due is not None else float('inf'),
                                    self.playback_probe[0] + self.playback_probe[2][0] if self.playback_probe else float('inf'))
                # Local clock tick only; no MPD request without event/deadline/probe.
                self.monitor_wake.wait(max(0, min(1, next_wake - time.monotonic())))
        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()

    def close(self):
        self.stop_event.set()
        self.monitor_wake.set()
        self.announcement_queue.close()
        if self.thread:
            self.thread.join(timeout=7)
        close = getattr(self.mpd, 'close', None)
        if close:
            close()
        with self.lock:
            self._checkpoint(estimate=True)
            self.persist()
