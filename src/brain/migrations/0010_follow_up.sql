-- spec-follow-up.md section 2 and spec-delivery.md section 2. Every key starts with user_id: key errors and foreign
-- key checks bypass row security.

CREATE TABLE follow_up (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    item_id uuid NOT NULL,
    next_fire_at timestamptz,
    pace_every integer CHECK (pace_every > 0),
    pace_unit text CHECK (pace_unit IN ('hour', 'day')),
    on_ignore text NOT NULL DEFAULT 'ask' CHECK (on_ignore IN ('ask', 'never', 'escalate')),
    paused_until timestamptz,
    snooze_count integer NOT NULL DEFAULT 0,
    snooze_revision integer NOT NULL DEFAULT 0,
    skipped_at timestamptz,  -- «Saltar esta vez», the latest one
    last_response_at timestamptz,
    repeat_every integer CHECK (repeat_every > 0),
    repeat_unit text CHECK (repeat_unit IN ('day', 'week', 'month', 'year')),
    repeat_up_to integer,
    repeat_from text CHECK (repeat_from IN ('date', 'done')),
    repeat_anchor date,
    turn_days integer CHECK (turn_days > 0),
    turn_anchor date,
    waits_for_item_id uuid,
    waits_since timestamptz,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, item_id),
    FOREIGN KEY (user_id, item_id) REFERENCES item (user_id, id),
    FOREIGN KEY (user_id, waits_for_item_id) REFERENCES item (user_id, id),
    CHECK ((pace_every IS NULL) = (pace_unit IS NULL)),
    CHECK (num_nonnulls(repeat_every, repeat_unit, repeat_from, repeat_anchor) IN (0, 4)),
    -- A CHECK passes on null, so a missing repeat_from is compared as a value.
    CHECK (repeat_up_to IS NULL OR (repeat_from IS NOT DISTINCT FROM 'done' AND repeat_up_to > repeat_every)),
    CHECK ((turn_days IS NULL) = (turn_anchor IS NULL)),
    CHECK (waits_for_item_id <> item_id)
);

CREATE TABLE follow_up_attempt (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    follow_up_id uuid NOT NULL,
    scheduled_for timestamptz NOT NULL,
    kind text NOT NULL CHECK (kind IN ('reminder', 'ask', 'turn')),
    fired_at timestamptz NOT NULL,
    skipped integer NOT NULL DEFAULT 0 CHECK (skipped >= 0),
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, follow_up_id, scheduled_for),
    FOREIGN KEY (user_id, follow_up_id) REFERENCES follow_up (user_id, id)
);

CREATE TABLE daily_check (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    day date NOT NULL,
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, day)
);

CREATE TABLE sent_message (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    channel text NOT NULL CHECK (channel IN ('telegram', 'whatsapp')),
    provider_message_id text NOT NULL,
    sent_at timestamptz NOT NULL,
    PRIMARY KEY (user_id, id)
);

CREATE TABLE outbox (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    attempt_id uuid,
    daily_check_id uuid,
    -- No foreign key: empty for the morning check.
    item_id uuid,
    kind text NOT NULL CHECK (kind IN ('reminder', 'ask', 'turn', 'check')),
    scheduled_for timestamptz NOT NULL,
    skipped integer NOT NULL DEFAULT 0 CHECK (skipped >= 0),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'merged', 'void', 'failed')),
    tries integer NOT NULL DEFAULT 0 CHECK (tries >= 0),
    next_try_at timestamptz,
    error_code text,
    delivered_at timestamptz,
    message_id uuid,
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, attempt_id),
    UNIQUE (user_id, daily_check_id),
    FOREIGN KEY (user_id, attempt_id) REFERENCES follow_up_attempt (user_id, id),
    FOREIGN KEY (user_id, daily_check_id) REFERENCES daily_check (user_id, id),
    FOREIGN KEY (user_id, message_id) REFERENCES sent_message (user_id, id),
    CHECK (num_nonnulls(attempt_id, daily_check_id) = 1)
);

ALTER TABLE follow_up ENABLE ROW LEVEL SECURITY;
ALTER TABLE follow_up FORCE ROW LEVEL SECURITY;
ALTER TABLE follow_up_attempt ENABLE ROW LEVEL SECURITY;
ALTER TABLE follow_up_attempt FORCE ROW LEVEL SECURITY;
ALTER TABLE daily_check ENABLE ROW LEVEL SECURITY;
ALTER TABLE daily_check FORCE ROW LEVEL SECURITY;
ALTER TABLE sent_message ENABLE ROW LEVEL SECURITY;
ALTER TABLE sent_message FORCE ROW LEVEL SECURITY;
ALTER TABLE outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE outbox FORCE ROW LEVEL SECURITY;

CREATE POLICY per_user ON follow_up
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON follow_up_attempt
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON daily_check
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON sent_message
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON outbox
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE ON follow_up, follow_up_attempt, daily_check, sent_message TO app;
GRANT SELECT, UPDATE ON outbox TO app;

-- What `ticker` asks on every pass.
CREATE INDEX follow_up_due ON follow_up (next_fire_at);
CREATE INDEX outbox_delivered ON outbox (user_id, delivered_at);

-- spec-follow-up.md section 7. These grants give `ticker` no title, note, name or amount. The update of one column is also what
-- lets it lock a `follow_up` row.
GRANT SELECT ON follow_up TO ticker;
GRANT UPDATE (next_fire_at) ON follow_up TO ticker;
GRANT SELECT, INSERT ON follow_up_attempt, daily_check, outbox TO ticker;
GRANT SELECT (id, user_id, state, urgent) ON item TO ticker;
GRANT SELECT ON item_date TO ticker;
GRANT SELECT (id, user_id, item_id, done_on, occurrence_on, recorded_at, undone_at) ON completion TO ticker;
GRANT SELECT (id, user_id, item_id, direction) ON money TO ticker;
