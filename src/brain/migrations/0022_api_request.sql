-- spec-api.md sections 2 and 4: what a write of the API leaves behind, so that a repeat changes nothing.

CREATE TABLE api_request (
    user_id uuid NOT NULL,
    key_id uuid NOT NULL,
    idempotency_key text NOT NULL CHECK (char_length(idempotency_key) <= 144),
    request_hash bytea NOT NULL,
    status smallint NOT NULL,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (user_id, key_id, idempotency_key),
    FOREIGN KEY (user_id, key_id) REFERENCES api_key (user_id, id)
);

CREATE INDEX api_request_age ON api_request (user_id, created_at);

ALTER TABLE api_request ENABLE ROW LEVEL SECURITY;
ALTER TABLE api_request FORCE ROW LEVEL SECURITY;

CREATE POLICY per_user ON api_request
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

GRANT SELECT, INSERT, DELETE ON api_request TO app;
