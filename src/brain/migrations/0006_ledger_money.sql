-- spec-ledger.md sections 3 and 4: the money record. No error carries an amount, which the server would log.
-- Every writer locks the item row first, then anything else.

-- One open `held` item per counterparty and currency. No single table holds that, so a lock on the pair does.
-- It runs as its caller; row security keeps it to the current user's rows.
CREATE FUNCTION check_held_pair(for_user uuid, for_item uuid, person uuid, held_in text) RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    other uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(for_user::text || person::text || held_in, 0));
    -- A new statement, so under read committed it sees what the previous holder of the lock committed.
    SELECT i.id INTO other
    FROM public.money AS m
    JOIN public.item AS i ON i.user_id = m.user_id AND i.id = m.item_id
    JOIN public.item_person AS p ON p.user_id = m.user_id AND p.item_id = m.item_id
    WHERE m.user_id = for_user AND m.item_id <> for_item AND m.direction = 'held' AND m.currency = held_in
      AND i.state = 'open' AND p.role = 'counterparty' AND p.person_id = person
    LIMIT 1;
    IF FOUND THEN
        RAISE 'another held item is open for this person and currency'
            USING ERRCODE = 'LG004', DETAIL = other::text;
    END IF;
END
$$;

CREATE FUNCTION require_read_committed() RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE 'money writes require read committed' USING ERRCODE = 'LG005';
    END IF;
END
$$;

CREATE FUNCTION set_money(item_id uuid, money_id uuid, direction text, currency text, agreed_total numeric)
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
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = set_money.item_id FOR UPDATE;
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

CREATE FUNCTION remove_money(item_id uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    PERFORM public.require_read_committed();
    PERFORM FROM public.item AS i WHERE i.id = remove_money.item_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF EXISTS (SELECT FROM public.ledger_entry AS e WHERE e.item_id = remove_money.item_id) THEN
        RAISE 'the item has entries' USING ERRCODE = 'LG011';
    END IF;
    DELETE FROM public.money AS m WHERE m.item_id = remove_money.item_id;
    RETURN FOUND;
END
$$;

-- The same two refusals when the counterparty comes after the money. It runs as whoever inserts, and filters by
-- the new row's user, since the superuser skips row security.
CREATE FUNCTION item_person_money_check() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    found_item public.item;
    record public.money;
BEGIN
    PERFORM public.require_read_committed();
    SELECT * INTO found_item FROM public.item AS i
    WHERE i.user_id = NEW.user_id AND i.id = NEW.item_id FOR UPDATE;
    SELECT * INTO record FROM public.money AS m WHERE m.user_id = NEW.user_id AND m.item_id = NEW.item_id;
    IF NOT FOUND THEN
        RETURN NEW;
    END IF;
    IF EXISTS (
        SELECT FROM public.item_person AS p
        WHERE p.user_id = NEW.user_id AND p.item_id = NEW.item_id AND p.role = 'counterparty'
          AND p.person_id <> NEW.person_id
    ) THEN
        RAISE 'a money item has one counterparty' USING ERRCODE = 'LG012';
    END IF;
    IF record.direction = 'held' AND found_item.state = 'open' THEN
        PERFORM public.check_held_pair(NEW.user_id, NEW.item_id, NEW.person_id, record.currency);
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER money_check BEFORE INSERT ON item_person
    FOR EACH ROW WHEN (NEW.role = 'counterparty') EXECUTE FUNCTION item_person_money_check();

REVOKE EXECUTE ON FUNCTION
    check_held_pair(uuid, uuid, uuid, text),
    require_read_committed(),
    set_money(uuid, uuid, text, text, numeric),
    remove_money(uuid)
    FROM PUBLIC;
-- The first two are for the trigger, which runs as `app`.
GRANT EXECUTE ON FUNCTION
    check_held_pair(uuid, uuid, uuid, text),
    require_read_committed(),
    set_money(uuid, uuid, text, text, numeric),
    remove_money(uuid)
    TO app;
