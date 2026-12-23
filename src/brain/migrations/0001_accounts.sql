-- spec-accounts.md sections 2 and 3.

CREATE TABLE app_user (
    id uuid PRIMARY KEY,
    display_name text NOT NULL,
    timezone text NOT NULL DEFAULT 'America/Lima',
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    is_owner boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL
);

CREATE UNIQUE INDEX app_user_one_owner ON app_user (is_owner) WHERE is_owner;

CREATE TABLE user_identity (
    user_id uuid NOT NULL REFERENCES app_user (id),
    channel text NOT NULL CHECK (channel IN ('telegram', 'whatsapp')),
    external_id text NOT NULL,
    linked_at timestamptz NOT NULL,
    blocked_at timestamptz,
    PRIMARY KEY (user_id, channel),
    UNIQUE (channel, external_id)
);

CREATE TABLE user_setting (
    user_id uuid NOT NULL REFERENCES app_user (id),
    key text NOT NULL,
    value jsonb NOT NULL,
    PRIMARY KEY (user_id, key)
);

ALTER TABLE app_user ENABLE ROW LEVEL SECURITY;
ALTER TABLE app_user FORCE ROW LEVEL SECURITY;
ALTER TABLE user_identity ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_identity FORCE ROW LEVEL SECURITY;
ALTER TABLE user_setting ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_setting FORCE ROW LEVEL SECURITY;

CREATE POLICY per_user ON app_user
    USING (id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON user_identity
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON user_setting
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

GRANT SELECT ON app_user, user_identity, user_setting TO app;
GRANT UPDATE (display_name, timezone) ON app_user TO app;
GRANT UPDATE (blocked_at) ON user_identity TO app;
GRANT INSERT, UPDATE, DELETE ON user_setting TO app;

GRANT SELECT (id, timezone, status) ON app_user TO ticker;
GRANT SELECT ON user_identity, user_setting TO ticker;
