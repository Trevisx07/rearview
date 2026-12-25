-- One rule per cluster. The cluster id is stable, so a rule keeps its results across reruns.
CREATE TABLE rules (
    rule_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    cluster_id     INTEGER NOT NULL UNIQUE REFERENCES clusters (cluster_id),
    text           TEXT NOT NULL,
    scope          TEXT NOT NULL CHECK (scope IN ('project', 'user')),
    project        TEXT,
    kind           TEXT NOT NULL CHECK (kind IN ('claude_md', 'skill')),
    procedure      TEXT NOT NULL,
    grading        TEXT NOT NULL CHECK (grading IN ('code', 'judge')),
    state          TEXT NOT NULL CHECK (state IN ('proposed', 'tested', 'accepted', 'rejected')),
    -- The line that already says this and its file. Empty if there is none.
    present_line   TEXT NOT NULL,
    present_in     TEXT NOT NULL,
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    created_at     TEXT NOT NULL
) STRICT;

-- Every check that was tried, with how it did against history. At most one is in use per rule.
CREATE TABLE checks (
    rule_id        INTEGER NOT NULL REFERENCES rules (rule_id),
    attempt        INTEGER NOT NULL,
    spec           TEXT NOT NULL CHECK (json_valid(spec)),
    flagged_cases  INTEGER NOT NULL,
    cases          INTEGER NOT NULL,
    flagged_others INTEGER NOT NULL,
    others         INTEGER NOT NULL,
    problem        TEXT NOT NULL,
    PRIMARY KEY (rule_id, attempt)
) STRICT;
