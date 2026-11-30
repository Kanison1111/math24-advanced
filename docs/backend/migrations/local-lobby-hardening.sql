-- Candidate for review. Apply only to the dedicated Local Supabase.
-- Run inside one transaction on the verified, restored schema.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM math24_security_harness.baseline WHERE verified)
     OR pg_catalog.to_regprocedure('public.math24_create_room(text,integer,integer,text,text,text,integer,integer,integer)') IS NULL
     OR pg_catalog.to_regprocedure('extensions.gen_random_bytes(integer)') IS NULL THEN
    RAISE EXCEPTION 'A verified Local Supabase restore is required';
  END IF;
END;
$$;

ALTER TABLE public.math24_rooms
  ADD COLUMN host_role text NOT NULL DEFAULT 'player'
  CHECK (host_role IN ('player', 'observer'));

CREATE SCHEMA math24_private;
REVOKE ALL ON SCHEMA math24_private FROM PUBLIC, anon, authenticated;
CREATE TABLE math24_private.create_limits (
  user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  window_started timestamptz NOT NULL,
  attempts integer NOT NULL CHECK (attempts BETWEEN 1 AND 4)
);
REVOKE ALL ON TABLE math24_private.create_limits FROM PUBLIC, anon, authenticated;

CREATE FUNCTION public.math24_create_room(
  p_name text, p_question_count integer, p_duration_minutes integer,
  p_mode text, p_difficulty text, p_ranking_mode text,
  p_mix_easy integer, p_mix_medium integer, p_mix_hard integer, p_host_role text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  actor uuid := auth.uid();
  attempt integer;
  room_id uuid;
  code text;
  sample bytea;
  draw integer;
BEGIN
  IF actor IS NULL THEN
    RETURN pg_catalog.jsonb_build_object('ok', false, 'error', 'auth_required');
  END IF;
  IF NOT COALESCE(
    pg_catalog.char_length(pg_catalog.btrim(p_name)) BETWEEN 1 AND 60
    AND p_question_count IN (5,10,15,20)
    AND p_duration_minutes BETWEEN 1 AND 120
    AND p_mode IN ('basic','advanced')
    AND p_difficulty IN ('easy','medium','hard','mixed')
    AND p_ranking_mode IN ('live','final')
    AND p_host_role IN ('player','observer')
    AND p_mix_easy BETWEEN 0 AND 20 AND p_mix_medium BETWEEN 0 AND 20 AND p_mix_hard BETWEEN 0 AND 20
    AND CASE WHEN p_difficulty = 'mixed' THEN p_mix_easy + p_mix_medium + p_mix_hard = p_question_count
             ELSE p_mix_easy = 0 AND p_mix_medium = 0 AND p_mix_hard = 0 END,
    false
  ) THEN
    RETURN pg_catalog.jsonb_build_object('ok', false, 'error', 'invalid_settings');
  END IF;

  INSERT INTO math24_private.create_limits AS budget VALUES (actor, pg_catalog.now(), 1)
  ON CONFLICT (user_id) DO UPDATE SET
    attempts = CASE WHEN budget.window_started <= pg_catalog.now() - interval '10 minutes'
                    THEN 1 ELSE LEAST(budget.attempts + 1, 4) END,
    window_started = CASE WHEN budget.window_started <= pg_catalog.now() - interval '10 minutes'
                          THEN pg_catalog.now() ELSE budget.window_started END
  RETURNING attempts INTO attempt;
  IF attempt > 3 THEN
    RETURN pg_catalog.jsonb_build_object('ok', false, 'error', 'rate_limited');
  END IF;

  FOR i IN 1..32 LOOP
    sample := extensions.gen_random_bytes(3);
    draw := pg_catalog.get_byte(sample, 0) * 65536 + pg_catalog.get_byte(sample, 1) * 256
          + pg_catalog.get_byte(sample, 2);
    CONTINUE WHEN draw >= 16000000;
    code := pg_catalog.lpad((draw % 1000000)::text, 6, '0');
    INSERT INTO public.math24_rooms (
      code, name, owner_id, question_count, duration_minutes, mode, difficulty,
      ranking_mode, mix_easy, mix_medium, mix_hard, host_role
    ) VALUES (code, pg_catalog.btrim(p_name), actor, p_question_count, p_duration_minutes,
      p_mode, p_difficulty, p_ranking_mode, p_mix_easy, p_mix_medium, p_mix_hard, p_host_role)
    ON CONFLICT ON CONSTRAINT math24_rooms_code_key DO NOTHING
    RETURNING id INTO room_id;
    EXIT WHEN room_id IS NOT NULL;
  END LOOP;
  IF room_id IS NULL THEN
    RETURN pg_catalog.jsonb_build_object('ok', false, 'error', 'code_unavailable');
  END IF;

  INSERT INTO public.math24_room_members (room_id, user_id, nickname, role)
  VALUES (room_id, actor, 'เจ้าของห้อง', 'host');
  RETURN pg_catalog.jsonb_build_object('ok', true, 'room_id', room_id, 'code', code);
END
$$;

-- Preserve the original named RPC surface. It uses the same server-side quota.
CREATE OR REPLACE FUNCTION public.math24_create_room(
  p_name text, p_question_count integer, p_duration_minutes integer,
  p_mode text, p_difficulty text, p_ranking_mode text,
  p_mix_easy integer DEFAULT 0, p_mix_medium integer DEFAULT 0, p_mix_hard integer DEFAULT 0
) RETURNS jsonb
LANGUAGE sql SECURITY INVOKER SET search_path = '' AS $$
  SELECT public.math24_create_room($1,$2,$3,$4,$5,$6,$7,$8,$9,'player')
$$;
REVOKE ALL ON FUNCTION public.math24_create_room(text,integer,integer,text,text,text,integer,integer,integer,text)
  FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.math24_create_room(text,integer,integer,text,text,text,integer,integer,integer,text)
  TO authenticated;

CREATE OR REPLACE FUNCTION public.math24_join_room(p_code text, p_nickname text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  actor uuid := auth.uid();
  checked_at timestamptz := pg_catalog.clock_timestamp();
  attempt integer;
  room public.math24_rooms%ROWTYPE;
BEGIN
  IF actor IS NULL THEN
    RETURN pg_catalog.jsonb_build_object('ok', false, 'error', 'auth_required');
  END IF;
  IF p_code IS NULL OR p_code !~ '^[0-9]{6}$'
     OR p_nickname IS NULL OR pg_catalog.char_length(pg_catalog.btrim(p_nickname)) NOT BETWEEN 1 AND 24 THEN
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
  IF NOT FOUND OR room.expires_at <= pg_catalog.clock_timestamp()
     OR ((SELECT pg_catalog.count(*) FROM public.math24_room_members WHERE room_id = room.id) >= 50
         AND NOT EXISTS (SELECT 1 FROM public.math24_room_members WHERE room_id = room.id AND user_id = actor)) THEN
    RETURN pg_catalog.jsonb_build_object('ok', false, 'error', 'room_unavailable');
  END IF;

  INSERT INTO public.math24_room_members AS member (room_id, user_id, nickname, role)
    VALUES (room.id, actor, pg_catalog.btrim(p_nickname), 'player')
  ON CONFLICT ON CONSTRAINT math24_room_members_pkey DO UPDATE SET nickname = EXCLUDED.nickname
    WHERE member.role = 'player';
  RETURN pg_catalog.jsonb_build_object('ok', true, 'room_id', room.id);
END
$$;

CREATE OR REPLACE FUNCTION public.math24_set_ready(p_room_id uuid, p_ready boolean)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  actor uuid := auth.uid();
  room public.math24_rooms%ROWTYPE;
BEGIN
  IF actor IS NULL OR p_ready IS NULL THEN RETURN false; END IF;
  SELECT r.* INTO room FROM public.math24_rooms r
    WHERE r.id = p_room_id AND r.status = 'waiting' AND r.expires_at > pg_catalog.clock_timestamp()
      AND EXISTS (SELECT 1 FROM public.math24_room_members m WHERE m.room_id = r.id AND m.user_id = actor)
    FOR UPDATE;
  IF NOT FOUND OR (room.owner_id = actor AND room.host_role = 'observer') THEN RETURN false; END IF;
  UPDATE public.math24_room_members SET is_ready = p_ready
    WHERE room_id = p_room_id AND user_id = actor;
  RETURN FOUND;
END
$$;

CREATE OR REPLACE FUNCTION public.math24_start_room(p_room_id uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  room public.math24_rooms%ROWTYPE;
  competitors integer;
  all_ready boolean;
BEGIN
  SELECT r.* INTO room FROM public.math24_rooms r
    WHERE r.id = p_room_id AND r.owner_id = auth.uid() AND r.status = 'waiting'
    FOR UPDATE;
  IF NOT FOUND OR room.expires_at <= pg_catalog.clock_timestamp() THEN RETURN false; END IF;
  SELECT pg_catalog.count(*), pg_catalog.bool_and(m.is_ready) INTO competitors, all_ready
    FROM public.math24_room_members m
    WHERE m.room_id = room.id AND (room.host_role = 'player' OR m.user_id <> room.owner_id);
  IF competitors < 2 OR NOT all_ready THEN RETURN false; END IF;
  UPDATE public.math24_rooms SET status = 'started', started_at = pg_catalog.clock_timestamp()
    WHERE id = p_room_id;
  RETURN true;
END
$$;

CREATE OR REPLACE FUNCTION public.math24_leave_room(p_room_id uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  actor uuid := auth.uid();
  owner uuid;
BEGIN
  SELECT r.owner_id INTO owner FROM public.math24_rooms r WHERE r.id = p_room_id
    AND EXISTS (SELECT 1 FROM public.math24_room_members m WHERE m.room_id = r.id AND m.user_id = actor)
    FOR UPDATE;
  IF NOT FOUND THEN RETURN false; END IF;
  IF owner = actor THEN
    DELETE FROM public.math24_rooms WHERE id = p_room_id AND owner_id = actor;
  ELSE
    DELETE FROM public.math24_room_members WHERE room_id = p_room_id AND user_id = actor;
  END IF;
  RETURN FOUND;
END
$$;

-- Revocation preserves event-trigger invocation. Verify with scratch DDL on Local.
REVOKE EXECUTE ON FUNCTION public.rls_auto_enable() FROM PUBLIC, anon, authenticated;
NOTIFY pgrst, 'reload schema';
