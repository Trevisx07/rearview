CREATE TABLE embeddings (
    text_hash TEXT NOT NULL,
    model     TEXT NOT NULL,
    dimension INTEGER NOT NULL,
    vector    BLOB NOT NULL,
    PRIMARY KEY (text_hash, model)
) STRICT;

-- Clusters are never deleted. An inactive one keeps its members, so that it gets the same id
-- back if it returns, along with any rule and replay results attached to it.
CREATE TABLE clusters (
    cluster_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    medoid_rule TEXT NOT NULL,
    is_active   INTEGER NOT NULL CHECK (is_active IN (0, 1))
) STRICT;

CREATE TABLE cluster_members (
    cluster_id   INTEGER NOT NULL REFERENCES clusters (cluster_id),
    candidate_id TEXT NOT NULL REFERENCES candidates (candidate_id) ON DELETE CASCADE,
    PRIMARY KEY (cluster_id, candidate_id)
) STRICT;

CREATE TABLE cluster_projects (
    cluster_id  INTEGER NOT NULL REFERENCES clusters (cluster_id),
    project     TEXT NOT NULL,
    corrections INTEGER NOT NULL,
    PRIMARY KEY (cluster_id, project)
) STRICT;
