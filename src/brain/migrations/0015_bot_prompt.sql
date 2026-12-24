-- spec-telegram.md section 2: the questions the bot asked, and the swipe-replies it acted on. Ids only, never text.
-- Every key starts with user_id: key errors and foreign key checks bypass row security.

CREATE TABLE bot_prompt (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    provider_message_id text NOT NULL,  -- the question, or for `handled` the user's own reply
    kind text NOT NULL CHECK (kind IN (
        'title', 'snooze', 'reschedule', 'trip', 'pay_day', 'amount', 'handled'
    )),
    item_id uuid,
    part_id uuid,
    sent_message_id uuid,
    outbox_id uuid,
    seen integer,  -- what the button named: a revision, a count or a day
    created_at timestamptz NOT NULL,
    used_at timestamptz,  -- answered; for `handled`, the note undone
    answer_message_id text,
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, provider_message_id),
    FOREIGN KEY (user_id, item_id) REFERENCES item (user_id, id),
    FOREIGN KEY (user_id, part_id) REFERENCES capture_part (user_id, id),
    FOREIGN KEY (user_id, sent_message_id) REFERENCES sent_message (user_id, id),
    FOREIGN KEY (user_id, outbox_id) REFERENCES outbox (user_id, id)
);

ALTER TABLE bot_prompt ENABLE ROW LEVEL SECURITY;
ALTER TABLE bot_prompt FORCE ROW LEVEL SECURITY;

CREATE POLICY per_user ON bot_prompt
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

GRANT SELECT, INSERT ON bot_prompt TO app;
GRANT UPDATE (used_at, answer_message_id) ON bot_prompt TO app;
