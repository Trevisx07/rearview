-- What the model said about rules that distance left alone. Kept by input, so that the same
-- question is asked once. Groups are stored as rule texts and can be applied again later.
CREATE TABLE consolidations (
    input_hash     TEXT NOT NULL,
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    groups         TEXT NOT NULL CHECK (json_valid(groups)),
    created_at     TEXT NOT NULL,
    PRIMARY KEY (input_hash, model, prompt_version)
) STRICT;

-- Empty for members found by distance. Otherwise why the model added this one.
ALTER TABLE cluster_members ADD COLUMN reason TEXT NOT NULL DEFAULT '';
