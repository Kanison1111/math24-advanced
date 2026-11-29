-- Review on the dedicated Local Supabase before any rollout.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM math24_security_harness.baseline WHERE verified)
     OR pg_catalog.to_regclass('math24_private.results') IS NULL
     OR pg_catalog.to_regclass('math24_private.join_invites') IS NULL THEN
    RAISE EXCEPTION 'Restore and apply the previous reviewed Local migrations first';
  END IF;
END
$$;

CREATE TABLE math24_private.puzzle_bank (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  mode text NOT NULL CHECK (mode IN ('basic','advanced')),
  difficulty text NOT NULL CHECK (difficulty IN ('easy','medium','hard')),
  cards smallint[] NOT NULL CHECK (cardinality(cards) = 4),
  card_key text NOT NULL,
  hint_one text NOT NULL,
  hint_two text NOT NULL,
  UNIQUE (mode, difficulty, card_key)
);
CREATE TABLE math24_private.room_puzzles (
  room_id uuid REFERENCES public.math24_rooms(id) ON DELETE CASCADE,
  position integer CHECK (position BETWEEN 1 AND 20),
  difficulty text NOT NULL,
  cards smallint[] NOT NULL,
  hint_one text NOT NULL,
  hint_two text NOT NULL,
  PRIMARY KEY (room_id, position)
);
ALTER TABLE math24_private.results
  ADD COLUMN revision integer NOT NULL DEFAULT 0,
  ADD COLUMN puzzle_hints integer NOT NULL DEFAULT 0,
  ADD COLUMN puzzle_started_at timestamptz;

REVOKE ALL ON math24_private.puzzle_bank, math24_private.room_puzzles
  FROM PUBLIC, anon, authenticated, service_role;

CREATE FUNCTION public.math24_seed_puzzles(p_puzzles jsonb)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
BEGIN
  TRUNCATE TABLE math24_private.puzzle_bank;
  INSERT INTO math24_private.puzzle_bank (mode, difficulty, cards, card_key, hint_one, hint_two)
    SELECT mode, difficulty, cards, card_key, hint_one, hint_two
    FROM pg_catalog.jsonb_to_recordset(p_puzzles)
      AS x(mode text, difficulty text, cards smallint[], card_key text, hint_one text, hint_two text);
  RETURN true;
END
$$;

CREATE OR REPLACE FUNCTION public.math24_start_room(p_room_id uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  room public.math24_rooms%ROWTYPE;
  level text;
  amount integer;
  selection bigint[] := '{}';
  picked bigint[];
  opened_at timestamptz;
BEGIN
  SELECT r.* INTO room FROM public.math24_rooms r
    WHERE r.id = p_room_id AND r.owner_id = auth.uid() AND r.status = 'waiting'
    FOR UPDATE;
  IF NOT FOUND OR room.expires_at <= pg_catalog.clock_timestamp() THEN RETURN false; END IF;
  IF NOT (SELECT pg_catalog.count(*) >= 2 AND pg_catalog.bool_and(m.is_ready)
         FROM public.math24_room_members m
         WHERE m.room_id = room.id AND (room.host_role = 'player' OR m.user_id <> room.owner_id)) THEN
    RETURN false;
  END IF;

  LOCK TABLE math24_private.puzzle_bank IN SHARE MODE;
  FOREACH level IN ARRAY ARRAY['hard','medium','easy'] LOOP
    amount := CASE
      WHEN room.difficulty = level THEN room.question_count
      WHEN room.difficulty <> 'mixed' THEN 0
      WHEN level = 'hard' THEN room.mix_hard
      WHEN level = 'medium' THEN room.mix_medium
      ELSE room.mix_easy
    END;
    CONTINUE WHEN amount = 0;
    SELECT pg_catalog.array_agg(c.id) INTO picked FROM (
      SELECT b.id FROM math24_private.puzzle_bank b
      WHERE b.mode = room.mode AND b.difficulty = level
        AND NOT EXISTS (
          SELECT 1 FROM math24_private.puzzle_bank used
          WHERE used.id = ANY(selection) AND used.card_key = b.card_key
        )
      ORDER BY pg_catalog.random() LIMIT amount
    ) c;
    IF COALESCE(pg_catalog.cardinality(picked), 0) <> amount THEN RETURN false; END IF;
    selection := selection || picked;
  END LOOP;

  INSERT INTO math24_private.room_puzzles
    SELECT room.id, pg_catalog.row_number() OVER (ORDER BY pg_catalog.random())::integer,
           b.difficulty, b.cards, b.hint_one, b.hint_two
    FROM math24_private.puzzle_bank b WHERE b.id = ANY(selection);
  opened_at := pg_catalog.clock_timestamp();
  INSERT INTO math24_private.results
    (room_id, actor, nickname, score, solved, hints, skipped, elapsed_seconds, puzzle_started_at)
    SELECT room.id, m.user_id, m.nickname, 0, 0, 0, 0, 0, opened_at
    FROM public.math24_room_members m
    WHERE m.room_id = room.id AND (room.host_role = 'player' OR m.user_id <> room.owner_id);
  UPDATE public.math24_rooms SET status = 'started', started_at = opened_at WHERE id = room.id;
  RETURN true;
END
$$;

CREATE FUNCTION math24_private.settle_match(p_room public.math24_rooms, p_now timestamptz)
RETURNS public.math24_rooms LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
  IF p_room.status = 'started' AND (
    p_now >= p_room.started_at + pg_catalog.make_interval(mins => p_room.duration_minutes)
    OR NOT EXISTS (
      SELECT 1 FROM math24_private.results s
      JOIN public.math24_room_members m ON m.room_id = s.room_id AND m.user_id = s.actor
      WHERE s.room_id = p_room.id AND NOT s.finished
    )
  ) THEN
    UPDATE public.math24_rooms SET status = 'finished' WHERE id = p_room.id RETURNING * INTO p_room;
  END IF;
  RETURN p_room;
END
$$;

CREATE FUNCTION public.math24_match_state(p_room_id uuid, p_actor uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  room public.math24_rooms%ROWTYPE;
  stats math24_private.results%ROWTYPE;
  puzzle math24_private.room_puzzles%ROWTYPE;
  checked_at timestamptz;
  limits integer;
  deadline timestamptz;
BEGIN
  SELECT r.* INTO room FROM public.math24_rooms r
    WHERE r.id = p_room_id AND EXISTS (
      SELECT 1 FROM public.math24_room_members m WHERE m.room_id = r.id AND m.user_id = p_actor
    ) FOR UPDATE;
  -- Recheck after acquiring the room lock. A concurrent leave may have
  -- deleted the membership while this statement was waiting for the lock.
  IF NOT FOUND OR room.status = 'waiting' OR NOT EXISTS (
    SELECT 1 FROM public.math24_room_members m WHERE m.room_id = room.id AND m.user_id = p_actor
  ) THEN RETURN null; END IF;
  checked_at := pg_catalog.clock_timestamp();
  room := math24_private.settle_match(room, checked_at);
  deadline := room.started_at + pg_catalog.make_interval(mins => room.duration_minutes);
  SELECT * INTO stats FROM math24_private.results WHERE room_id = room.id AND actor = p_actor;
  IF NOT FOUND THEN
    RETURN pg_catalog.jsonb_build_object('phase', room.status, 'remainingMs',
      CASE WHEN room.status = 'finished' THEN 0 ELSE GREATEST(0, EXTRACT(EPOCH FROM deadline - checked_at) * 1000)::bigint END);
  END IF;
  IF room.status = 'started' AND NOT stats.finished THEN
    SELECT * INTO puzzle FROM math24_private.room_puzzles
      WHERE room_id = room.id AND position = stats.solved + stats.skipped + 1;
  END IF;
  limits := CASE puzzle.difficulty WHEN 'easy' THEN 2 WHEN 'medium' THEN 1 ELSE 0 END;
  RETURN pg_catalog.jsonb_build_object(
    'phase', room.status, 'mode', room.mode, 'count', room.question_count,
    'finished', stats.finished, 'score', stats.score, 'solved', stats.solved, 'skipped', stats.skipped,
    'position', stats.solved + stats.skipped + 1, 'revision', stats.revision,
    'cards', puzzle.cards, 'difficulty', puzzle.difficulty, 'hintsUsed', stats.puzzle_hints, 'hintLimit', limits,
    'hint', CASE stats.puzzle_hints WHEN 1 THEN puzzle.hint_one WHEN 2 THEN puzzle.hint_two END,
    'remainingMs', CASE WHEN room.status = 'finished' THEN 0
      ELSE GREATEST(0, EXTRACT(EPOCH FROM deadline - checked_at) * 1000)::bigint END
  );
END
$$;

CREATE FUNCTION public.math24_match_apply(p_room_id uuid, p_actor uuid, p_revision integer, p_action text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  room public.math24_rooms%ROWTYPE;
  stats math24_private.results%ROWTYPE;
  level text;
  checked_at timestamptz;
  gained integer := 0;
  hint_limit integer;
  elapsed interval;
BEGIN
  SELECT r.* INTO room FROM public.math24_rooms r
    WHERE r.id = p_room_id AND EXISTS (
      SELECT 1 FROM public.math24_room_members m WHERE m.room_id = r.id AND m.user_id = p_actor
    ) FOR UPDATE;
  IF NOT FOUND OR p_action IS NULL OR p_action NOT IN ('correct','incorrect','hint','skip')
     OR NOT EXISTS (
       SELECT 1 FROM public.math24_room_members m WHERE m.room_id = room.id AND m.user_id = p_actor
     ) THEN
    RETURN pg_catalog.jsonb_build_object('outcome', 'unavailable');
  END IF;
  checked_at := pg_catalog.clock_timestamp();
  room := math24_private.settle_match(room, checked_at);
  IF room.status <> 'started' THEN RETURN pg_catalog.jsonb_build_object('outcome', 'unavailable'); END IF;
  SELECT * INTO stats FROM math24_private.results WHERE room_id = room.id AND actor = p_actor;
  IF NOT FOUND OR stats.finished OR stats.revision IS DISTINCT FROM p_revision THEN
    RETURN pg_catalog.jsonb_build_object('outcome', 'stale');
  END IF;
  SELECT p.difficulty INTO level FROM math24_private.room_puzzles p
    WHERE p.room_id = room.id AND p.position = stats.solved + stats.skipped + 1;
  IF NOT FOUND THEN RETURN pg_catalog.jsonb_build_object('outcome', 'unavailable'); END IF;
  IF p_action = 'hint' THEN
    hint_limit := CASE level WHEN 'easy' THEN 2 WHEN 'medium' THEN 1 ELSE 0 END;
    IF stats.puzzle_hints >= hint_limit THEN RETURN pg_catalog.jsonb_build_object('outcome', 'unavailable'); END IF;
    UPDATE math24_private.results SET revision = revision + 1, hints = hints + 1, puzzle_hints = puzzle_hints + 1
      WHERE room_id = room.id AND actor = p_actor;
  ELSIF p_action = 'incorrect' THEN
    UPDATE math24_private.results SET revision = revision + 1 WHERE room_id = room.id AND actor = p_actor;
  ELSE
    IF p_action = 'correct' THEN
      elapsed := checked_at - stats.puzzle_started_at;
      gained := GREATEST(0,
        CASE level WHEN 'easy' THEN 10 WHEN 'medium' THEN 20 ELSE 30 END
        + CASE WHEN elapsed <= interval '30 seconds' THEN 10 WHEN elapsed <= interval '60 seconds' THEN 5 ELSE 0 END
        - stats.puzzle_hints * CASE level WHEN 'easy' THEN 5 ELSE 10 END);
    END IF;
    UPDATE math24_private.results SET revision = revision + 1, score = score + gained,
      solved = solved + CASE WHEN p_action = 'correct' THEN 1 ELSE 0 END,
      skipped = skipped + CASE WHEN p_action = 'skip' THEN 1 ELSE 0 END,
      puzzle_hints = 0, puzzle_started_at = checked_at,
      finished = stats.solved + stats.skipped + 1 >= room.question_count,
      elapsed_seconds = GREATEST(0, pg_catalog.floor(EXTRACT(EPOCH FROM checked_at - room.started_at)))::integer
      WHERE room_id = room.id AND actor = p_actor;
    PERFORM math24_private.settle_match(room, checked_at);
  END IF;
  RETURN pg_catalog.jsonb_build_object('outcome', p_action, 'awarded', gained);
END
$$;

CREATE FUNCTION public.math24_finish_room(p_room_id uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
BEGIN
  UPDATE public.math24_rooms SET status = 'finished'
    WHERE id = p_room_id AND owner_id = auth.uid() AND status = 'started';
  RETURN FOUND;
END
$$;

REVOKE ALL ON FUNCTION public.math24_seed_puzzles(jsonb),
  public.math24_match_state(uuid,uuid), public.math24_match_apply(uuid,uuid,integer,text)
  FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.math24_seed_puzzles(jsonb),
  public.math24_match_state(uuid,uuid), public.math24_match_apply(uuid,uuid,integer,text) TO service_role;
REVOKE ALL ON FUNCTION public.math24_finish_room(uuid) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.math24_finish_room(uuid) TO authenticated;
NOTIFY pgrst, 'reload schema';
