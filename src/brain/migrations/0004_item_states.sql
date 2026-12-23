-- spec-items.md section 4. The only way `app` changes an item's state. All three belong to
-- `owner`, so forced row security still limits them to the current user's rows.

CREATE FUNCTION complete_item(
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
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = complete_item.item_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT * INTO earlier FROM public.completion AS c WHERE c.request_key = complete_item.request_key;
    IF FOUND THEN
        IF earlier.item_id <> complete_item.item_id THEN
            RAISE unique_violation USING MESSAGE = 'the request key belongs to another item';
        END IF;
        RETURN earlier.id;
    END IF;
    IF found_item.state <> 'open' THEN
        RETURN NULL;
    END IF;
    INSERT INTO public.completion (id, user_id, item_id, done_on, occurrence_on, request_key, recorded_at)
    VALUES (complete_item.completion_id, found_item.user_id, found_item.id, complete_item.done_on,
            complete_item.occurrence_on, complete_item.request_key, complete_item.at);
    UPDATE public.item AS i
    SET state = 'done', closed_at = complete_item.at, updated_at = complete_item.at
    WHERE i.id = found_item.id;
    RETURN complete_item.completion_id;
END
$$;

CREATE FUNCTION drop_item(item_id uuid, at timestamptz) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    -- The update locks the row and tests the state in one go.
    UPDATE public.item AS i
    SET state = 'dropped', closed_at = drop_item.at, updated_at = drop_item.at
    WHERE i.id = drop_item.item_id AND i.state = 'open';
    RETURN FOUND;
END
$$;

CREATE FUNCTION reopen_item(item_id uuid, completion_id uuid, at timestamptz) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    closed_as text := 'dropped';
BEGIN
    PERFORM FROM public.item AS i WHERE i.id = reopen_item.item_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    IF reopen_item.completion_id IS NOT NULL THEN
        UPDATE public.completion AS c
        SET undone_at = reopen_item.at
        WHERE c.id = reopen_item.completion_id AND c.item_id = reopen_item.item_id AND c.undone_at IS NULL;
        IF NOT FOUND THEN
            RETURN false;
        END IF;
        closed_as := 'done';
    END IF;
    UPDATE public.item AS i
    SET state = 'open', closed_at = NULL, updated_at = reopen_item.at
    WHERE i.id = reopen_item.item_id AND i.state = closed_as;
    -- An undone completion is a change even if the item was already open (a repeating one).
    RETURN FOUND OR reopen_item.completion_id IS NOT NULL;
END
$$;

REVOKE EXECUTE ON FUNCTION
    complete_item(uuid, uuid, text, date, timestamptz, date),
    drop_item(uuid, timestamptz),
    reopen_item(uuid, uuid, timestamptz)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    complete_item(uuid, uuid, text, date, timestamptz, date),
    drop_item(uuid, timestamptz),
    reopen_item(uuid, uuid, timestamptz)
    TO app;
