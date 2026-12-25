-- Keyed by content, so the same window is never judged twice by the same prompt and model.
CREATE TABLE verdicts (
    window_hash      TEXT NOT NULL,
    prompt_version   TEXT NOT NULL,
    model            TEXT NOT NULL,
    is_correction    INTEGER NOT NULL CHECK (is_correction IN (0, 1)),
    confidence       REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    category         TEXT NOT NULL,
    what_agent_did   TEXT NOT NULL,
    what_user_wanted TEXT NOT NULL,
    generalizable    INTEGER NOT NULL CHECK (generalizable IN (0, 1)),
    canonical_rule   TEXT NOT NULL,
    judged_at        TEXT NOT NULL,
    PRIMARY KEY (window_hash, prompt_version, model)
) STRICT;
