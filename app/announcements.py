"""Speech generation/decoder validation and persistent announcement jobs."""
import logging
import threading
import time
import uuid
from .playback_state import PlayerError

log = logging.getLogger(__name__)


class Speech:
    def __init__(self, notifications, lock, stop_event, read):
        self.notifications = notifications
        self.lock = lock
        self.stop_event = stop_event
        self.read = read
        self.generation = 0

    def invalidate(self):
        """A newer playback intent always wins over an outstanding TTS request."""
        self.generation += 1

    def request(self, text):
        """Perform remote HTTP I/O without holding any nested player locks."""
        generation = self.generation
        with self.lock.released():
            try:
                audio = self.notifications().title_audio(text)
            except Exception as exc:
                log.warning('TTS-Anfrage fehlgeschlagen (Typ: %s)', type(exc).__name__)
                audio = None
        return audio, generation == self.generation and not self.stop_event.is_set()

    def timeout(self, text, status=None):
        """Allow full-length speech, even when the configured fallback is shorter."""
        configured = getattr(getattr(self.notifications(), 'settings', None), 'tts_playback_timeout_seconds', 120)
        # The short configured timeout remains useful for short announcements.
        # Long passages need an estimated floor, plus MPD's actual track duration
        # whenever the decoder has supplied it.
        estimated = len(text) / 8 + 30 if len(text) > 500 else 0
        duration = (status or {}).get('duration', 0)
        decoded = duration + 15 if duration > configured else 0
        return max(configured, min(3600, max(estimated, decoded)))

    def wait_for_audio(self, url):
        """Check that MPD really decodes TTS, including streams with unknown length.

        MPD reports ``duration=0`` for some playable HTTP streams while their
        ``elapsed`` counter advances normally. Rejecting those after two seconds
        used to interrupt a title mid-sentence by immediately starting the episode.
        A genuinely empty/unplayable clip never makes playback progress.
        """
        status, song = self.read()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if status['mpd_error'] or (song.get('file') and song['file'] != url):
                break
            if status['state'] == 'play':
                if status['duration'] > 0:
                    return status, song
                if status['elapsed'] >= .5:
                    log.info('TTS läuft in MPD mit unbekannter Audiodauer (elapsed=%.1f s)', status['elapsed'])
                    return status, song
            # A brief decoder startup can transiently report play/0/0 even for
            # an empty file. Do not accept it without evidence of progress.
            time.sleep(.1)
            status, song = self.read()
        if status['mpd_error']:
            raise PlayerError('MPD-TTS-Decoderfehler: ' + status['mpd_error'])
        if song.get('file') and song['file'] != url:
            raise PlayerError('MPD hat während der TTS-Prüfung die Audioquelle gewechselt')
        if status['state'] == 'play' and not status['duration']:
            raise PlayerError('MPD meldet für die TTS-Datei 0 Sekunden Audiodauer und keinen Wiedergabefortschritt')
        raise PlayerError('MPD konnte die TTS-Datei nicht abspielen')

class AnnouncementQueue:
    """Persistent FIFO jobs, independent of playback transitions.

    Player must hold its reentrant lock when reading or mutating jobs.
    The background worker serializes generation separately.
    """
    TERMINAL = ('done', 'failed', 'cancelled')
    PENDING = ('queued', 'generating')
    ACTIVE = PENDING + ('playing',)

    def __init__(self, db, active_job):
        self.db = db
        self.worker_lock = threading.Lock()
        self.wake = threading.Event()
        self.thread = None
        self.jobs = db.get('announcement_jobs', [])
        for job in self.jobs:
            if job['state'] == 'generating' or (job['state'] == 'playing' and job['id'] != active_job):
                job['state'] = 'queued'
        if self.jobs:
            self.save()

    def save(self):
        terminal = [job for job in self.jobs if job['state'] in self.TERMINAL]
        keep = {job['id'] for job in terminal[-100:]}
        self.jobs = [job for job in self.jobs if job['state'] not in self.TERMINAL or job['id'] in keep]
        self.db.put('announcement_jobs', self.jobs)

    def has_pending(self):
        return any(job['state'] in self.PENDING for job in self.jobs)

    def next_queued(self):
        return next((job for job in self.jobs if job['state'] == 'queued'), None)

    def result(self, job):
        pending = [item['id'] for item in self.jobs if item['state'] in self.PENDING]
        return {**job, 'queue_position': pending.index(job['id']) + 1 if job['id'] in pending else 0}

    def status(self, id_=None):
        if id_ is None:
            return [self.result(job) for job in self.jobs]
        job = next((item for item in self.jobs if item['id'] == id_), None)
        if job is None:
            raise PlayerError('Ansage nicht gefunden', code='not_found', status_code=404)
        return self.result(job)

    def enqueue(self, text):
        if sum(job['state'] in self.ACTIVE for job in self.jobs) >= 50:
            raise PlayerError('Die Ansagewarteschlange ist voll', code='announcement_queue_full', status_code=429)
        job = {'id': uuid.uuid4().hex, 'text': text, 'state': 'queued', 'error': '',
               'created': time.time(), 'finished': None}
        self.jobs.append(job)
        self.save()
        self.wake.set()
        return self.result(job)

    def finish(self, id_, state='done', error=''):
        job = next((item for item in self.jobs if item['id'] == id_), None)
        if job and job['state'] not in self.TERMINAL:
            job.update(state=state, error=error, finished=time.time())
            self.save()

    def cancel(self):
        for job in self.jobs:
            if job['state'] in self.ACTIVE:
                job.update(state='cancelled', finished=time.time())
        self.save()

    def start(self, process, stop_event):
        def loop():
            while not stop_event.is_set():
                try:
                    worked = process()
                except Exception:
                    log.warning('Ansagewarteschlange konnte nicht verarbeitet werden', exc_info=True)
                    worked = False
                if not worked:
                    self.wake.wait(.5)
                    self.wake.clear()
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=loop, name='announcements', daemon=True)
        self.thread.start()

    def close(self):
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=7)
