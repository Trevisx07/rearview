-- version names the prompt and thresholds that a check was tried under. Only attempts of the
-- rule's current version count, older ones stay as history.
ALTER TABLE rules ADD COLUMN check_version TEXT NOT NULL DEFAULT '';
ALTER TABLE checks ADD COLUMN version TEXT NOT NULL DEFAULT '';
