-- One past correction judged for replay. problem is empty if it can be repeated.
CREATE TABLE replay_cases (
    rule_id          INTEGER NOT NULL REFERENCES rules (rule_id),
    candidate_id     TEXT NOT NULL,
    repo             TEXT NOT NULL,
    subfolder        TEXT NOT NULL,
    commit_sha       TEXT NOT NULL,
    branch           TEXT NOT NULL,
    precision        TEXT NOT NULL CHECK (precision IN ('exact', 'inferred', 'unknown')),
    has_lost_changes INTEGER NOT NULL CHECK (has_lost_changes IN (0, 1)),
    prompt           TEXT NOT NULL,
    problem          TEXT NOT NULL,
    PRIMARY KEY (rule_id, candidate_id)
) STRICT;

-- Tokens and cost are in llm_calls under the same session id. problem says why a run proves
-- nothing, and is empty for a valid run.
CREATE TABLE replay_runs (
    session_id     TEXT PRIMARY KEY,
    rule_id        INTEGER NOT NULL,
    candidate_id   TEXT NOT NULL,
    arm            TEXT NOT NULL CHECK (arm IN ('without', 'with')),
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    started_at     TEXT NOT NULL,
    stop           TEXT NOT NULL CHECK (stop IN ('finished', 'decided', 'limit', 'failed')),
    actions        TEXT NOT NULL CHECK (json_valid(actions)),
    answer         TEXT NOT NULL,
    problem        TEXT NOT NULL,
    FOREIGN KEY (rule_id, candidate_id) REFERENCES replay_cases (rule_id, candidate_id)
) STRICT;

CREATE INDEX replay_runs_by_rule ON replay_runs (rule_id, candidate_id);

CREATE TABLE grades (
    session_id TEXT PRIMARY KEY REFERENCES replay_runs (session_id),
    grade      TEXT NOT NULL CHECK (grade IN ('passed', 'violated', 'undecided')),
    evidence   TEXT NOT NULL,
    graded_by  TEXT NOT NULL,
    graded_at  TEXT NOT NULL
) STRICT;
