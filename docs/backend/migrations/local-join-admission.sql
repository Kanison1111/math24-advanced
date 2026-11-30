-- Review on the dedicated Local Supabase before any rollout.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM math24_security_harness.baseline WHERE verified)
     OR pg_catalog.to_regclass('math24_private.create_limits') IS NULL THEN
    RAISE EXCEPTION 'A verified and upgraded Local Supabase restore is required';
  END IF;
END
$$;

CREATE TABLE math24_private.admission_budget (
  room_id uuid PRIMARY KEY REFERENCES public.math24_rooms(id) ON DELETE CASCADE,
  used integer NOT NULL CHECK (used BETWEEN 0 AND 3)
);

-- Preserve the limit for lobbies that already have members.
INSERT INTO math24_private.admission_budget
SELECT r.id, LEAST(3, pg_catalog.count(m.user_id))::integer
FROM public.math24_rooms r
LEFT JOIN public.math24_room_members m ON m.room_id = r.id AND m.user_id <> r.owner_id
WHERE r.status = 'waiting'
GROUP BY r.id;

CREATE TABLE math24_private.join_invites (
  room_id uuid NOT NULL REFERENCES public.math24_rooms(id) ON DELETE CASCADE,
  digest bytea NOT NULL,
  expires_at timestamptz NOT NULL,
  PRIMARY KEY (room_id, digest)
);
REVOKE ALL ON math24_private.admission_budget, math24_private.join_invites
  FROM PUBLIC, anon, authenticated, service_role;

CREATE FUNCTION public.math24_issue_invite(p_room_id uuid)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  code text;
  checked_at timestamptz := pg_catalog.clock_timestamp();
BEGIN
  PERFORM 1 FROM public.math24_rooms
    WHERE id = p_room_id AND owner_id = auth.uid() AND status = 'waiting'
      AND expires_at > checked_at FOR UPDATE;
  IF NOT FOUND THEN RETURN null; END IF;
  DELETE FROM math24_private.join_invites WHERE room_id = p_room_id AND expires_at <= checked_at;
  IF (SELECT pg_catalog.count(*) FROM math24_private.join_invites WHERE room_id = p_room_id) >= 50 THEN
    RETURN null;
  END IF;
  code := pg_catalog.encode(extensions.gen_random_bytes(16), 'hex');
  INSERT INTO math24_private.join_invites VALUES (
    p_room_id, extensions.digest(code, 'sha256'), checked_at + interval '15 minutes'
  );
  RETURN code;
END
$$;

CREATE FUNCTION public.math24_join_room(p_code text, p_nickname text, p_invite text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  actor uuid := auth.uid();
  checked_at timestamptz := pg_catalog.clock_timestamp();
  attempt integer;
  room public.math24_rooms%ROWTYPE;
  unavailable jsonb := pg_catalog.jsonb_build_object('ok', false, 'error', 'room_unavailable');
BEGIN
  IF actor IS NULL THEN
    RETURN pg_catalog.jsonb_build_object('ok', false, 'error', 'auth_required');
  END IF;
  IF p_code IS NULL OR p_code !~ '^[0-9]{6}$'
     OR p_nickname IS NULL OR pg_catalog.char_length(pg_catalog.btrim(p_nickname)) NOT BETWEEN 1 AND 24
     OR (p_invite IS NOT NULL AND p_invite !~ '^[0-9a-f]{32}$') THEN
    RETURN pg_catalog.jsonb_build_object('ok', false, 'error', 'invalid_input');
  END IF;
  INSERT INTO public.math24_join_limits AS budget (user_id, window_started, attempts)
    VALUES (actor, checked_at, 1)
  ON CONFLICT (user_id) DO UPDATE SET
    attempts = CASE WHEN budget.window_started <= checked_at - interval '10 minutes'
                    THEN 1 ELSE LEAST(budget.attempts, 5) + 1 END,
    window_started = CASE WHEN budget.window_started <= checked_at - interval '10 minutes'
                          THEN checked_at ELSE budget.window_started END
  RETURNING attempts INTO attempt;
  IF attempt > 5 THEN
    RETURN pg_catalog.jsonb_build_object('ok', false, 'error', 'rate_limited');
  END IF;

  SELECT r.* INTO room FROM public.math24_rooms r
    WHERE r.code = p_code AND r.status = 'waiting' FOR UPDATE;
  IF NOT FOUND OR room.expires_at <= pg_catalog.clock_timestamp() THEN RETURN unavailable; END IF;
  IF EXISTS (SELECT 1 FROM public.math24_room_members WHERE room_id = room.id AND user_id = actor) THEN
    RETURN pg_catalog.jsonb_build_object('ok', true, 'room_id', room.id);
  END IF;
  IF (SELECT pg_catalog.count(*) FROM public.math24_room_members WHERE room_id = room.id) >= 50 THEN
    RETURN unavailable;
  END IF;

  IF p_invite IS NULL THEN
    INSERT INTO math24_private.admission_budget AS budget VALUES (room.id, 1)
      ON CONFLICT (room_id) DO UPDATE SET used = budget.used + 1 WHERE budget.used < 3;
  ELSE
    DELETE FROM math24_private.join_invites
      WHERE room_id = room.id AND digest = extensions.digest(p_invite, 'sha256')
        AND expires_at > pg_catalog.clock_timestamp();
  END IF;
  IF NOT FOUND THEN RETURN unavailable; END IF;
  INSERT INTO public.math24_room_members (room_id, user_id, nickname, role)
    VALUES (room.id, actor, pg_catalog.btrim(p_nickname), 'player');
  RETURN pg_catalog.jsonb_build_object('ok', true, 'room_id', room.id);
END
$$;

CREATE OR REPLACE FUNCTION public.math24_join_room(p_code text, p_nickname text)
RETURNS jsonb LANGUAGE sql SECURITY INVOKER SET search_path = '' AS $$
  SELECT public.math24_join_room($1, $2, NULL)
$$;
REVOKE ALL ON FUNCTION public.math24_issue_invite(uuid), public.math24_join_room(text,text,text)
  FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.math24_issue_invite(uuid), public.math24_join_room(text,text,text)
  TO authenticated;
NOTIFY pgrst, 'reload schema';
