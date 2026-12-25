-- The sample is drawn once and kept, so that labelling can stop and resume.
-- weight is how many candidates of its stratum one sampled candidate stands for.
CREATE TABLE labels (
    candidate_id TEXT PRIMARY KEY REFERENCES candidates (candidate_id),
    position     INTEGER NOT NULL,
    stratum      TEXT NOT NULL,
    weight       REAL NOT NULL,
    answer       TEXT CHECK (answer IN ('yes', 'no', 'skip')),
    labelled_at  TEXT
) STRICT;
