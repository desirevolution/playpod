"""Regression coverage for extracted playback components."""
from app.playback_queue import random_candidates
from app.playback_state import SleepTimer


def test_random_eligibility_shared_by_browser_and_mpd(rig):
    client, player, db, _, _ = rig
    db.execute("UPDATE episodes SET completed=1 WHERE id=2")
    db.execute("UPDATE episodes SET random_excluded=1 WHERE id=3")
    db.execute("UPDATE episodes SET hidden=1 WHERE id=4")
    player.mode = True
    player.saved.update(when_queue_empty='random_unheard', episode_id=1)
    args = {'favorites_only': True, 'selection': 'random_unheard', 'current': 1}
    assert random_candidates(db, **args) == [{'id': 1}]
    assert client.get('/api/v1/browser/candidates', params=args).json() == [{'id': 1}]
    assert random_candidates(db, **args, exclude=[1], full=True) == []


def test_sleep_timer_freeze_and_extension_without_mpd():
    now = [100.0]
    saved = {'timer_seconds': 900, 'deadline': 1000., 'remaining': 900, 'run_active': True}
    timer = SleepTimer(saved, lambda: now[0])
    now[0] += 15
    timer.freeze()
    assert timer.remaining() == 885
    timer.configure('pause', extend=300)
    assert timer.remaining() == 1185 and saved['deadline'] is None
    timer.restart()
    assert timer.remaining() == 900
