"""Persistent playback state, synchronization and timer policy (no MPD I/O)."""
from contextlib import contextmanager
import threading

class ReentrantPlayerLock:
    """RLock with an explicit, recursion-safe escape for slow remote TTS I/O.

    A player command may be nested below an API command or the MPD monitor.
    Temporarily releasing *all* acquisitions lets another control proceed while
    Node-RED generates speech. The caller must check its generation token after
    the lock is reacquired before changing MPD or persisted playback state.
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._local = threading.local()

    def __enter__(self):
        self._lock.acquire()
        self._local.depth = getattr(self._local, 'depth', 0) + 1
        return self

    def __exit__(self, exc_type, exc, tb):
        self._local.depth -= 1
        self._lock.release()

    @contextmanager
    def released(self):
        depth = getattr(self._local, 'depth', 0)
        if not depth:
            raise RuntimeError('Player lock must be held while suspending it')
        for _ in range(depth):
            self._local.depth -= 1
            self._lock.release()
        try:
            yield
        finally:
            for _ in range(depth):
                self._lock.acquire()
                self._local.depth = getattr(self._local, 'depth', 0) + 1



class PlayerError(Exception):
    def __init__(self, message, *, code='state_conflict', status_code=409):
        super().__init__(message)
        self.code, self.status_code = code, status_code


class MPDUnavailable(PlayerError):
    def __init__(self, message):
        super().__init__(message, code='mpd_unavailable', status_code=503)


class PlaybackState:
    def __init__(self, db, clock):
        self.db = db
        self.clock = clock
        self.saved = db.get("playback", {"episode_id": None, "song_id": None, "run_active": False,
            "timer_seconds": 0, "remaining": 0, "deadline": None, "when_queue_empty": "stop"})
        if 'when_queue_empty' not in self.saved:
            active = self.saved.get('run_active') or self.saved.get('intro')
            self.saved['when_queue_empty'] = 'random_unheard' if active else 'stop'
            if not active:
                self.saved.update(timer_seconds=0, remaining=0, deadline=None)
        self.status = {"state": "error", "elapsed": 0, "duration": 0, "volume": -1}

    def persist(self):
        self.db.put("playback", self.saved)

    @property
    def status(self):
        return self._status

    @status.setter
    def status(self, value):
        self._status = value
        self.status_at = self.clock()

    def elapsed(self):
        elapsed = self.status.get('elapsed', 0)
        if self.status['state'] == 'play':
            elapsed += max(0, self.clock() - self.status_at)
        duration = self.status.get('duration', 0)
        return min(duration, elapsed) if duration else elapsed

class SleepTimer:
    """Uses the persisted playback dictionary, without owning I/O or locks."""
    def __init__(self, saved, clock):
        self.saved = saved
        self.clock = clock

    def remaining(self):
        if self.saved["deadline"] is not None:
            return max(0, self.saved["deadline"] - self.clock())
        return self.saved["remaining"]

    def suspended(self):
        intro = self.saved.get('intro')
        return bool(intro and (intro.get('kind') in ('mode', 'custom') or intro.get('restart_timer') or intro.get('freeze_timer')))

    def begin(self):
        self.saved['run_active'] = True
        self.saved.pop('preset_pending', None)

    def restart(self):
        """A manual start/resume restarts the selected period, including timer-off."""
        self.saved.update(remaining=self.saved['timer_seconds'], deadline=None)
        intro = self.saved.get('intro')
        if intro:
            target = intro['resume']['playback'].get('intro') if intro.get('kind') in ('mode', 'custom') else intro
            if target:
                target['restart_timer'] = True

    def freeze(self):
        self.saved["remaining"] = self.remaining()
        self.saved["deadline"] = None

    def configure(self, status, seconds=None, extend=0):
        if extend:
            if not self.saved["timer_seconds"]:
                raise PlayerError("Sleep-Timer ist ausgeschaltet")
            remaining = self.remaining() + extend
        else:
            self.saved["timer_seconds"] = seconds
            remaining = seconds
        self.saved["remaining"] = remaining
        if not self.saved["run_active"]:
            self.saved["preset_pending"] = True
        self.saved["deadline"] = self.clock() + remaining if status == "play" and self.saved["timer_seconds"] and not self.suspended() and (not self.saved.get("intro") or self.saved["run_active"]) else None
