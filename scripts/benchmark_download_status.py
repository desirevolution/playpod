"""Synthetic download status benchmark; uses a temporary DB and four-byte files."""
import argparse
from pathlib import Path
import statistics
import sys
import tempfile
import time
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Settings
from app.db import Database
from app.downloads import Downloads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--count', type=int, default=1000)
    parser.add_argument('--runs', type=int, default=5)
    options = parser.parse_args()
    if options.count < 1 or options.runs < 1:
        parser.error('count and runs must be positive')
    with tempfile.TemporaryDirectory() as root:
        db = Database(Path(root) / 'bench.sqlite3')
        downloads = Downloads(db, Settings(download_directory=str(Path(root) / 'downloads')))
        feed = db.execute("INSERT INTO feeds(url,title) VALUES('http://example.test/rss','Benchmark')")
        for index in range(options.count):
            ep = db.execute("INSERT INTO episodes(feed_id,source_key,title,url) VALUES(?,?,?,'http://example.test/audio')",
                            (feed, str(index), str(index)))
            identifier = str(uuid4())
            (downloads.directory / (identifier + '.audio')).write_bytes(b'test')
            db.execute("INSERT INTO downloads(episode_id,id,source_url,state,received,updated) VALUES(?,?,'http://example.test/audio','ready',4,?)",
                       (ep, identifier, time.time()))
        original = db.connect
        calls = 0

        def counted():
            nonlocal calls
            calls += 1
            return original()

        db.connect = counted
        timings = []
        for _ in range(options.runs):
            start = time.perf_counter()
            result = downloads.status()
            timings.append((time.perf_counter() - start) * 1000)
            assert result['storage']['count'] == options.count
        print(f'{options.count} downloads, {options.runs} runs: {calls/options.runs:g} SQLite connections/request')
        print(f'median {statistics.median(timings):.2f} ms; min {min(timings):.2f} ms; max {max(timings):.2f} ms')


if __name__ == '__main__':
    main()
