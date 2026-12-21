from contextlib import contextmanager
import json
import re
import time
from pathlib import Path
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS feeds(
 id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE, title TEXT NOT NULL DEFAULT '',
 favorite INTEGER NOT NULL DEFAULT 0, cover TEXT NOT NULL DEFAULT '',
 last_attempt REAL, last_success REAL, error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS episodes(
 id INTEGER PRIMARY KEY, feed_id INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
 source_key TEXT NOT NULL, guid TEXT NOT NULL DEFAULT '', title TEXT NOT NULL,
 url TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', cover TEXT NOT NULL DEFAULT '',
 published REAL, duration REAL NOT NULL DEFAULT 0, position REAL NOT NULL DEFAULT 0,
 last_started REAL, completed INTEGER NOT NULL DEFAULT 0, bookmarked INTEGER NOT NULL DEFAULT 0,
 availability TEXT NOT NULL DEFAULT 'unchecked', checked_at REAL, check_error TEXT NOT NULL DEFAULT '',
 local_source TEXT, UNIQUE(feed_id,source_key));
CREATE INDEX IF NOT EXISTS episodes_feed ON episodes(feed_id);
CREATE INDEX IF NOT EXISTS episodes_url ON episodes(url);
CREATE INDEX IF NOT EXISTS episodes_played ON episodes(last_started);
CREATE TABLE IF NOT EXISTS queue(
 episode_id INTEGER PRIMARY KEY REFERENCES episodes(id) ON DELETE CASCADE,
 rank INTEGER NOT NULL, error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL, progress INTEGER NOT NULL DEFAULT 0,
 total INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', created REAL NOT NULL,
 finished REAL, results TEXT NOT NULL DEFAULT '[]');
"""

MIGRATION_2 = [
    "CREATE TABLE media_roots(id INTEGER PRIMARY KEY,root_key TEXT NOT NULL UNIQUE,path TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 1,last_scan REAL,error TEXT NOT NULL DEFAULT '')",
    "ALTER TABLE feeds ADD COLUMN kind TEXT NOT NULL DEFAULT 'rss'",
    "ALTER TABLE feeds ADD COLUMN media_root_id INTEGER REFERENCES media_roots(id)",
    "ALTER TABLE episodes ADD COLUMN media_root_id INTEGER REFERENCES media_roots(id)",
    "ALTER TABLE episodes ADD COLUMN file_size INTEGER",
    "ALTER TABLE episodes ADD COLUMN file_mtime_ns INTEGER",
    "ALTER TABLE episodes ADD COLUMN source_present INTEGER NOT NULL DEFAULT 1",
    "CREATE INDEX episodes_media_root ON episodes(media_root_id)",
]


class Database:
    def __init__(self, path):
        path = str(path)
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > 9:
                raise RuntimeError("Diese Datenbank benötigt eine neuere PlayPod-Version.")
            if version == 0:
                db.executescript(SCHEMA)
                db.execute("INSERT OR IGNORE INTO schema_migrations VALUES(1)")
                db.execute("PRAGMA user_version=1")
                db.commit()
            if version < 2:
                # Upgrade existing legacy databases in place, with a consistent backup first.
                if version == 1:
                    backup = Path(path + ".before-v2.sqlite3")
                    if not backup.exists():
                        dest = sqlite3.connect(backup)
                        try:
                            db.backup(dest)
                        finally:
                            dest.close()
                db.execute("BEGIN IMMEDIATE")
                for statement in MIGRATION_2:
                    db.execute(statement)
                db.execute("INSERT INTO schema_migrations VALUES(2)")
                db.execute("PRAGMA user_version=2")
                db.commit()
            if version < 3:
                if version in (1, 2):
                    backup = Path(path + ".before-v3.sqlite3")
                    if not backup.exists():
                        dest = sqlite3.connect(backup)
                        try:
                            db.backup(dest)
                        finally:
                            dest.close()
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE downloads(
                    episode_id INTEGER PRIMARY KEY REFERENCES episodes(id) ON DELETE CASCADE,
                    id TEXT NOT NULL UNIQUE, source_url TEXT NOT NULL, state TEXT NOT NULL, received INTEGER NOT NULL DEFAULT 0,
                    total INTEGER, error TEXT NOT NULL DEFAULT '', updated REAL NOT NULL)""")
                db.execute("INSERT INTO schema_migrations VALUES(3)")
                db.execute("PRAGMA user_version=3")
                db.commit()
            if version < 4:
                if version > 0:
                    backup = Path(path + ".before-v4.sqlite3")
                    if not backup.exists():
                        dest = sqlite3.connect(backup)
                        try:
                            db.backup(dest)
                        finally:
                            dest.close()
                db.execute("BEGIN IMMEDIATE")
                db.execute("ALTER TABLE episodes ADD COLUMN source_type TEXT NOT NULL DEFAULT 'audio'")
                db.execute("ALTER TABLE downloads ADD COLUMN phase TEXT NOT NULL DEFAULT 'download'")
                db.execute("INSERT INTO schema_migrations VALUES(4)")
                db.execute("PRAGMA user_version=4")
                db.commit()
            if version < 5:
                if version > 0:
                    backup = Path(path + '.before-v5.sqlite3')
                    if not backup.exists():
                        # Previous schema steps have committed before backing up.
                        db.commit()
                        dest = sqlite3.connect(backup)
                        try:
                            db.backup(dest)
                        finally:
                            dest.close()
                db.execute('BEGIN IMMEDIATE')
                db.execute('''CREATE TABLE activity(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, created REAL NOT NULL,
                    episode_id INTEGER REFERENCES episodes(id) ON DELETE SET NULL,
                    feed_id INTEGER REFERENCES feeds(id) ON DELETE SET NULL,
                    title TEXT NOT NULL, podcast TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 1,
                    target TEXT NOT NULL DEFAULT '', event_key TEXT UNIQUE)''')
                db.execute('CREATE INDEX activity_created ON activity(created)')
                db.execute('INSERT INTO schema_migrations VALUES(5)')
                db.execute('PRAGMA user_version=5')
            if version < 6:
                db.commit()
                backup = Path(path + ".before-v6.sqlite3")
                if version > 0 and not backup.exists():
                    db.commit()
                    dest = sqlite3.connect(backup)
                    try:
                        db.backup(dest)
                    finally:
                        dest.close()
                db.execute('BEGIN IMMEDIATE')
                columns = {row[1] for row in db.execute('PRAGMA table_info(feeds)')}
                if 'import_limit' not in columns:
                    db.execute('ALTER TABLE feeds ADD COLUMN import_limit INTEGER')
                columns = {row[1] for row in db.execute('PRAGMA table_info(episodes)')}
                if 'hidden' not in columns:
                    db.execute('ALTER TABLE episodes ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0')
                db.execute('INSERT OR IGNORE INTO schema_migrations VALUES(6)')
                db.execute('PRAGMA user_version=6')
            if version < 7:
                db.commit()
                backup = Path(path + ".before-v7.sqlite3")
                if version > 0 and not backup.exists():
                    dest = sqlite3.connect(backup)
                    try:
                        db.backup(dest)
                    finally:
                        dest.close()
                db.execute('BEGIN IMMEDIATE')
                columns = {row[1] for row in db.execute('PRAGMA table_info(feeds)')}
                if 'display_title' not in columns:
                    db.execute('ALTER TABLE feeds ADD COLUMN display_title TEXT')
                    # Before the first refresh the legacy title was supplied by the user.
                    db.execute("""UPDATE feeds SET display_title=title
                        WHERE kind='rss' AND last_success IS NULL AND title<>'' AND title<>url""")
                db.execute('INSERT OR IGNORE INTO schema_migrations VALUES(7)')
                db.execute('PRAGMA user_version=7')
            if version < 8:
                db.commit()
                backup = Path(path + ".before-v8.sqlite3")
                if version > 0 and not backup.exists():
                    dest = sqlite3.connect(backup)
                    try:
                        db.backup(dest)
                    finally:
                        dest.close()
                db.execute('BEGIN IMMEDIATE')
                columns = {row[1] for row in db.execute('PRAGMA table_info(episodes)')}
                if 'random_excluded' not in columns:
                    db.execute('ALTER TABLE episodes ADD COLUMN random_excluded INTEGER NOT NULL DEFAULT 0')
                # A feed-level flag cannot identify which individual episodes to exclude.
                db.execute('INSERT OR IGNORE INTO schema_migrations VALUES(8)')
                db.execute('PRAGMA user_version=8')
            if version < 9:
                db.commit()
                backup = Path(path + ".before-v9.sqlite3")
                if version > 0 and not backup.exists():
                    dest = sqlite3.connect(backup)
                    try:
                        db.backup(dest)
                    finally:
                        dest.close()
                # Rebuild with foreign keys disabled outside the transaction;
                # preserve all columns, IDs, indexes and incoming references.
                db.execute("PRAGMA foreign_keys=OFF")
                try:
                    db.execute("BEGIN IMMEDIATE")
                    for table in ("feeds", "episodes"):
                        self._upgrade_identity(db, table)
                    db.execute("CREATE INDEX IF NOT EXISTS episodes_feed_hidden_date ON episodes(feed_id,hidden,published DESC,id DESC)")
                    db.execute("CREATE INDEX IF NOT EXISTS episodes_hidden_date ON episodes(hidden,published DESC,id DESC)")
                    db.execute("CREATE INDEX IF NOT EXISTS jobs_created ON jobs(created DESC)")
                    db.execute("CREATE INDEX IF NOT EXISTS jobs_kind_state_created ON jobs(kind,state,created DESC)")
                    if db.execute("PRAGMA foreign_key_check").fetchone():
                        raise RuntimeError("Datenbankmigration: ungültige Fremdschlüssel")
                    db.execute("INSERT OR IGNORE INTO schema_migrations VALUES(9)")
                    db.execute("PRAGMA user_version=9")
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
                finally:
                    db.execute("PRAGMA foreign_keys=ON")
            from .activity import prune
            prune(db)
            # A killed refresh/cleanup job cannot resume halfway; results remain inspectable.
            db.execute("UPDATE jobs SET state='interrupted',error='App wurde neu gestartet' WHERE state='running'")

    @staticmethod
    def _upgrade_identity(db, table):
        sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
        if "AUTOINCREMENT" in sql.upper():
            return
        objects = [r[0] for r in db.execute(
            "SELECT sql FROM sqlite_master WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL", (table,))]
        columns = ','.join('"' + r[1].replace('"', '""') + '"' for r in db.execute(f'PRAGMA table_info({table})'))
        sql = re.sub(r'^CREATE TABLE (?:IF NOT EXISTS )?["`\[]?' + table + r'["`\]]?', f'CREATE TABLE {table}_v9', sql, count=1, flags=re.I)
        sql, count = re.subn(r'\bid INTEGER PRIMARY KEY\b', 'id INTEGER PRIMARY KEY AUTOINCREMENT', sql, count=1, flags=re.I)
        if count != 1:
            raise RuntimeError("Datenbankmigration: unerwartetes ID-Schema")
        db.execute(sql)
        db.execute(f'INSERT INTO {table}_v9({columns}) SELECT {columns} FROM {table}')
        db.execute(f'DROP TABLE {table}')
        db.execute(f'ALTER TABLE {table}_v9 RENAME TO {table}')
        for statement in objects:
            db.execute(statement)

    def prune_history(self, now=None):
        """Keep 90 days of history, latest 20 jobs and scheduler references."""
        from .activity import prune
        now = time.time() if now is None else now
        with self.connect() as conn:
            prune(conn, now)
            last_full = conn.execute("SELECT value FROM settings WHERE key='rss_last_full_refresh_job'").fetchone()
            protected = json.loads(last_full[0]) if last_full else ''
            conn.execute("""DELETE FROM jobs WHERE state<>'running' AND COALESCE(finished,created)<?
                AND id<>? AND id NOT IN (SELECT id FROM jobs ORDER BY created DESC,rowid DESC LIMIT 20)
                AND id NOT IN (SELECT id FROM jobs WHERE kind='refresh' ORDER BY created DESC,rowid DESC LIMIT 1)""",
                (now - 90 * 86400, protected or ''))

    @contextmanager
    def connect(self):
        # Only local, short SQL transactions. Network operations never hold this lock.
        with self.lock:
            db = sqlite3.connect(self.path, timeout=10)
            db.row_factory = sqlite3.Row
            db.create_function('casefold', 1, lambda s: (s or '').casefold(), deterministic=True)
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=10000")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()

    def rows(self, sql, args=()):
        with self.connect() as db:
            return [dict(r) for r in db.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        rows = self.rows(sql, args)
        return rows[0] if rows else None

    def execute(self, sql, args=()):
        with self.connect() as db:
            return db.execute(sql, args).lastrowid

    def get(self, key, default=None):
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(row["value"]) if row else default

    def put(self, key, value):
        self.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

    def backup(self, target):
        with self.connect() as source:
            dest = sqlite3.connect(target)
            try:
                source.backup(dest)
            finally:
                dest.close()
