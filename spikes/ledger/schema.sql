-- SQLSTATEs raised here:
--   LG001 reverses_entry_id on a non-reversal, or missing on a reversal
--   LG002 reversal amount differs from the original
--   LG003 balance would go below 0
--   LG004 commitment kind is not payable or receivable
--   LG005 isolation level is not read committed
--   LG006 reversal target not reversible (other commitment, already reversed, a reversal)
--   LG007 entry currency differs from the commitment's
--   LG008 ledger_entry is append-only

CREATE TABLE commitment (
    id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id  uuid NOT NULL,
    kind     text NOT NULL,
    currency char(3) NOT NULL,
    status   text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'settled', 'written_off')),
    UNIQUE (id, user_id)
);

CREATE TABLE ledger_entry (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id           uuid NOT NULL,
    commitment_id     uuid NOT NULL,
    entry_type        text NOT NULL CHECK (entry_type IN
        ('principal', 'repayment', 'adjustment_up', 'adjustment_down', 'write_off', 'reversal')),
    amount            numeric(18,4) NOT NULL CHECK (amount > 0),
    currency          char(3) NOT NULL,
    reverses_entry_id uuid,
    idempotency_key   text NOT NULL,
    UNIQUE (user_id, idempotency_key),
    UNIQUE (id, user_id),
    FOREIGN KEY (reverses_entry_id, user_id) REFERENCES ledger_entry (id, user_id),
    -- an entry cannot be written on another user's commitment
    FOREIGN KEY (commitment_id, user_id) REFERENCES commitment (id, user_id)
);

CREATE INDEX ON ledger_entry (commitment_id);
CREATE UNIQUE INDEX ON ledger_entry (reverses_entry_id);

CREATE VIEW commitment_balance AS
SELECT c.id AS commitment_id,
       c.currency,
       COALESCE(SUM(CASE e.entry_type
           WHEN 'principal'       THEN  e.amount
           WHEN 'adjustment_up'   THEN  e.amount
           WHEN 'repayment'       THEN -e.amount
           WHEN 'adjustment_down' THEN -e.amount
           WHEN 'write_off'       THEN -e.amount
       END), 0) AS outstanding,
       COUNT(e.id) FILTER (WHERE e.entry_type = 'principal') AS principal_entries
FROM commitment c
LEFT JOIN ledger_entry e
       ON e.commitment_id = c.id
      AND e.entry_type <> 'reversal'
      AND NOT EXISTS (SELECT 1 FROM ledger_entry r WHERE r.reverses_entry_id = e.id)
WHERE c.kind IN ('payable', 'receivable')
GROUP BY c.id, c.currency;

-- Note: this runs before the unique constraint on idempotency_key, so a retried
-- entry that no longer fits the balance raises LG003, not a unique violation.
CREATE FUNCTION ledger_entry_validate() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    c        commitment;
    original ledger_entry;
    kind_of  text := NEW.entry_type;
    effect   numeric(18,4);
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE 'ledger writes require read committed' USING ERRCODE = 'LG005';
    END IF;

    -- Serialises writers per commitment. Under read committed, the statements
    -- below take new snapshots and see what the previous lock holder committed.
    SELECT * INTO c FROM commitment WHERE id = NEW.commitment_id FOR UPDATE;

    IF c.kind NOT IN ('payable', 'receivable') THEN
        RAISE 'commitment kind % has no ledger', c.kind USING ERRCODE = 'LG004';
    END IF;
    IF NEW.currency <> c.currency THEN
        RAISE 'currency % differs from %', NEW.currency, c.currency USING ERRCODE = 'LG007';
    END IF;
    IF (NEW.entry_type = 'reversal') <> (NEW.reverses_entry_id IS NOT NULL) THEN
        RAISE 'reverses_entry_id belongs to reversals only' USING ERRCODE = 'LG001';
    END IF;

    IF NEW.entry_type = 'reversal' THEN
        SELECT * INTO original FROM ledger_entry
         WHERE id = NEW.reverses_entry_id AND commitment_id = NEW.commitment_id;
        IF NOT FOUND OR original.entry_type = 'reversal'
           OR EXISTS (SELECT 1 FROM ledger_entry WHERE reverses_entry_id = original.id) THEN
            RAISE 'entry cannot be reversed' USING ERRCODE = 'LG006';
        END IF;
        IF NEW.amount <> original.amount THEN
            RAISE 'reversal amount differs from the original' USING ERRCODE = 'LG002';
        END IF;
        kind_of := original.entry_type;
    END IF;

    effect := CASE WHEN kind_of IN ('principal', 'adjustment_up') THEN NEW.amount ELSE -NEW.amount END;
    IF NEW.entry_type = 'reversal' THEN
        effect := -effect;
    END IF;

    IF (SELECT outstanding FROM commitment_balance WHERE commitment_id = c.id) + effect < 0 THEN
        RAISE 'balance would go below zero' USING ERRCODE = 'LG003';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION ledger_entry_set_status() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE commitment c
       SET status = CASE
               WHEN b.outstanding > 0 THEN 'open'
               WHEN NEW.entry_type = 'write_off' THEN 'written_off'
               ELSE 'settled'
           END
      FROM commitment_balance b
     WHERE c.id = NEW.commitment_id AND b.commitment_id = c.id;
    RETURN NULL;
END $$;

CREATE FUNCTION ledger_entry_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE 'ledger_entry is append-only' USING ERRCODE = 'LG008';
END $$;

CREATE TRIGGER validate BEFORE INSERT ON ledger_entry
    FOR EACH ROW EXECUTE FUNCTION ledger_entry_validate();
CREATE TRIGGER set_status AFTER INSERT ON ledger_entry
    FOR EACH ROW EXECUTE FUNCTION ledger_entry_set_status();
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON ledger_entry
    FOR EACH ROW EXECUTE FUNCTION ledger_entry_append_only();
