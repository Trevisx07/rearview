-- How closely a replay repeats the original: A exact commit, B files rebuilt from the
-- transcript, C the request alone. Runs keep the level they were made at.
ALTER TABLE replay_cases DROP COLUMN has_lost_changes;
ALTER TABLE replay_cases ADD COLUMN level TEXT NOT NULL DEFAULT '';
ALTER TABLE replay_cases ADD COLUMN rebuilt_files INTEGER NOT NULL DEFAULT 0;
ALTER TABLE replay_cases ADD COLUMN caveats TEXT NOT NULL DEFAULT '';
ALTER TABLE replay_runs ADD COLUMN level TEXT NOT NULL DEFAULT 'A';

-- Whether a request makes sense without the project's files. Decided by a model, once.
CREATE TABLE file_needs (
    candidate_id   TEXT NOT NULL,
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    needs_files    INTEGER NOT NULL CHECK (needs_files IN (0, 1)),
    reason         TEXT NOT NULL,
    PRIMARY KEY (candidate_id, model, prompt_version)
) STRICT;
