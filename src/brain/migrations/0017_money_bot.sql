-- spec-ledger.md sections 4 and 5, spec-telegram.md section 2: the usual amount of a bill, and the questions about
-- money. `set_money` leaves `usual_amount` alone.

-- NULL clears it, on any item with a record, so that a change of currency is never refused by it.
CREATE FUNCTION set_usual_amount(item_id uuid, amount numeric) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    found_item public.item;
    record public.money;
BEGIN
    PERFORM public.require_read_committed();
    SELECT * INTO found_item FROM public.item AS i WHERE i.id = set_usual_amount.item_id FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT * INTO record FROM public.money AS m
    WHERE m.user_id = found_item.user_id AND m.item_id = found_item.id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE 'the item has no money' USING ERRCODE = 'LG015';
    END IF;

    IF set_usual_amount.amount IS NOT NULL THEN
        -- NaN is above every number, so the upper bound refuses it too.
        IF set_usual_amount.amount <= 0 OR set_usual_amount.amount >= 100000000000000
            OR set_usual_amount.amount <> round(set_usual_amount.amount, 2)
        THEN
            RAISE 'not a valid amount' USING ERRCODE = 'LG013';
        END IF;
        IF NOT EXISTS (
            SELECT FROM public.follow_up AS f
            WHERE f.user_id = found_item.user_id AND f.item_id = found_item.id AND f.repeat_every IS NOT NULL
        ) THEN
            RAISE 'only a repeating item has a usual amount' USING ERRCODE = 'LG016';
        END IF;
    END IF;

    UPDATE public.money AS m SET usual_amount = set_usual_amount.amount
    WHERE m.user_id = record.user_id AND m.id = record.id;
    RETURN true;
END
$$;

REVOKE EXECUTE ON FUNCTION set_usual_amount(uuid, numeric) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION set_usual_amount(uuid, numeric) TO app;

ALTER TABLE bot_prompt DROP CONSTRAINT bot_prompt_kind_check;
ALTER TABLE bot_prompt ADD CONSTRAINT bot_prompt_kind_check CHECK (kind IN (
    'title', 'snooze', 'reschedule', 'trip', 'pay_day', 'amount', 'note', 'date', 'new_name', 'money', 'handled'
));
