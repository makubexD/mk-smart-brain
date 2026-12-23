CREATE TABLE follow_up_policy (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id          uuid NOT NULL,
    status           text NOT NULL DEFAULT 'active',
    next_fire_at     timestamptz NOT NULL,
    interval_seconds integer NOT NULL CHECK (interval_seconds > 0),
    attempt_count    integer NOT NULL DEFAULT 0,
    revision         integer NOT NULL DEFAULT 0
);
CREATE INDEX ON follow_up_policy (next_fire_at) WHERE status = 'active';

CREATE TABLE follow_up_attempt (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    policy_id     uuid NOT NULL REFERENCES follow_up_policy (id),
    scheduled_for timestamptz NOT NULL,
    fired_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (policy_id, scheduled_for)
);

CREATE TABLE notification (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    attempt_id uuid NOT NULL UNIQUE REFERENCES follow_up_attempt (id),
    status     text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent'))
);
