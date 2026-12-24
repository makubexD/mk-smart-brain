-- spec-capture.md section 2: what was read from a message, so a tap carries one id and works after a restart.
-- Every key starts with user_id: key errors and foreign key checks bypass row security.

CREATE TABLE capture_part (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    source_key text NOT NULL,
    item_id uuid,  -- empty when the message made no item
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    kind text NOT NULL,
    value jsonb NOT NULL,  -- amounts as text, days and instants as ISO text
    spans jsonb NOT NULL,  -- the words of source_text the part took out of the title
    status text NOT NULL CHECK (status IN ('applied', 'offered', 'removed', 'confirmed')),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, source_key, ordinal),
    FOREIGN KEY (user_id, item_id) REFERENCES item (user_id, id)
);

ALTER TABLE capture_part ENABLE ROW LEVEL SECURITY;
ALTER TABLE capture_part FORCE ROW LEVEL SECURITY;

CREATE POLICY per_user ON capture_part
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

GRANT SELECT, INSERT ON capture_part TO app;
GRANT UPDATE (status, item_id) ON capture_part TO app;
