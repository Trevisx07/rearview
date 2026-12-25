-- Kept apart from events because live event rows are replaced by transcript rows, and the
-- transcript does not know the commit.
CREATE TABLE git_snapshots (
    session_id  TEXT NOT NULL REFERENCES sessions (session_id),
    observed_at TEXT NOT NULL,
    precision   TEXT NOT NULL CHECK (precision IN ('exact', 'inferred', 'unknown')),
    commit_sha  TEXT,
    branch      TEXT,
    dirty       INTEGER CHECK (dirty IN (0, 1)),
    PRIMARY KEY (session_id, observed_at)
) STRICT;
