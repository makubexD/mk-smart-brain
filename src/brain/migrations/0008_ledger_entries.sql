-- spec-ledger.md sections 3, 4 and 6: writing entries. No error carries an amount, which the server would log.
-- Both lock the item, then the money row, and only then look up the request key, so a retry that waited behind
-- the first call gets its entry and not a refusal.

CREATE FUNCTION record_entry(
    item_id uuid, entry_id uuid, completion_id uuid, entry_type text, amount numeric, currency text,
    occurred_on date, request_key text, at timestamptz
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    found_item public.item;
    record public.money;
    earlier public.ledger_entry;
    change numeric;
    left_over numeric;
BEGIN
    PERFORM public.require_read_committed();
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = record_entry.item_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT * INTO record FROM public.money AS m
    WHERE m.user_id = found_item.user_id AND m.item_id = found_item.id FOR UPDATE;

    -- Refused here, not left to the table: its error would print the row.
    IF record_entry.amount IS NULL THEN
        RAISE 'not a valid amount' USING ERRCODE = 'LG013';
    END IF;
    IF record_entry.entry_id IS NULL OR record_entry.completion_id IS NULL OR record_entry.entry_type IS NULL
        OR record_entry.currency IS NULL OR record_entry.occurred_on IS NULL OR record_entry.request_key IS NULL
        OR record_entry.at IS NULL
    THEN
        RAISE null_value_not_allowed USING MESSAGE = 'an entry needs every value';
    END IF;
    -- A value Python cannot read would break the history for good: entries are never changed.
    IF record_entry.at NOT BETWEEN TIMESTAMPTZ '0001-01-02 00:00Z' AND TIMESTAMPTZ '9999-12-30 00:00Z'
        -- A day ahead of UTC is today in zones east of it.
        OR record_entry.occurred_on NOT BETWEEN DATE '0001-01-01' AND (record_entry.at AT TIME ZONE 'UTC')::date + 1
    THEN
        RAISE invalid_parameter_value USING MESSAGE = 'not a valid day or instant';
    END IF;

    SELECT * INTO earlier FROM public.ledger_entry AS e WHERE e.request_key = record_entry.request_key;
    IF FOUND THEN
        IF earlier.item_id = found_item.id AND earlier.entry_type = record_entry.entry_type
            AND earlier.entry_type <> 'reversal' AND earlier.amount = record_entry.amount
        THEN
            RETURN earlier.id;
        END IF;
        RAISE unique_violation USING MESSAGE = 'the request key was used for something else';
    END IF;

    IF found_item.state = 'dropped' THEN
        RAISE 'the item is dropped' USING ERRCODE = 'LG010';
    END IF;
    -- A reversal and an occurrence payment are refused here too.
    IF record.id IS NULL OR NOT (
        record_entry.entry_type IN ('principal', 'repayment')
        OR (record_entry.entry_type IN ('adjustment_up', 'adjustment_down', 'write_off')
            AND record.direction IN ('owe', 'owed'))
    ) THEN
        RAISE 'the type is not allowed for this item' USING ERRCODE = 'LG009';
    END IF;
    -- NaN is above every number, so the upper bound refuses it too.
    IF record_entry.amount <= 0 OR record_entry.amount >= 100000000000000
        OR record_entry.amount <> round(record_entry.amount, 2)
    THEN
        RAISE 'not a valid amount' USING ERRCODE = 'LG013';
    END IF;
    IF record_entry.currency <> record.currency THEN
        RAISE 'the currency differs' USING ERRCODE = 'LG007';
    END IF;

    change := CASE
        WHEN record_entry.entry_type IN ('principal', 'adjustment_up') THEN record_entry.amount
        ELSE -record_entry.amount
    END;
    SELECT b.outstanding + change INTO left_over FROM public.item_balance AS b
    WHERE b.user_id = found_item.user_id AND b.item_id = found_item.id;
    IF left_over < 0 THEN
        RAISE 'the balance would go below zero' USING ERRCODE = 'LG001';
    END IF;

    INSERT INTO public.ledger_entry (id, user_id, item_id, entry_type, amount, currency, occurred_on, recorded_at,
        request_key)
    VALUES (record_entry.entry_id, found_item.user_id, found_item.id, record_entry.entry_type, record_entry.amount,
        record_entry.currency, record_entry.occurred_on, record_entry.at, record_entry.request_key);

    -- Section 4: debts close and reopen by their entries; held money and advances never close by themselves.
    IF record.direction IN ('owe', 'owed') THEN
        IF left_over > 0 THEN
            PERFORM public.reopen_after_entry(found_item.id, record_entry.at);
        ELSIF found_item.state = 'open' AND EXISTS (
            SELECT FROM public.ledger_entry AS e
            WHERE e.user_id = found_item.user_id AND e.item_id = found_item.id AND e.entry_type = 'principal'
              AND NOT EXISTS (
                  SELECT FROM public.ledger_entry AS r
                  WHERE r.user_id = e.user_id AND r.reverses_entry_id = e.id
              )
        ) THEN
            PERFORM public.complete_item_unchecked(found_item.id, record_entry.completion_id,
                'ledger:' || record_entry.request_key, record_entry.occurred_on, record_entry.at, NULL);
        END IF;
    END IF;
    RETURN record_entry.entry_id;
END
$$;

CREATE FUNCTION reverse_entry(entry_id uuid, reversal_id uuid, request_key text, occurred_on date, at timestamptz)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    original public.ledger_entry;
    found_item public.item;
    record public.money;
    earlier public.ledger_entry;
    left_over numeric;
BEGIN
    PERFORM public.require_read_committed();
    -- An entry never changes, so it is read before the locks to learn its item.
    SELECT * INTO original FROM public.ledger_entry AS e WHERE e.id = reverse_entry.entry_id;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = original.item_id FOR UPDATE;
    SELECT * INTO record FROM public.money AS m
    WHERE m.user_id = original.user_id AND m.item_id = original.item_id FOR UPDATE;

    IF reverse_entry.reversal_id IS NULL OR reverse_entry.request_key IS NULL OR reverse_entry.occurred_on IS NULL
        OR reverse_entry.at IS NULL
    THEN
        RAISE null_value_not_allowed USING MESSAGE = 'a reversal needs every value';
    END IF;
    -- A value Python cannot read would break the history for good: entries are never changed.
    IF reverse_entry.at NOT BETWEEN TIMESTAMPTZ '0001-01-02 00:00Z' AND TIMESTAMPTZ '9999-12-30 00:00Z'
        -- A day ahead of UTC is today in zones east of it.
        OR reverse_entry.occurred_on NOT BETWEEN DATE '0001-01-01' AND (reverse_entry.at AT TIME ZONE 'UTC')::date + 1
    THEN
        RAISE invalid_parameter_value USING MESSAGE = 'not a valid day or instant';
    END IF;

    SELECT * INTO earlier FROM public.ledger_entry AS e WHERE e.request_key = reverse_entry.request_key;
    IF FOUND THEN
        IF earlier.reverses_entry_id = original.id THEN
            RETURN earlier.id;
        END IF;
        RAISE unique_violation USING MESSAGE = 'the request key was used for something else';
    END IF;

    IF found_item.state = 'dropped' THEN
        RAISE 'the item is dropped' USING ERRCODE = 'LG010';
    END IF;
    IF original.entry_type = 'reversal' OR EXISTS (
        SELECT FROM public.ledger_entry AS r
        WHERE r.user_id = original.user_id AND r.reverses_entry_id = original.id
    ) THEN
        RAISE 'the entry cannot be reversed' USING ERRCODE = 'LG006';
    END IF;

    SELECT b.outstanding - CASE
        WHEN original.entry_type IN ('principal', 'adjustment_up') THEN original.amount
        WHEN original.entry_type = 'occurrence_payment' THEN 0
        ELSE -original.amount
    END INTO left_over
    FROM public.item_balance AS b
    WHERE b.user_id = original.user_id AND b.item_id = original.item_id;
    IF left_over < 0 THEN
        RAISE 'the balance would go below zero' USING ERRCODE = 'LG001';
    END IF;

    INSERT INTO public.ledger_entry (id, user_id, item_id, entry_type, amount, currency, occurred_on, recorded_at,
        reverses_entry_id, request_key)
    VALUES (reverse_entry.reversal_id, original.user_id, original.item_id, 'reversal', original.amount,
        original.currency, reverse_entry.occurred_on, reverse_entry.at, original.id, reverse_entry.request_key);

    -- A reversal never closes: it cannot be reversed itself, so that close would have no undo.
    IF record.direction IN ('owe', 'owed') AND left_over > 0 THEN
        PERFORM public.reopen_after_entry(original.item_id, reverse_entry.at);
    END IF;
    RETURN reverse_entry.reversal_id;
END
$$;

-- Undoes the completion an entry caused, if the item is still closed by it. One closed by hand stays closed.
-- Only the two functions above, which hold the item's lock, call it.
CREATE FUNCTION reopen_after_entry(item_id uuid, at timestamptz) RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    PERFORM public.reopen_item(reopen_after_entry.item_id, c.id, reopen_after_entry.at)
    FROM public.completion AS c
    JOIN public.item AS i ON i.user_id = c.user_id AND i.id = c.item_id
    WHERE c.item_id = reopen_after_entry.item_id AND c.undone_at IS NULL AND i.state = 'done'
      AND starts_with(c.request_key, 'ledger:');
END
$$;

REVOKE EXECUTE ON FUNCTION
    record_entry(uuid, uuid, uuid, text, numeric, text, date, text, timestamptz),
    reverse_entry(uuid, uuid, text, date, timestamptz),
    reopen_after_entry(uuid, timestamptz)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    record_entry(uuid, uuid, uuid, text, numeric, text, date, text, timestamptz),
    reverse_entry(uuid, uuid, text, date, timestamptz)
    TO app;
