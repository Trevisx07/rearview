CREATE TABLE sessions (
    session_id     TEXT PRIMARY KEY,
    project        TEXT NOT NULL,
    first_event_at TEXT NOT NULL,
    last_event_at  TEXT NOT NULL
) STRICT;

CREATE TABLE events (
    id            INTEGER PRIMARY KEY,
    record_id     TEXT NOT NULL UNIQUE,
    moment_key    TEXT NOT NULL,
    session_id    TEXT NOT NULL REFERENCES sessions (session_id),
    kind          TEXT NOT NULL,
    source        TEXT NOT NULL CHECK (source IN ('hook', 'transcript')),
    occurred_at   TEXT NOT NULL,
    cwd           TEXT NOT NULL,
    git_branch    TEXT,
    prompt_id     TEXT,
    agent_id      TEXT,
    tool_name     TEXT,
    tool_use_id   TEXT,
    input_hash    TEXT,
    prompt_origin TEXT,
    denied_by     TEXT,
    payload       TEXT NOT NULL CHECK (json_valid(payload)),
    truncated     INTEGER NOT NULL CHECK (truncated IN (0, 1))
) STRICT;

CREATE INDEX events_by_moment ON events (moment_key, source);
CREATE INDEX events_by_session ON events (session_id, occurred_at);
CREATE INDEX events_by_kind ON events (kind, occurred_at);

-- The read surface for detection. A permission request carries no tool_use_id, so it is
-- matched to its outcome by input and hidden once that outcome is known.
CREATE VIEW moments AS
SELECT *
FROM events AS event
WHERE event.kind <> 'permission_requested'
   OR NOT EXISTS (
        SELECT 1
        FROM events AS outcome
        WHERE outcome.session_id = event.session_id
          AND outcome.occurred_at >= event.occurred_at
          AND outcome.kind IN ('tool_succeeded', 'tool_failed', 'tool_denied')
          AND outcome.tool_name IS event.tool_name
          AND outcome.input_hash IS event.input_hash
   );
