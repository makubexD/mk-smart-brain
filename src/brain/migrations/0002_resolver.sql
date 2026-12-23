-- spec-accounts.md section 3 point 5. Both belong to `resolver`, which bypasses row security,
-- so each one says whose rows it touches.

CREATE FUNCTION resolve_identity(channel text, external_id text) RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT i.user_id
    FROM public.user_identity AS i
    JOIN public.app_user AS u ON u.id = i.user_id
    WHERE i.channel = resolve_identity.channel
      AND i.external_id = resolve_identity.external_id
      AND u.status = 'active'
$$;

CREATE FUNCTION unlink_identity(channel text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    current_id uuid := NULLIF(current_setting('app.user_id', true), '')::uuid;
BEGIN
    IF current_id IS NULL THEN
        RETURN false;
    END IF;
    -- One unlink per user at a time, so two cannot remove the last two channels.
    PERFORM pg_advisory_xact_lock(hashtextextended(current_id::text, 0));
    DELETE FROM public.user_identity AS i
    WHERE i.user_id = current_id
      AND i.channel = unlink_identity.channel
      AND EXISTS (
          SELECT FROM public.user_identity AS other
          WHERE other.user_id = current_id AND other.channel <> i.channel
      );
    RETURN FOUND;
END
$$;

REVOKE EXECUTE ON FUNCTION resolve_identity(text, text), unlink_identity(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION resolve_identity(text, text), unlink_identity(text) TO app;

GRANT SELECT ON app_user, user_identity TO resolver;
GRANT DELETE ON user_identity TO resolver;

-- A new owner needs CREATE on the schema, only for the moment of the change.
GRANT CREATE ON SCHEMA public TO resolver;
ALTER FUNCTION resolve_identity(text, text) OWNER TO resolver;
ALTER FUNCTION unlink_identity(text) OWNER TO resolver;
REVOKE CREATE ON SCHEMA public FROM resolver;
