-- spec-ledger.md sections 4 and 6: closing and reopening an item that has money, direct calls included.

-- The body of `complete_item` in 0004, without the money checks: only for the functions that write entries.
CREATE FUNCTION complete_item_unchecked(
    item_id uuid, completion_id uuid, request_key text, done_on date, at timestamptz, occurrence_on date
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    found_item public.item;
    earlier public.completion;
BEGIN
    -- The lock makes a second call wait, so it sees the first one's completion.
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = complete_item_unchecked.item_id FOR UPDATE;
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
    INSERT INTO public.completion (id, user_id, item_id, done_on, occurrence_on, request_key, recorded_at)
    VALUES (complete_item_unchecked.completion_id, found_item.user_id, found_item.id,
            complete_item_unchecked.done_on, complete_item_unchecked.occurrence_on,
            complete_item_unchecked.request_key, complete_item_unchecked.at);
    UPDATE public.item AS i
    SET state = 'done', closed_at = complete_item_unchecked.at, updated_at = complete_item_unchecked.at
    WHERE i.id = found_item.id;
    RETURN complete_item_unchecked.completion_id;
END
$$;

REVOKE EXECUTE ON FUNCTION complete_item_unchecked(uuid, uuid, text, date, timestamptz, date) FROM PUBLIC;

-- Replacing keeps the signature and the grants.
CREATE OR REPLACE FUNCTION complete_item(
    item_id uuid, completion_id uuid, request_key text, done_on date, at timestamptz, occurrence_on date
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    found_item public.item;
BEGIN
    PERFORM public.require_read_committed();
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = complete_item.item_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    -- These keys tie a completion to the entry that caused it.
    IF starts_with(complete_item.request_key, 'ledger:') THEN
        RAISE insufficient_privilege USING MESSAGE = 'a ledger: request key is for the ledger';
    END IF;
    -- A retry returns its completion, whatever the balance is by now.
    IF found_item.state = 'open'
        AND NOT EXISTS (SELECT FROM public.completion AS c WHERE c.request_key = complete_item.request_key)
        AND EXISTS (
            SELECT FROM public.item_balance AS b
            WHERE b.user_id = found_item.user_id AND b.item_id = found_item.id
              AND b.direction IN ('owe', 'owed', 'held') AND b.outstanding > 0
        )
    THEN
        RAISE 'the item has a balance' USING ERRCODE = 'LG002';
    END IF;
    RETURN public.complete_item_unchecked(
        complete_item.item_id, complete_item.completion_id, complete_item.request_key,
        complete_item.done_on, complete_item.at, complete_item.occurrence_on
    );
END
$$;

CREATE OR REPLACE FUNCTION reopen_item(item_id uuid, completion_id uuid, at timestamptz) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    found_item public.item;
    target public.completion;
    held_in text;
    person uuid;
    closed_as text := 'dropped';
BEGIN
    PERFORM public.require_read_committed();
    IF reopen_item.at IS NULL THEN
        RAISE null_value_not_allowed USING MESSAGE = 'reopening needs an instant';
    END IF;
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = reopen_item.item_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    IF reopen_item.completion_id IS NOT NULL THEN
        SELECT * INTO target FROM public.completion AS c
        WHERE c.id = reopen_item.completion_id AND c.item_id = reopen_item.item_id AND c.undone_at IS NULL;
        IF NOT FOUND THEN
            RETURN false;
        END IF;
        closed_as := 'done';
        -- Such a completion is undone only by reversing its entry, which leaves a balance.
        IF EXISTS (
            SELECT FROM public.ledger_entry AS e
            JOIN public.item_balance AS b ON b.user_id = e.user_id AND b.item_id = e.item_id
            WHERE e.user_id = found_item.user_id AND e.item_id = found_item.id
              AND target.request_key = 'ledger:' || e.request_key AND b.outstanding <= 0
              AND NOT EXISTS (
                  SELECT FROM public.ledger_entry AS r
                  WHERE r.user_id = e.user_id AND r.reverses_entry_id = e.id
              )
        ) THEN
            RAISE 'the entry that closed the item is live' USING ERRCODE = 'LG003';
        END IF;
    END IF;
    IF found_item.state = closed_as THEN
        SELECT m.currency, p.person_id INTO held_in, person
        FROM public.money AS m
        JOIN public.item_person AS p ON p.user_id = m.user_id AND p.item_id = m.item_id
        WHERE m.user_id = found_item.user_id AND m.item_id = found_item.id AND m.direction = 'held'
          AND p.role = 'counterparty';
        IF FOUND THEN
            PERFORM public.check_held_pair(found_item.user_id, found_item.id, person, held_in);
        END IF;
    END IF;
    IF reopen_item.completion_id IS NOT NULL THEN
        UPDATE public.completion AS c SET undone_at = reopen_item.at WHERE c.id = target.id;
    END IF;
    UPDATE public.item AS i
    SET state = 'open', closed_at = NULL, updated_at = reopen_item.at
    WHERE i.id = reopen_item.item_id AND i.state = closed_as;
    -- An undone completion is a change even if the item was already open (a repeating one).
    RETURN FOUND OR reopen_item.completion_id IS NOT NULL;
END
$$;
