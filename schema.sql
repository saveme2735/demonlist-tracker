PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS levels (
    gd_id INTEGER PRIMARY KEY,
    global_id INTEGER NOT NULL UNIQUE,
    name TEXT NOT NULL,
    position INTEGER,
    pointer_position INTEGER,
    first_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS by_position ON levels(position);

CREATE TABLE IF NOT EXISTS source_levels (
    source TEXT NOT NULL,
    remote_id TEXT NOT NULL,
    gd_id INTEGER NOT NULL REFERENCES levels,
    payload TEXT NOT NULL,
    updated TEXT NOT NULL,
    PRIMARY KEY(source,remote_id)
);
CREATE INDEX IF NOT EXISTS source_gd ON source_levels(gd_id);

-- Global publishes the full score and minimum percent in the level catalog.
-- Keep scores separate from player history when a level changes rank.
CREATE VIEW IF NOT EXISTS global_level_points AS
WITH scores AS (
    SELECT gd_id, CAST(json_extract(payload,'$.points') AS REAL) AS completion_points,
           json_extract(payload,'$.list_percent') AS list_percent
    FROM source_levels WHERE source='global'
)
SELECT gd_id, completion_points, list_percent,
       CASE WHEN list_percent BETWEEN 1 AND 99
            THEN round(completion_points / 4, 2) END AS progress_points
FROM scores;

CREATE TABLE IF NOT EXISTS global_history (
    date TEXT NOT NULL,
    global_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY(date,global_id)
);
CREATE INDEX IF NOT EXISTS past_global ON global_history(global_id,date);

CREATE TABLE IF NOT EXISTS players (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nickname TEXT NOT NULL,
    initial_country TEXT,
    initial_at TEXT,
    country TEXT,
    profiles TEXT NOT NULL DEFAULT '[]',
    possible_matches TEXT NOT NULL DEFAULT '[]',
    redirect_to INTEGER REFERENCES players,
    first_seen TEXT NOT NULL,
    CHECK (redirect_to IS NULL OR redirect_to < id)
);
CREATE INDEX IF NOT EXISTS by_nick ON players(nickname COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS achievements (
    id INTEGER PRIMARY KEY,
    player_id INTEGER NOT NULL REFERENCES players,
    gd_id INTEGER NOT NULL REFERENCES levels,
    progress INTEGER NOT NULL CHECK(progress BETWEEN 1 AND 100),
    kind TEXT NOT NULL,
    video_key TEXT
);
CREATE INDEX IF NOT EXISTS by_player ON achievements(player_id,gd_id);
CREATE INDEX IF NOT EXISTS by_level ON achievements(gd_id,progress,player_id);

CREATE TABLE IF NOT EXISTS confirmations (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    remote_id TEXT NOT NULL,
    gd_id INTEGER NOT NULL REFERENCES levels,
    origin_id INTEGER NOT NULL REFERENCES players,
    source_user TEXT NOT NULL,
    nickname TEXT NOT NULL,
    progress INTEGER NOT NULL CHECK(progress BETWEEN 1 AND 100),
    kind TEXT NOT NULL CHECK(kind IN ('verification','completion','progress')),
    video TEXT,
    video_key TEXT,
    achieved_at TEXT,
    approved_at TEXT,
    deleted INTEGER NOT NULL DEFAULT 0,
    raw TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    updated TEXT NOT NULL,
    achievement_id INTEGER REFERENCES achievements DEFERRABLE INITIALLY DEFERRED,
    UNIQUE(source,remote_id)
);
CREATE INDEX IF NOT EXISTS by_video ON confirmations(video_key,source) WHERE video_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS by_achievement ON confirmations(achievement_id);
CREATE INDEX IF NOT EXISTS by_origin ON confirmations(origin_id,deleted);
CREATE INDEX IF NOT EXISTS confirmations_by_level ON confirmations(gd_id);

CREATE VIEW IF NOT EXISTS global_record_points AS
SELECT c.id AS confirmation_id, c.gd_id, c.progress,
       CASE WHEN c.progress=100 THEN g.completion_points
            WHEN c.progress=g.list_percent THEN g.progress_points
            WHEN g.list_percent BETWEEN 1 AND 98 AND c.progress>g.list_percent
            THEN round(g.completion_points / 4 * (1.0 + (c.progress-g.list_percent) / (99.0-g.list_percent)), 2)
       END AS points
FROM confirmations c JOIN global_level_points g ON g.gd_id=c.gd_id
WHERE c.source='global';

-- Свидетельства совпадения сохраняются, даже если ссылки позже отредактированы.
CREATE TABLE IF NOT EXISTS links (
    video_key TEXT NOT NULL,
    left_id INTEGER NOT NULL REFERENCES players,
    right_id INTEGER NOT NULL REFERENCES players,
    first_seen TEXT NOT NULL,
    PRIMARY KEY(video_key,left_id,right_id)
);
CREATE TABLE IF NOT EXISTS excluded_videos (
    video_key TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS conflicts (
    left_id INTEGER NOT NULL REFERENCES players,
    right_id INTEGER NOT NULL REFERENCES players,
    videos INTEGER NOT NULL,
    PRIMARY KEY(left_id,right_id)
);
CREATE INDEX IF NOT EXISTS conflicts_right ON conflicts(right_id);
CREATE INDEX IF NOT EXISTS linked_origins ON links(left_id,right_id);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    observed_at TEXT NOT NULL,
    entity TEXT NOT NULL,
    identifier TEXT NOT NULL,
    event TEXT NOT NULL,
    previous TEXT,
    current TEXT
);
CREATE INDEX IF NOT EXISTS by_entity ON events(entity,identifier,observed_at);
CREATE TABLE IF NOT EXISTS imports (
    file TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    observed_at TEXT NOT NULL
);

CREATE VIEW IF NOT EXISTS results AS
SELECT gd_id, player_id, max(progress) AS progress,
       max(kind='verification') AS verified, count(*) AS attempts
  FROM achievements GROUP BY gd_id,player_id;
CREATE VIEW IF NOT EXISTS player_stats AS
SELECT player_id, count(*) AS levels, sum(progress=100) AS completed,
       sum(verified) AS verified, sum(attempts) AS achievements
  FROM results GROUP BY player_id;

CREATE TRIGGER IF NOT EXISTS confirmation_changed BEFORE UPDATE OF raw,deleted,video,progress,origin_id ON confirmations
WHEN OLD.raw IS NOT NEW.raw OR OLD.deleted != NEW.deleted OR OLD.video IS NOT NEW.video
  OR OLD.progress != NEW.progress OR OLD.origin_id != NEW.origin_id
BEGIN
    INSERT INTO events(observed_at,entity,identifier,event,previous,current)
    VALUES(NEW.updated,'confirmation',OLD.source||':'||OLD.remote_id,
           CASE WHEN NEW.deleted > OLD.deleted THEN 'deleted'
                WHEN NEW.deleted < OLD.deleted THEN 'restored' ELSE 'changed' END,
           OLD.raw,NEW.raw);
END;
