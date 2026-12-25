-- note is a remark for the reader, such as that the cluster mixes several mistakes.
ALTER TABLE rules ADD COLUMN note TEXT NOT NULL DEFAULT '';
ALTER TABLE rules ADD COLUMN decided_at TEXT NOT NULL DEFAULT '';
ALTER TABLE rules ADD COLUMN decision_reason TEXT NOT NULL DEFAULT '';

-- Files that hold our block. was_created means there was no file before.
CREATE TABLE applied_files (
    path        TEXT PRIMARY KEY,
    was_created INTEGER NOT NULL CHECK (was_created IN (0, 1)),
    applied_at  TEXT NOT NULL
) STRICT;
