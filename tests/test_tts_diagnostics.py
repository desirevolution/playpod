"""Diagnostic experiments must not alter ordinary playback when disabled."""
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from app.config import Settings
from app.db import Database
from app.integrations import MPD
from app.player import Player


class PlaybackMPD:
    def __init__(self):
        self.state = 'stop'
        self.song = {}
        self.starts = []

    def snapshot(self):
        return {'state': self.state, 'elapsed': '0', 'duration': '30'}, self.song.copy()

    def start(self, url, position=0, **options):
        self.starts.append((url, position, options))
        self.song = {'id': str(len(self.starts)), 'file': url}
        self.state = 'play'
        return self.song['id']

    def call(self, cmd, *args):
        if cmd == 'pause':
            self.state = 'pause' if args[0] else 'play'
        elif cmd == 'stop':
            self.state = 'stop'


class TestHandoff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db = Database(self.tmp.name + '/test.sqlite3')
        db.execute("INSERT INTO feeds(id,url,title) VALUES(1,'http://test/rss','Podcast')")
        for i in (1, 2):
            db.execute("INSERT INTO episodes(id,feed_id,source_key,title,url,duration) VALUES(?,?,?,?,?,30)",
                       (i, 1, str(i), 'Title', f'http://test/{i}'))
        self.mpd = PlaybackMPD()
        self.notifications = Mock()
        self.notifications.settings = Settings()
        self.notifications.title_audio.return_value = 'http://test/tts'
        self.player = Player(db, self.mpd, self.notifications, tts_transition_delay_ms=500,
                             mpd_queue_cleanup_delay_ms=2000)
        self.player.sync()
        self.player.start_episode(1)

    def end_title(self):
        self.mpd.state = 'stop'
        self.player.sync()

    def due(self):
        self.player.title_handoff_due = time.monotonic() - 1
        self.player.sync()

    def test_wait_then_start_with_cleanup_delay(self):
        self.end_title()
        self.assertEqual(len(self.mpd.starts), 1)
        self.player.sync()
        self.assertEqual(len(self.mpd.starts), 1)
        self.due()
        self.assertEqual(self.mpd.starts[-1], ('http://test/1', 0, {'cleanup_delay_ms': 2000}))
        self.assertIsNone(self.player.title_handoff_due)
        self.player.sync()
        self.assertEqual(len(self.mpd.starts), 2)

    def test_pause_cancels_wait_play_resumes(self):
        self.end_title()
        self.player.pause()
        self.player.sync()
        self.assertIsNone(self.player.title_handoff_due)
        self.assertEqual(len(self.mpd.starts), 1)
        self.player.play()
        self.assertEqual(self.mpd.starts[-1], ('http://test/1', 0, {}))

    def test_next_bypasses_wait(self):
        self.end_title()
        self.player.next()
        self.assertEqual(self.mpd.starts[-1], ('http://test/1', 0, {}))
        self.assertIsNone(self.player.title_handoff_due)

    def test_new_episode_supersedes_wait(self):
        self.end_title()
        self.player.start_episode(2, announce=False)
        self.player.sync()
        self.assertEqual(self.mpd.starts[-1], ('http://test/2', 0, {}))
        self.assertIsNone(self.player.title_handoff_due)

    def test_external_source_supersedes_wait(self):
        self.end_title()
        self.mpd.start('http://test/2')
        self.player.sync()
        self.assertIsNone(self.player.title_handoff_due)
        self.assertEqual(self.player.saved['episode_id'], 2)

    def test_timer_expiry_cancels_wait(self):
        self.end_title()
        self.player.saved['deadline'] = self.player.clock() - 1
        self.due()
        self.assertEqual(len(self.mpd.starts), 1)
        self.assertIsNone(self.player.title_handoff_due)

    def test_monitor_runs_delayed_handoff_without_api_call(self):
        self.player.tts_transition_delay_ms = 25
        self.end_title()
        self.player.start_monitor()
        try:
            deadline = time.monotonic() + 2
            while self.player.saved['episode_id'] != 1 and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(self.player.saved['episode_id'], 1)
        finally:
            self.player.close()

    def test_probe_logs_playback_progress(self):
        self.end_title()
        self.due()
        started, song_id, offsets = self.player.playback_probe
        self.player.playback_probe = (started - 1, song_id, offsets)
        with self.assertLogs('app.player', level='INFO') as logs:
            self.player.sync()
        self.assertIn('podcast_sample', logs.output[0])

    def test_default_no_delay(self):
        self.player.tts_transition_delay_ms = self.player.mpd_queue_cleanup_delay_ms = 0
        self.player.playback_diagnostics = False
        self.end_title()
        self.assertEqual(self.mpd.starts[-1], ('http://test/1', 0, {}))
        self.assertIsNone(self.player.playback_probe)


class TestDeferredCleanup(unittest.TestCase):
    def setUp(self):
        self.mpd = MPD(Settings())
        self.c = self.mpd.client = Mock()
        self.c.addid.return_value = '2'
        self.c.status.return_value = {'state': 'play'}
        self.c.currentsong.return_value = {'id': '2'}
        self.c.playlistinfo.return_value = [{'id': '1'}, {'id': '2'}]
        self.timer_patch = patch('app.integrations.threading.Timer')
        self.timer = self.timer_patch.start()
        self.addCleanup(self.timer_patch.stop)
        self.addCleanup(self.mpd.close)

    def schedule(self):
        self.mpd.start('http://test/1', cleanup_delay_ms=2000)
        self.c.deleteid.assert_not_called()
        return self.timer.call_args.args[1]

    def test_cleanup_deletes_only_old_id(self):
        self.schedule()()
        self.c.deleteid.assert_called_once_with('1')

    def test_playlist_change_skips_cleanup(self):
        callback = self.schedule()
        self.c.playlistinfo.return_value += [{'id': '3'}]
        callback()
        self.c.deleteid.assert_not_called()

    def test_new_current_song_skips_cleanup(self):
        callback = self.schedule()
        self.c.currentsong.return_value = {'id': '1'}
        callback()
        self.c.deleteid.assert_not_called()

    def test_new_start_cancels_old_callback(self):
        callback = self.schedule()
        self.c.addid.return_value = '3'
        self.c.playlistinfo.return_value += [{'id': '3'}]
        self.mpd.start('http://test/2')
        self.c.deleteid.reset_mock()
        callback()
        self.c.deleteid.assert_not_called()

    def test_close_cancels_old_callback(self):
        callback = self.schedule()
        self.mpd.close()
        callback()
        self.c.deleteid.assert_not_called()
