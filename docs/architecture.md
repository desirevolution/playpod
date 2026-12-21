# Playback architecture

- `Player` owns the serialized MPD state machine and coordinates source changes,
  progress, undo, announcements and the sleep deadline. MPD I/O stays outside
  SQLite transactions.
- `PlaybackState` owns persisted playback/status data; `SleepTimer` operates on
  the same persisted state without MPD I/O.
- `QueueStore` owns queue persistence and revision. The caller holds the player
  lock. `random_candidates` defines catalog eligibility for both playback targets.
- `Speech` guards title/mode TTS generation against obsolete playback intents.
  `AnnouncementQueue` owns persistent FIFO jobs and the background worker;
  the coordinator alone performs MPD handoffs/restoration.
- On the frontend, `PlaybackController` is the typed boundary for both
  `MpdController` (REST adapter) and `BrowserPlayer` (local audio/timer/queue).
  The UI issues commands, not playback URL paths. The shared HTTP client and
  library loader handle transport and catalog requests independently.

REST v1, the schema (version 9), storage keys and existing migration backups
are unchanged. Browser playback remains independent of the MPD queue and timer.
