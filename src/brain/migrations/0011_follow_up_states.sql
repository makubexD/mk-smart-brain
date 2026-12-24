-- spec-follow-up.md section 6 and spec-ledger.md section 4: items that repeat.

-- A repeating item stays open when an occurrence is closed. Replacing keeps the signature and the grants.
CREATE OR REPLACE FUNCTION complete_item_unchecked(
    item_id uuid, completion_id uuid, request_key text, done_on date, at timestamptz, occurrence_on date
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    found_item public.item;
    earlier public.completion;
    repeating boolean;
    closed_on date := complete_item_unchecked.occurrence_on;
BEGIN
    -- The lock makes a second call wait, so it sees the first one's completion.
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = complete_item_unchecked.item_id FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT * INTO earlier FROM public.completion AS c
    WHERE c.request_key = complete_item_unchecked.request_key;
    IF FOUND THEN
        IF earlier.item_id <> complete_item_unchecked.item_id THEN
            RAISE unique_violation USING MESSAGE = 'the request key belongs to another item';
        END IF;
        RETURN earlier.id;
    END IF;
    IF found_item.state <> 'open' THEN
        RETURN NULL;
    END IF;
    -- Python reads it back, so it stays within what a date there can hold. A null passes.
    IF closed_on NOT BETWEEN DATE '0001-01-01' AND DATE '9999-12-31' THEN
        RAISE invalid_parameter_value USING MESSAGE = 'not a valid day';
    END IF;
    repeating := EXISTS (
        SELECT FROM public.follow_up AS f
        WHERE f.user_id = found_item.user_id AND f.item_id = found_item.id AND f.repeat_every IS NOT NULL
    );
    -- The occurrence closed is the date of the repeating role; a clock time counts on the user's day.
    IF repeating AND closed_on IS NULL THEN
        SELECT coalesce(d.first_day, (d.at AT TIME ZONE u.timezone)::date) INTO closed_on
        FROM public.item_date AS d
        JOIN public.app_user AS u ON u.id = d.user_id
        WHERE d.user_id = found_item.user_id AND d.item_id = found_item.id
        ORDER BY array_position(ARRAY['due', 'on', 'start'], d.role)
        LIMIT 1;
    END IF;
    INSERT INTO public.completion (id, user_id, item_id, done_on, occurrence_on, request_key, recorded_at)
    VALUES (complete_item_unchecked.completion_id, found_item.user_id, found_item.id,
            complete_item_unchecked.done_on, closed_on,
            complete_item_unchecked.request_key, complete_item_unchecked.at);
    UPDATE public.item AS i
    SET state = CASE WHEN repeating THEN i.state ELSE 'done' END,
        closed_at = CASE WHEN repeating THEN NULL ELSE complete_item_unchecked.at END,
        updated_at = complete_item_unchecked.at
    WHERE i.id = found_item.id;
    RETURN complete_item_unchecked.completion_id;
END
$$;

-- A new argument needs a new function, and new grants.
DROP FUNCTION record_entry(uuid, uuid, uuid, text, numeric, text, date, text, timestamptz);

CREATE FUNCTION record_entry(
    item_id uuid, entry_id uuid, completion_id uuid, entry_type text, amount numeric, currency text,
    occurred_on date, request_key text, at timestamptz,
    occurrence_on date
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
    repeating boolean;
BEGIN
    PERFORM public.require_read_committed();
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = record_entry.item_id FOR NO KEY UPDATE;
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
        -- A null passes.
        OR record_entry.occurrence_on NOT BETWEEN DATE '0001-01-01' AND DATE '9999-12-31'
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
    repeating := EXISTS (
        SELECT FROM public.follow_up AS f
        WHERE f.user_id = found_item.user_id AND f.item_id = found_item.id AND f.repeat_every IS NOT NULL
    );
    -- A repeating debt takes only occurrence payments, and only it takes them. A reversal is refused here too.
    IF record.id IS NULL OR NOT (CASE
        WHEN repeating THEN record_entry.entry_type = 'occurrence_payment' AND record.direction IN ('owe', 'owed')
        ELSE record_entry.entry_type IN ('principal', 'repayment')
            OR (record_entry.entry_type IN ('adjustment_up', 'adjustment_down', 'write_off')
                AND record.direction IN ('owe', 'owed'))
    END) THEN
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
        WHEN record_entry.entry_type = 'occurrence_payment' THEN 0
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
    -- A repeating item has no balance: each payment closes one occurrence.
    IF repeating THEN
        PERFORM public.complete_item_unchecked(found_item.id, record_entry.completion_id,
            'ledger:' || record_entry.request_key, record_entry.occurred_on, record_entry.at,
            record_entry.occurrence_on);
    ELSIF record.direction IN ('owe', 'owed') THEN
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

CREATE OR REPLACE FUNCTION reverse_entry(entry_id uuid, reversal_id uuid, request_key text, occurred_on date, at timestamptz)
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
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = original.item_id FOR NO KEY UPDATE;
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

    -- The item of a repeating bill stayed open, so its completion is undone here.
    IF original.entry_type = 'occurrence_payment' THEN
        PERFORM public.reopen_item(original.item_id, c.id, reverse_entry.at)
        FROM public.completion AS c
        WHERE c.user_id = original.user_id AND c.item_id = original.item_id AND c.undone_at IS NULL
          AND c.request_key = 'ledger:' || original.request_key;
    END IF;

    -- A reversal never closes: it cannot be reversed itself, so that close would have no undo.
    IF record.direction IN ('owe', 'owed') AND left_over > 0 THEN
        PERFORM public.reopen_after_entry(original.item_id, reverse_entry.at);
    END IF;
    RETURN reverse_entry.reversal_id;
END
$$;

CREATE OR REPLACE FUNCTION set_money(item_id uuid, money_id uuid, direction text, currency text, agreed_total numeric)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    found_item public.item;
    record public.money;
    people uuid[];
BEGIN
    PERFORM public.require_read_committed();
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = set_money.item_id FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    -- Checked here, not left to the table: its error would print the row.
    IF set_money.money_id IS NULL OR set_money.direction IS NULL OR set_money.currency IS NULL THEN
        RAISE null_value_not_allowed USING MESSAGE = 'a money record needs an id, a direction and a currency';
    END IF;
    IF set_money.direction NOT IN ('owe', 'owed', 'held', 'advance') OR set_money.currency !~ '^[A-Z]{3}$' THEN
        RAISE invalid_parameter_value USING MESSAGE = 'not a direction or not a currency';
    END IF;
    -- NaN is above every number, so the upper bound refuses it too.
    IF set_money.agreed_total IS NOT NULL AND (
        set_money.direction <> 'advance'
        OR set_money.agreed_total <= 0
        OR set_money.agreed_total >= 100000000000000
        OR set_money.agreed_total <> round(set_money.agreed_total, 2)
    ) THEN
        RAISE 'not a valid amount' USING ERRCODE = 'LG013';
    END IF;

    IF EXISTS (
        SELECT FROM public.follow_up AS f
        WHERE f.user_id = found_item.user_id AND f.item_id = found_item.id AND f.repeat_every IS NOT NULL
          AND (f.repeat_from = 'done' OR set_money.direction IN ('held', 'advance'))
    ) THEN
        RAISE 'a repeating item cannot take this money' USING ERRCODE = 'LG014';
    END IF;

    SELECT * INTO record FROM public.money AS m
    WHERE m.user_id = found_item.user_id AND m.item_id = found_item.id FOR UPDATE;
    IF FOUND AND (record.direction, record.currency) <> (set_money.direction, set_money.currency) AND EXISTS (
        SELECT FROM public.item_balance AS b
        WHERE b.user_id = found_item.user_id AND b.item_id = found_item.id AND NOT b.missing
    ) THEN
        RAISE 'the item has entries' USING ERRCODE = 'LG011';
    END IF;

    SELECT array_agg(DISTINCT p.person_id) INTO people FROM public.item_person AS p
    WHERE p.user_id = found_item.user_id AND p.item_id = found_item.id AND p.role = 'counterparty';
    IF cardinality(people) > 1 THEN
        RAISE 'a money item has one counterparty' USING ERRCODE = 'LG012';
    END IF;
    IF set_money.direction = 'held' AND found_item.state = 'open' AND people IS NOT NULL THEN
        PERFORM public.check_held_pair(found_item.user_id, found_item.id, people[1], set_money.currency);
    END IF;

    IF record.id IS NULL THEN
        INSERT INTO public.money (id, user_id, item_id, direction, currency, agreed_total)
        VALUES (set_money.money_id, found_item.user_id, found_item.id, set_money.direction, set_money.currency,
                set_money.agreed_total);
        RETURN set_money.money_id;
    END IF;
    UPDATE public.money AS m
    SET direction = set_money.direction, currency = set_money.currency, agreed_total = set_money.agreed_total
    WHERE m.user_id = record.user_id AND m.id = record.id;
    RETURN record.id;
END
$$;

REVOKE EXECUTE ON FUNCTION record_entry(uuid, uuid, uuid, text, numeric, text, date, text, timestamptz, date) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION record_entry(uuid, uuid, uuid, text, numeric, text, date, text, timestamptz, date) TO app;
