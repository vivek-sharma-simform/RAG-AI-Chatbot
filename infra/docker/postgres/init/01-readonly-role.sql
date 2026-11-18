-- Non-negotiable 5: the agent connects as a read-only role.
-- Runs once, when the Postgres volume is first created.

CREATE ROLE finsight_ro LOGIN PASSWORD 'finsight_ro';  -- local only

GRANT CONNECT ON DATABASE finsight TO finsight_ro;
GRANT USAGE ON SCHEMA public TO finsight_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO finsight_ro;

-- Tables created later by the ingestion user (finsight) are readable, never writable.
ALTER DEFAULT PRIVILEGES FOR ROLE finsight IN SCHEMA public
    GRANT SELECT ON TABLES TO finsight_ro;

-- Belt and braces: block writes even if a grant slips through.
ALTER ROLE finsight_ro SET default_transaction_read_only = on;
