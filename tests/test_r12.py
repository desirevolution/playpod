"""Regression tests for the R1/R2 reliability and performance fixes."""
from contextlib import contextmanager
import sqlite3
import time
from uuid import uuid4

import requests

from app.activity import RETENTION_SECONDS, record
from app.db import Database
from app.downloads import Downloads
from app.config import Settings


def test_v8_migration_preserves_references_and_never_reuses_ids(tmp_path):
    path = tmp_path / 'old.sqlite3'
    db = Database(path)
    db.execute("INSERT INTO feeds(id,url,title) VALUES(7,'http://feed','Feed')")
    db.execute("INSERT INTO episodes(id,feed_id,source_key,title,url,position,bookmarked,completed) VALUES(42,7,'old','Old','http://audio',123,1,1)")
    db.execute("INSERT INTO queue(episode_id,rank) VALUES(42,1)")
    identifier = str(uuid4())
    db.execute("INSERT INTO downloads(episode_id,id,source_url,state,received,updated) VALUES(42,?,'http://audio','ready',10,0)", (identifier,))
    with db.connect() as conn:
        record(conn, 'completed', episode_id=42, target='browser')
    db.put('playback', {'episode_id': 42})
    # Reconstruct a real v8 identity schema while retaining all columns and
    # incoming foreign keys, rather than only changing PRAGMA user_version.
    with sqlite3.connect(path) as conn:
        conn.execute('PRAGMA foreign_keys=OFF')
        for table in ('feeds', 'episodes'):
            sql = conn.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0]
            indexes = [r[0] for r in conn.execute("SELECT sql FROM sqlite_master WHERE tbl_name=? AND type='index' AND sql IS NOT NULL", (table,))]
            fields = ','.join(r[1] for r in conn.execute(f'PRAGMA table_info({table})'))
            conn.execute(sql.replace(f'"{table}"', f'{table}_old', 1).replace(' AUTOINCREMENT', ''))
            conn.execute(f'INSERT INTO {table}_old({fields}) SELECT {fields} FROM {table}')
            conn.execute(f'DROP TABLE {table}')
            conn.execute(f'ALTER TABLE {table}_old RENAME TO {table}')
            for index in indexes:
                conn.execute(index)
        conn.execute('DELETE FROM schema_migrations WHERE version=9')
        conn.execute('PRAGMA user_version=8')
    db = Database(path)
    assert db.one('PRAGMA user_version')['user_version'] == 9
    assert db.one('SELECT id,position,bookmarked,completed FROM episodes') == dict(id=42,position=123,bookmarked=1,completed=1)
    assert db.one('SELECT episode_id FROM queue')['episode_id'] == 42
    assert db.one('SELECT id FROM downloads')['id'] == identifier
    assert db.one('SELECT episode_id,feed_id FROM activity') == dict(episode_id=42,feed_id=7)
    assert db.get('playback')['episode_id'] == 42
    assert not db.rows('PRAGMA foreign_key_check')
    with sqlite3.connect(str(path)+'.before-v9.sqlite3') as conn:
        assert conn.execute('PRAGMA user_version').fetchone()[0] == 8
        assert conn.execute('SELECT position FROM episodes').fetchone()[0] == 123
    db.execute('DELETE FROM feeds WHERE id=7')
    assert db.one('SELECT episode_id,feed_id FROM activity') == dict(episode_id=None,feed_id=None)
    assert db.rows('SELECT * FROM queue') == []
    assert db.rows('SELECT * FROM downloads') == []
    db = Database(path)
    new_feed = db.execute("INSERT INTO feeds(url) VALUES('http://new')")
    new_ep = db.execute("INSERT INTO episodes(feed_id,source_key,title,url) VALUES(?,'new','New','http://new')", (new_feed,))
    assert new_feed > 7 and new_ep > 42


def test_stale_browser_progress_cannot_change_replacement(rig):
    c, _, db, _, _ = rig
    db.execute('DELETE FROM episodes WHERE id=5')
    new_id = db.execute("INSERT INTO episodes(feed_id,source_key,title,url) VALUES(1,'new','New','http://new')")
    assert new_id != 5
    assert c.put('/api/v1/browser/progress', json={'episode_id': 5, 'position': 123, 'started': True}).status_code == 404
    assert db.one('SELECT position,last_started FROM episodes WHERE id=?', (new_id,)) == {'position': 0, 'last_started': None}


def test_download_status_batches_connections_and_detects_missing(tmp_path):
    db = Database(tmp_path / 'db')
    d = Downloads(db, Settings(download_directory=str(tmp_path / 'downloads')))
    f = db.execute("INSERT INTO feeds(url) VALUES('http://feed')")
    identifiers = []
    for i in range(50):
        e = db.execute("INSERT INTO episodes(feed_id,source_key,title,url) VALUES(?,?,?,'http://audio')", (f,str(i),str(i)))
        id_ = str(uuid4())
        identifiers.append(id_)
        db.execute("INSERT INTO downloads(episode_id,id,source_url,state,received,updated) VALUES(?,?,'http://audio','ready',4,0)", (e,id_))
        (d.directory / (id_+'.audio')).write_bytes(b'test')
    (d.directory / (identifiers[0]+'.audio')).unlink()
    (d.directory / (identifiers[1]+'.audio')).write_bytes(b'wrong size')
    (d.directory / (str(uuid4())+'.audio')).write_bytes(b'orphan')
    calls = 0
    original = db.connect
    @contextmanager
    def counted():
        nonlocal calls
        calls += 1
        with original() as conn:
            yield conn
    db.connect = counted
    result = d.status()
    assert calls == 1
    assert result['storage']['count'] == 48
    assert result['storage']['bytes'] == 192
    assert result['storage']['orphan_bytes'] == 6
    assert {i['id'] for i in result['items'] if i['state'] == 'missing'} == set(identifiers[:2])
    assert db.one("SELECT count(*) n FROM downloads WHERE state='missing'")['n'] == 2


def test_worker_cleanup_failure_does_not_leave_running_job(tmp_path):
    db = Database(tmp_path / 'db')
    def get(*args, **kwargs):
        raise requests.ConnectionError('test')
    d = Downloads(db, Settings(download_directory=str(tmp_path / 'downloads')), get=get)
    f = db.execute("INSERT INTO feeds(url) VALUES('http://feed')")
    for i in range(2):
        e = db.execute("INSERT INTO episodes(feed_id,source_key,title,url) VALUES(?,?,?,'http://audio')", (f,str(i),str(i)))
        task = d.start_download(db.one('SELECT * FROM episodes WHERE id=?', (e,)))
        if i == 0:
            (d.directory / (task['id']+'.part')).mkdir()
    assert d.run_one()
    assert d.run_one()
    assert not d.run_one()
    assert {i['state'] for i in d.status()['items']} == {'error'}


def test_candidate_limit_with_current_fallback_and_exclusions(rig):
    c, player, _, _, _ = rig
    r = c.get('/api/v1/browser/candidates', params=[('limit', 1), ('current', 1), ('exclude', 2), ('exclude', 3), ('exclude', 4)])
    assert r.json() == [{'id': 5}]
    r = c.get('/api/v1/browser/candidates', params=[('limit', 1), ('current', 1), ('exclude', 2), ('exclude', 3), ('exclude', 4), ('exclude', 5)])
    assert r.json() == [{'id': 1}]
    assert len(c.get('/api/v1/browser/candidates').json()) == 5
    assert player.random_episode(exclude=(1,2,3,4))['id'] == 5


def test_history_prune_preserves_scheduler_and_active_jobs(rig):
    c, _, db, _, _ = rig
    now = time.time()
    old = now - RETENTION_SECONDS - 10
    for i in range(30):
        db.execute("INSERT INTO jobs(id,kind,state,created,finished) VALUES(?,'cleanup','done',?,?)", (str(i),old+i/100,old+i/100))
    db.execute("INSERT INTO jobs(id,kind,state,created) VALUES('active','media','running',?)", (old-1,))
    db.execute("INSERT INTO jobs(id,kind,state,created) VALUES('full','refresh','interrupted',?)", (old-2,))
    db.put('rss_last_full_refresh_job','full')
    with db.connect() as conn:
        record(conn,'episode_added',episode_id=1,now=old)
    assert c.get('/api/v1/activity/status').json()['unseen'] == 0
    assert db.one("SELECT count(*) n FROM activity")['n'] == 1  # read does not write
    db.prune_history(now)
    assert db.one("SELECT count(*) n FROM activity")['n'] == 0
    assert db.one("SELECT count(*) n FROM jobs")['n'] == 22
    assert db.one("SELECT state FROM jobs WHERE id='full'")['state'] == 'interrupted'
    assert db.one("SELECT state FROM jobs WHERE id='active'")['state'] == 'running'


def test_worker_recovers_after_unexpected_exception(tmp_path, monkeypatch):
    import threading
    db = Database(tmp_path / 'db')
    d = Downloads(db, Settings(download_directory=str(tmp_path / 'downloads')))
    f = db.execute("INSERT INTO feeds(url) VALUES('http://feed')")
    e = db.execute("INSERT INTO episodes(feed_id,source_key,title,url) VALUES(?,'one','One','http://audio')", (f,))
    task = d.start_download(db.one('SELECT * FROM episodes WHERE id=?', (e,)))
    recovered = threading.Event()
    calls = 0

    def broken_once():
        nonlocal calls
        calls += 1
        if calls == 1:
            db.execute("UPDATE downloads SET state='running' WHERE id=?", (task['id'],))
            raise sqlite3.OperationalError('simulated unexpected failure')
        recovered.set()
        return False

    monkeypatch.setattr(d, 'run_one', broken_once)
    d.start()
    try:
        assert recovered.wait(5)
        assert d.thread.is_alive()
        assert d.task(task['id'])['state'] == 'error'
        assert d.status()['online']
    finally:
        d.close()
