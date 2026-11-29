-- Review on the dedicated Local Supabase before any rollout.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM math24_security_harness.baseline WHERE verified)
     OR pg_catalog.to_regprocedure('public.math24_match_state(uuid,uuid)') IS NULL
     OR pg_catalog.to_regclass('math24_private.join_invites') IS NULL THEN
    RAISE EXCEPTION 'Restore and apply the previous reviewed Local migrations first';
  END IF;
END
$$;

CREATE FUNCTION public.math24_issue_invites(p_room_id uuid, p_count integer)
RETURNS text[] LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  checked_at timestamptz;
  code text;
  codes text[] := '{}';
BEGIN
  IF p_count IS NULL OR p_count NOT BETWEEN 1 AND 49 THEN RETURN null; END IF;
  PERFORM 1 FROM public.math24_rooms
    WHERE id = p_room_id AND owner_id = auth.uid() AND status = 'waiting' FOR UPDATE;
  IF NOT FOUND THEN RETURN null; END IF;
  checked_at := pg_catalog.clock_timestamp();
  IF NOT EXISTS (SELECT 1 FROM public.math24_rooms WHERE id = p_room_id AND expires_at > checked_at) THEN
    RETURN null;
  END IF;

  DELETE FROM math24_private.join_invites WHERE room_id = p_room_id AND expires_at <= checked_at;
  IF (SELECT pg_catalog.count(*) FROM math24_private.join_invites WHERE room_id = p_room_id) + p_count > 49 THEN
    RETURN null;
  END IF;
  FOR i IN 1..p_count LOOP
    code := pg_catalog.encode(extensions.gen_random_bytes(16), 'hex');
    INSERT INTO math24_private.join_invites VALUES (
      p_room_id, extensions.digest(code, 'sha256'), checked_at + interval '15 minutes'
    );
    codes := pg_catalog.array_append(codes, code);
  END LOOP;
  RETURN codes;
END
$$;

-- Both invitation entry points now share the same room lock and issuance budget.
CREATE OR REPLACE FUNCTION public.math24_issue_invite(p_room_id uuid)
RETURNS text LANGUAGE sql SECURITY INVOKER SET search_path = '' AS $$
  SELECT (public.math24_issue_invites($1, 1))[1]
$$;

-- Polling needs only the caller's own state and the previously protected ranking.
-- The authenticated actor comes from JWT claims. The privileged mutation RPCs
-- retain their existing service-role-only grants.
CREATE FUNCTION public.math24_match_snapshot(p_room_id uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  actor uuid := auth.uid();
  state jsonb;
BEGIN
  IF actor IS NULL THEN RETURN null; END IF;
  state := public.math24_match_state(p_room_id, actor);
  IF state IS NULL THEN RETURN null; END IF;
  RETURN pg_catalog.jsonb_build_object(
    'state', state, 'ranking', public.math24_read_ranking(p_room_id)
  );
END
$$;

REVOKE ALL ON FUNCTION public.math24_issue_invites(uuid, integer), public.math24_match_snapshot(uuid)
  FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.math24_issue_invites(uuid, integer), public.math24_match_snapshot(uuid)
  TO authenticated;
NOTIFY pgrst, 'reload schema';
