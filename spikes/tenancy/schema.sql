-- Applied on top of ../ledger/schema.sql, by a superuser. The composite
-- (commitment_id, user_id) foreign key is already there.

CREATE ROLE owner  LOGIN PASSWORD 'spike';
CREATE ROLE app    LOGIN PASSWORD 'spike';
CREATE ROLE ticker LOGIN PASSWORD 'spike' BYPASSRLS;

ALTER TABLE commitment OWNER TO owner;
ALTER TABLE ledger_entry OWNER TO owner;
ALTER VIEW commitment_balance OWNER TO owner;
ALTER VIEW commitment_balance SET (security_invoker = true);

GRANT USAGE ON SCHEMA public TO owner, app, ticker;
-- The ledger triggers run as the caller: they lock and update the commitment.
GRANT SELECT, INSERT, UPDATE ON commitment TO app;
GRANT SELECT, INSERT ON ledger_entry TO app;
GRANT SELECT ON commitment, ledger_entry, commitment_balance TO ticker;
GRANT SELECT ON commitment_balance TO app;

ALTER TABLE commitment ENABLE ROW LEVEL SECURITY;
ALTER TABLE commitment FORCE ROW LEVEL SECURITY;
ALTER TABLE ledger_entry ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_entry FORCE ROW LEVEL SECURITY;

CREATE POLICY per_user ON commitment
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON ledger_entry
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
