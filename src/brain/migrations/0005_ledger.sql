-- spec-ledger.md section 2. `app` reads these and writes neither; the functions that write come later.
-- A CHECK accepts NaN as above zero, so each amount refuses it by name.

CREATE TABLE money (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    item_id uuid NOT NULL,
    direction text NOT NULL CHECK (direction IN ('owe', 'owed', 'held', 'advance')),
    currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    agreed_total numeric(18,4) CHECK (agreed_total > 0 AND agreed_total <> 'NaN'),
    usual_amount numeric(18,4) CHECK (usual_amount > 0 AND usual_amount <> 'NaN'),
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, item_id),
    FOREIGN KEY (user_id, item_id) REFERENCES item (user_id, id),
    CHECK (agreed_total IS NULL OR direction = 'advance')
);

CREATE TABLE ledger_entry (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    item_id uuid NOT NULL,
    entry_type text NOT NULL CHECK (entry_type IN
        ('principal', 'repayment', 'adjustment_up', 'adjustment_down', 'write_off', 'occurrence_payment', 'reversal')),
    amount numeric(18,4) NOT NULL CHECK (amount > 0 AND amount <> 'NaN'),
    currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    occurred_on date NOT NULL,
    recorded_at timestamptz NOT NULL,
    reverses_entry_id uuid,
    request_key text NOT NULL,
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, request_key),
    UNIQUE (user_id, item_id, id),
    UNIQUE (user_id, reverses_entry_id),
    FOREIGN KEY (user_id, item_id) REFERENCES money (user_id, item_id),
    -- A reversal is of an entry of the same item.
    FOREIGN KEY (user_id, item_id, reverses_entry_id) REFERENCES ledger_entry (user_id, item_id, id),
    CHECK ((entry_type = 'reversal') = (reverses_entry_id IS NOT NULL))
);

CREATE FUNCTION ledger_entry_append_only() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    RAISE 'ledger_entry is append-only' USING ERRCODE = 'LG008';
END
$$;

CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON ledger_entry
    FOR EACH ROW EXECUTE FUNCTION ledger_entry_append_only();
CREATE TRIGGER append_only_truncate BEFORE TRUNCATE ON ledger_entry
    FOR EACH STATEMENT EXECUTE FUNCTION ledger_entry_append_only();

ALTER TABLE money ENABLE ROW LEVEL SECURITY;
ALTER TABLE money FORCE ROW LEVEL SECURITY;
ALTER TABLE ledger_entry ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_entry FORCE ROW LEVEL SECURITY;

CREATE POLICY per_user ON money
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON ledger_entry
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

-- No balance is stored. A live entry is neither a reversal nor reversed.
CREATE VIEW item_balance WITH (security_invoker = true) AS
SELECT m.user_id,
       m.item_id,
       m.direction,
       m.currency,
       COALESCE(sum(CASE
           WHEN e.entry_type IN ('principal', 'adjustment_up') THEN e.amount
           WHEN e.entry_type IN ('repayment', 'adjustment_down', 'write_off') THEN -e.amount
       END), 0) AS outstanding,
       count(e.id) = 0 AS missing
FROM money AS m
LEFT JOIN ledger_entry AS e
       ON e.user_id = m.user_id
      AND e.item_id = m.item_id
      AND e.entry_type <> 'reversal'
      AND NOT EXISTS (
          SELECT FROM ledger_entry AS r WHERE r.user_id = e.user_id AND r.reverses_entry_id = e.id
      )
GROUP BY m.user_id, m.item_id, m.direction, m.currency;

GRANT SELECT ON money, ledger_entry, item_balance TO app;
