-- spec-operations.md section 5: `bot` writes to the owner before any update says who they are.
-- It belongs to `resolver`, which bypasses row security, and gives out one id only.

CREATE FUNCTION owner_id() RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT u.id FROM public.app_user AS u WHERE u.is_owner AND u.status = 'active'
$$;

REVOKE EXECUTE ON FUNCTION owner_id() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION owner_id() TO app;

-- A new owner needs CREATE on the schema, only for the moment of the change.
GRANT CREATE ON SCHEMA public TO resolver;
ALTER FUNCTION owner_id() OWNER TO resolver;
REVOKE CREATE ON SCHEMA public FROM resolver;
