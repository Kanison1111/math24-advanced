-- Read-only schema preflight. Confirm the target project in the Dashboard first.
DO $$
DECLARE
  api_role text;
BEGIN
  IF current_user <> 'postgres' THEN
    RAISE EXCEPTION 'Run as the Supabase SQL Editor postgres role';
  END IF;
  IF pg_catalog.current_setting('server_version_num')::integer / 10000 <> 17 THEN
    RAISE EXCEPTION 'Math 24 staging was reviewed for PostgreSQL 17';
  END IF;
  IF pg_catalog.to_regnamespace('public') IS NULL
     OR pg_catalog.to_regclass('auth.users') IS NULL
     OR pg_catalog.to_regprocedure('auth.uid()') IS NULL THEN
    RAISE EXCEPTION 'The existing Supabase public schema and Auth objects are required';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_catalog.pg_event_trigger e
    WHERE e.evtname = 'ensure_rls' AND e.evtevent = 'ddl_command_end'
      AND e.evtenabled IN ('O', 'A')
      AND e.evtfoid = pg_catalog.to_regprocedure('public.rls_auto_enable()')
      AND (e.evttags IS NULL OR 'CREATE TABLE' = ANY(e.evttags))
  ) THEN
    RAISE EXCEPTION 'The existing Supabase ensure_rls trigger must reference public.rls_auto_enable() and cover CREATE TABLE';
  END IF;
  IF pg_catalog.to_regprocedure('extensions.gen_random_bytes(integer)') IS NULL
     OR pg_catalog.to_regprocedure('extensions.digest(text,text)') IS NULL THEN
    RAISE EXCEPTION 'Enable Supabase pgcrypto in the extensions schema before installing Math 24';
  END IF;
  FOREACH api_role IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
    IF NOT EXISTS (
      SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = api_role AND NOT rolsuper
    ) THEN
      RAISE EXCEPTION 'Expected Supabase API role % is missing or unsafe', api_role;
    END IF;
  END LOOP;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname IN ('anon', 'authenticated') AND rolbypassrls) THEN
    RAISE EXCEPTION 'Player roles must be subject to RLS';
  END IF;
  IF NOT pg_catalog.has_schema_privilege('authenticated', 'public', 'USAGE')
     OR NOT pg_catalog.has_schema_privilege('service_role', 'public', 'USAGE') THEN
    RAISE EXCEPTION 'Supabase authenticated and service roles must have USAGE on the public schema';
  END IF;
  IF pg_catalog.to_regnamespace('math24_private') IS NOT NULL
     OR EXISTS (
       SELECT 1 FROM pg_catalog.pg_class
       WHERE relnamespace = 'public'::regnamespace AND pg_catalog.left(relname, 7) = 'math24_'
     )
     OR EXISTS (
       SELECT 1 FROM pg_catalog.pg_proc
       WHERE pronamespace = 'public'::regnamespace AND pg_catalog.left(proname, 7) = 'math24_'
     ) THEN
    RAISE EXCEPTION 'Expected a fresh staging database without Math 24 objects';
  END IF;
END
$$;
