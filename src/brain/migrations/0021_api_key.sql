-- spec-api.md section 2: the keys of the API. Only a key's SHA-256 is stored, and `owner` inserts it.

CREATE TABLE api_key (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    name text NOT NULL,
    key_hash bytea NOT NULL UNIQUE,
    can_see_private boolean NOT NULL,
    created_at timestamptz NOT NULL,
    last_used_at timestamptz,
    revoked_at timestamptz,
    PRIMARY KEY (user_id, id)
);

CREATE UNIQUE INDEX api_key_live_name ON api_key (user_id, name) WHERE revoked_at IS NULL;

ALTER TABLE api_key ENABLE ROW LEVEL SECURITY;
ALTER TABLE api_key FORCE ROW LEVEL SECURITY;

CREATE POLICY per_user ON api_key
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

GRANT SELECT (id, user_id, name, can_see_private, created_at, last_used_at, revoked_at) ON api_key TO app;
GRANT UPDATE (last_used_at, revoked_at) ON api_key TO app;

CREATE FUNCTION keep_api_key() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    IF NEW.can_see_private IS DISTINCT FROM OLD.can_see_private
        OR (OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at)
    THEN
        RAISE 'what a key sees and its revocation never change' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER keep_api_key BEFORE UPDATE ON api_key FOR EACH ROW EXECUTE FUNCTION keep_api_key();

-- Who a key belongs to, asked before any user is set. It belongs to `resolver`, which bypasses row security.
CREATE FUNCTION resolve_api_key(hash bytea)
RETURNS TABLE (user_id uuid, key_id uuid, can_see_private boolean)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT k.user_id, k.id, k.can_see_private
    FROM public.api_key AS k
    JOIN public.app_user AS u ON u.id = k.user_id
    WHERE k.key_hash = resolve_api_key.hash
      AND k.revoked_at IS NULL
      AND u.status = 'active'
$$;

REVOKE EXECUTE ON FUNCTION resolve_api_key(bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION resolve_api_key(bytea) TO app;
GRANT SELECT ON api_key TO resolver;

-- A new owner needs CREATE on the schema, only for the moment of the change.
GRANT CREATE ON SCHEMA public TO resolver;
ALTER FUNCTION resolve_api_key(bytea) OWNER TO resolver;
REVOKE CREATE ON SCHEMA public FROM resolver;
