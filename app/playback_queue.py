"""Catalog lookup, shared shuffle eligibility and persistent MPD queue."""
import json
from .playback_state import PlayerError


def episode(db, episode_id):
    row = db.one("""SELECT e.*,COALESCE(f.display_title,f.title) AS podcast,f.favorite,
        f.cover AS feed_cover,f.kind AS feed_kind FROM episodes e JOIN feeds f ON f.id=e.feed_id
        WHERE e.id=?""", (episode_id,))
    if not row:
        raise PlayerError("Episode nicht gefunden", code='not_found', status_code=404)
    return row


def random_candidates(db, *, favorites_only=False, selection='random', exclude=(), current=None, limit=None, full=False):
    # MPD and browser must use the same eligibility and current-episode fallback.
    fields = 'e.*' if full else 'e.id'
    return db.rows(f"""SELECT {fields} FROM episodes e JOIN feeds f ON f.id=e.feed_id
        LEFT JOIN media_roots r ON r.id=e.media_root_id
        WHERE e.hidden=0 AND e.random_excluded=0 AND (?=0 OR f.favorite=1)
        AND (?<>'random_unheard' OR e.completed=0)
        AND (e.source_type<>'web' OR EXISTS(SELECT 1 FROM downloads d WHERE d.episode_id=e.id AND d.state='ready'))
        AND (e.url<>'' OR (e.local_source IS NOT NULL AND e.source_present=1 AND r.enabled=1))
        AND e.id NOT IN (SELECT value FROM json_each(?))
        ORDER BY (e.id IS ?) ASC, RANDOM() LIMIT ?""",
        (favorites_only, selection, json.dumps(list(exclude)), current, limit if limit is not None else -1))


class QueueStore:
    """Queue persistence; Player owns the surrounding playback lock and undo."""
    def __init__(self, db):
        self.db = db
        self.revision = db.get("queue_revision", 0)

    def items(self):
        return self.db.rows("""SELECT e.*,COALESCE(f.display_title,f.title) AS podcast,
            f.cover AS feed_cover,q.rank,q.error AS queue_error FROM queue q JOIN episodes e
            ON e.id=q.episode_id JOIN feeds f ON f.id=e.feed_id ORDER BY q.rank,e.id""")

    def changed(self):
        self.revision += 1
        self.db.put("queue_revision", self.revision)

    def contains(self, episode_id):
        return bool(self.db.one("SELECT 1 FROM queue WHERE episode_id=?", (episode_id,)))

    def append(self, episode_id):
        self.db.execute("INSERT INTO queue(episode_id,rank) VALUES(?,(SELECT COALESCE(MAX(rank),0)+1 FROM queue))", (episode_id,))

    def reorder(self, ids, revision):
        if revision != self.revision:
            raise PlayerError("Warteschlange wurde inzwischen geändert. Bitte erneut versuchen.")
        existing = [e["id"] for e in self.items()]
        if len(ids) != len(set(ids)) or set(ids) != set(existing):
            raise PlayerError("Ungültige Warteschlangenreihenfolge")
        with self.db.connect() as conn:
            conn.executemany("UPDATE queue SET rank=? WHERE episode_id=?", enumerate(ids))

    def remove(self, episode_id=None):
        if episode_id is None:
            self.db.execute("DELETE FROM queue")
        else:
            self.db.execute("DELETE FROM queue WHERE episode_id=?", (episode_id,))

    def error(self, episode_id, message):
        self.db.execute("UPDATE queue SET error=? WHERE episode_id=?", (message, episode_id))

    def failed_front(self, episode_id, message):
        self.db.execute("""INSERT INTO queue(episode_id,rank,error) VALUES(?,-1,?)
            ON CONFLICT(episode_id) DO UPDATE SET error=excluded.error""", (episode_id, message))

    def replace(self, entries):
        with self.db.connect() as conn:
            conn.execute("DELETE FROM queue")
            conn.executemany("INSERT INTO queue VALUES(?,?,?)",
                [(e["id"], i, e["queue_error"]) for i,e in enumerate(entries)])
