CREATE TABLE asks (
    id TEXT PRIMARY KEY,
    turn TEXT NOT NULL,
    position INTEGER NOT NULL UNIQUE,
    body TEXT NOT NULL,
    outcome TEXT);

CREATE TABLE attachments (
    id TEXT PRIMARY KEY,
    body TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    at TEXT NOT NULL,
    message TEXT,
    kept INTEGER NOT NULL DEFAULT 0
  );

CREATE TABLE calls (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    body TEXT NOT NULL,
    ended INTEGER NOT NULL DEFAULT 0
  );

CREATE TABLE day_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    day TEXT NOT NULL,
    body TEXT NOT NULL,
    dream TEXT
  );

CREATE TABLE desk (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    body TEXT NOT NULL
  );

CREATE TABLE devices (
    id TEXT PRIMARY KEY,
    apns_token TEXT NOT NULL,
    environment TEXT NOT NULL,
    notification_key TEXT NOT NULL,
    key_id TEXT NOT NULL,
    registered_at TEXT NOT NULL
  );

CREATE TABLE done (
    id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    body TEXT NOT NULL,
    undo_with TEXT
  );

CREATE TABLE dreams (
    id TEXT PRIMARY KEY,
    slot TEXT NOT NULL,
    started_at TEXT NOT NULL,
    body TEXT NOT NULL
  );

CREATE TABLE events (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    type TEXT NOT NULL,
    at TEXT NOT NULL,
    body TEXT NOT NULL
  );

CREATE TABLE kumo_blocks (
    uid TEXT PRIMARY KEY,
    start TEXT NOT NULL,
    body TEXT NOT NULL
  );

CREATE TABLE life_lines (
    key TEXT PRIMARY KEY,
    basis TEXT NOT NULL,
    body TEXT NOT NULL,
    at TEXT NOT NULL
  );

CREATE TABLE location_batches (
    id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    result TEXT NOT NULL
  );

CREATE TABLE location_days (
    day TEXT PRIMARY KEY,
    body TEXT NOT NULL
  );

CREATE TABLE location_heat (
    day TEXT NOT NULL,
    cell TEXT NOT NULL,
    seconds REAL NOT NULL, latitude_seconds REAL, longitude_seconds REAL,
    PRIMARY KEY (day, cell)
  ) WITHOUT ROWID;

CREATE TABLE location_photos (
    taken_at INTEGER PRIMARY KEY,
    day TEXT NOT NULL,
    time_zone TEXT NOT NULL,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    placemark TEXT
  );

CREATE TABLE location_points (
    at INTEGER NOT NULL,
    source TEXT NOT NULL,
    day TEXT NOT NULL,
    time_zone TEXT NOT NULL,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    accuracy REAL NOT NULL,
    speed REAL,
    course REAL,
    altitude REAL,
    PRIMARY KEY (at, source)
  ) WITHOUT ROWID;

CREATE TABLE location_visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    arrived_at INTEGER,
    departed_at INTEGER,
    day TEXT NOT NULL,
    until_day TEXT,
    time_zone TEXT NOT NULL,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    accuracy REAL NOT NULL,
    placemark TEXT,
    place TEXT,
    seeded INTEGER NOT NULL DEFAULT 0,
    photos INTEGER NOT NULL DEFAULT 0
  );

CREATE TABLE made (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    changed_at TEXT NOT NULL,
    body TEXT NOT NULL
  );

CREATE TABLE made_changes (
    made TEXT NOT NULL,
    version INTEGER NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (made, version)
  );

CREATE TABLE made_contents (
    made TEXT NOT NULL,
    version INTEGER NOT NULL,
    content TEXT NOT NULL,
    PRIMARY KEY (made, version)
  );

CREATE TABLE made_states (
    made TEXT PRIMARY KEY,
    state TEXT NOT NULL
  );

CREATE TABLE memory_changes (
    id TEXT PRIMARY KEY,
    address TEXT NOT NULL,
    title TEXT NOT NULL,
    file TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    at TEXT NOT NULL,
    before_sha TEXT,
    note TEXT
  , learnt TEXT);

CREATE TABLE memory_chunks (
    id INTEGER PRIMARY KEY,
    address TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT,
    text TEXT NOT NULL,
    at TEXT NOT NULL,
    vector BLOB
  );

CREATE VIRTUAL TABLE memory_text USING fts5(text);

CREATE TABLE messages (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL UNIQUE,
    role TEXT NOT NULL,
    kind TEXT,
    turn TEXT,
    text TEXT NOT NULL,
    at TEXT NOT NULL,
    ended_at TEXT,
    outcome TEXT,
    error TEXT,
    answers TEXT,
    attachments TEXT,
    spoken TEXT,
    done TEXT
  , urgent INTEGER NOT NULL DEFAULT 0, thread TEXT, quotes TEXT, share TEXT, in_search INTEGER NOT NULL DEFAULT 0);

CREATE TABLE motion_changes (
    motion TEXT NOT NULL,
    version INTEGER NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (motion, version)
  );

CREATE TABLE motion_states (
    motion TEXT PRIMARY KEY,
    state TEXT NOT NULL
  );

CREATE TABLE motions (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    status TEXT NOT NULL,
    changed_at TEXT NOT NULL,
    body TEXT NOT NULL
  );

CREATE TABLE pairing_codes (
    hash TEXT PRIMARY KEY,
    expires_at TEXT NOT NULL,
    device_name TEXT
  );

CREATE TABLE pending (
    position INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    message TEXT UNIQUE,
    turn TEXT UNIQUE,
    retry_of TEXT UNIQUE
  );

CREATE TABLE places (
    id TEXT PRIMARY KEY,
    body TEXT NOT NULL
  );

CREATE TABLE questions (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    body TEXT NOT NULL
  );

CREATE TABLE recordings (
    attachment TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    body TEXT NOT NULL,
    transcript TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    read INTEGER NOT NULL DEFAULT 0,
    followed_up INTEGER NOT NULL DEFAULT 0
  );

CREATE TABLE senders (
    address TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    at TEXT NOT NULL
  );

CREATE TABLE settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
  );

CREATE TABLE shares (
    id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    body TEXT NOT NULL
  );

CREATE TABLE shown_files (
    attachment TEXT PRIMARY KEY,
    file TEXT NOT NULL,
    version INTEGER NOT NULL,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    body TEXT NOT NULL,
    UNIQUE (file, version)
  );

CREATE TABLE steps (
    id TEXT PRIMARY KEY,
    turn TEXT NOT NULL,
    position INTEGER NOT NULL UNIQUE,
    body TEXT NOT NULL,
    outcome TEXT
  );

CREATE TABLE threads (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    state TEXT NOT NULL,
    started_at TEXT NOT NULL,
    last_at TEXT NOT NULL,
    anchor TEXT,
    body TEXT NOT NULL
  );

CREATE TABLE tokens (
    hash TEXT PRIMARY KEY,
    device_name TEXT NOT NULL,
    created_at TEXT NOT NULL
  );

CREATE TABLE tracks (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    body TEXT NOT NULL
  );

CREATE TABLE turns (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL UNIQUE,
    inputs TEXT NOT NULL,
    read TEXT NOT NULL DEFAULT '[]',
    retry_of TEXT,
    status TEXT,
    has_started_reply INTEGER NOT NULL DEFAULT 0,
    outcome TEXT,
    error TEXT
  , thread TEXT);

CREATE TABLE wake_ups (
    id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    body TEXT NOT NULL
  );
