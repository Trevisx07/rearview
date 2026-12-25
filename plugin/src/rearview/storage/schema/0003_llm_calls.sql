CREATE TABLE llm_calls (
    call_id               INTEGER PRIMARY KEY,
    session_id            TEXT NOT NULL,
    started_at            TEXT NOT NULL,
    purpose               TEXT NOT NULL,
    model                 TEXT NOT NULL,
    prompt_version        TEXT NOT NULL,
    items                 INTEGER NOT NULL,
    input_tokens          INTEGER NOT NULL,
    cache_creation_tokens INTEGER NOT NULL,
    cache_read_tokens     INTEGER NOT NULL,
    output_tokens         INTEGER NOT NULL,
    cost_usd              REAL NOT NULL,
    duration_ms           INTEGER NOT NULL,
    error                 TEXT
) STRICT;

CREATE INDEX llm_calls_by_session ON llm_calls (session_id);

-- Same view as before, now without sessions this tool started itself.
DROP VIEW moments;
CREATE VIEW moments AS
SELECT *
FROM events AS event
WHERE event.session_id NOT IN (SELECT session_id FROM llm_calls)
  AND (
    event.kind <> 'permission_requested'
    OR NOT EXISTS (
        SELECT 1
        FROM events AS outcome
        WHERE outcome.session_id = event.session_id
          AND outcome.occurred_at >= event.occurred_at
          AND outcome.kind IN ('tool_succeeded', 'tool_failed', 'tool_denied')
          AND outcome.tool_name IS event.tool_name
          AND outcome.input_hash IS event.input_hash
    )
  );
