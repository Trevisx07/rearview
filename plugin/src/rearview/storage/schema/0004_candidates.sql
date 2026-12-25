-- candidate_id is the record_id of the event that carries the correction.
CREATE TABLE candidates (
    candidate_id TEXT PRIMARY KEY,
    session_id   TEXT NOT NULL REFERENCES sessions (session_id),
    occurred_at  TEXT NOT NULL,
    window       TEXT NOT NULL,
    window_hash  TEXT NOT NULL
) STRICT;

CREATE INDEX candidates_by_session ON candidates (session_id);
CREATE INDEX candidates_by_window ON candidates (window_hash);

CREATE TABLE candidate_signals (
    candidate_id TEXT NOT NULL REFERENCES candidates (candidate_id) ON DELETE CASCADE,
    heuristic    TEXT NOT NULL,
    version      INTEGER NOT NULL,
    PRIMARY KEY (candidate_id, heuristic)
) STRICT;

-- What a session looked like when it was last searched. A difference means search again.
CREATE TABLE detected_sessions (
    session_id  TEXT PRIMARY KEY REFERENCES sessions (session_id),
    fingerprint TEXT NOT NULL
) STRICT;
