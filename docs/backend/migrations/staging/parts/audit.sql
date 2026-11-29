-- Fail if effective application access differs from the staging contract.
DO $$
DECLARE
  proc record;
  proc_oid oid;
  table_name text;
  table_oid oid;
  api_role text;
  allowed boolean;
  privilege text;
BEGIN
  FOR proc IN SELECT * FROM (VALUES
    -- PUBLIC RPC MANIFEST
  ) AS expected(signature, role_name) LOOP
    proc_oid := pg_catalog.to_regprocedure(proc.signature);
    IF proc_oid IS NULL THEN RAISE EXCEPTION 'Missing RPC: %', proc.signature; END IF;
    IF EXISTS (
      SELECT 1 FROM pg_catalog.pg_proc p
      CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))) a
      WHERE p.oid = proc_oid AND a.grantee <> p.proowner
        AND (a.grantee <> (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = proc.role_name)
             OR a.is_grantable)
    ) THEN
      RAISE EXCEPTION 'Unexpected explicit RPC grant: %', proc.signature;
    END IF;
    FOREACH api_role IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
      IF pg_catalog.has_function_privilege(api_role, proc_oid, 'EXECUTE') <> (api_role = proc.role_name) THEN
        RAISE EXCEPTION 'Unexpected effective EXECUTE on % for %', proc.signature, api_role;
      END IF;
    END LOOP;
  END LOOP;
  IF (SELECT count(*) FROM pg_catalog.pg_proc
      WHERE pronamespace = 'public'::regnamespace AND pg_catalog.left(proname, 7) = 'math24_') <> $RPC_COUNT THEN
    RAISE EXCEPTION 'Unexpected Math 24 RPC overload';
  END IF;

  FOREACH table_name IN ARRAY ARRAY[
    'public.math24_rooms', 'public.math24_room_members', 'public.math24_join_limits',
    'math24_private.create_limits', 'math24_private.results', 'math24_private.admission_budget',
    'math24_private.join_invites', 'math24_private.puzzle_bank', 'math24_private.room_puzzles'
  ] LOOP
    table_oid := pg_catalog.to_regclass(table_name);
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class WHERE oid = table_oid AND relrowsecurity) THEN
      RAISE EXCEPTION 'Missing table or RLS: %', table_name;
    END IF;
    FOREACH api_role IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
      allowed := api_role = 'authenticated'
        AND table_name IN ('public.math24_rooms', 'public.math24_room_members');
      IF pg_catalog.has_table_privilege(api_role, table_oid, 'SELECT') <> allowed
         OR pg_catalog.has_any_column_privilege(api_role, table_oid, 'SELECT') <> allowed THEN
        RAISE EXCEPTION 'Unexpected SELECT on % for %', table_name, api_role;
      END IF;
      FOREACH privilege IN ARRAY ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER', 'MAINTAIN'] LOOP
        IF pg_catalog.has_table_privilege(api_role, table_oid, privilege) THEN
          RAISE EXCEPTION 'Unexpected % on % for %', privilege, table_name, api_role;
        END IF;
      END LOOP;
      IF pg_catalog.has_any_column_privilege(api_role, table_oid, 'INSERT,UPDATE,REFERENCES') THEN
        RAISE EXCEPTION 'Unexpected column write/reference on % for %', table_name, api_role;
      END IF;
    END LOOP;
  END LOOP;
  FOREACH api_role IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
    IF pg_catalog.has_schema_privilege(api_role, 'math24_private', 'USAGE,CREATE') THEN
      RAISE EXCEPTION 'Private schema access for %', api_role;
    END IF;
  END LOOP;
END
$$;
