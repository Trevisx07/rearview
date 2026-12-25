-- The redaction rules that stored text has been through. One row at most.
CREATE TABLE redaction_state (
    version INTEGER NOT NULL
) STRICT;
