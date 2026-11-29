-- Candidate for review after local-lobby-hardening.sql on the dedicated Local Supabase.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM math24_security_harness.baseline WHERE verified)
     OR pg_catalog.to_regclass('math24_private.create_limits') IS NULL THEN
    RAISE EXCEPTION 'A verified and upgraded Local Supabase restore is required';
  END IF;
END;
$$;

-- Future server-side adjudication writes these rows. No player write path is exposed.
CREATE TABLE math24_private.results (
  room_id uuid NOT NULL REFERENCES public.math24_rooms(id) ON DELETE CASCADE,
  actor uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  nickname text NOT NULL,
  score integer NOT NULL CHECK (score >= 0),
  solved integer NOT NULL CHECK (solved >= 0),
  hints integer NOT NULL CHECK (hints >= 0),
  skipped integer NOT NULL CHECK (skipped >= 0),
  elapsed_seconds integer NOT NULL CHECK (elapsed_seconds >= 0),
  finished boolean NOT NULL DEFAULT false,
  PRIMARY KEY (room_id, actor)
);
ALTER TABLE math24_private.results ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON math24_private.results FROM PUBLIC, anon, authenticated, service_role;

CREATE FUNCTION public.math24_read_ranking(p_room_id uuid)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $$
  SELECT COALESCE((
    SELECT pg_catalog.jsonb_agg(
      pg_catalog.jsonb_build_object(
        'name', s.nickname, 'score', s.score, 'solved', s.solved, 'hints', s.hints,
        'skipped', s.skipped, 'elapsedSeconds', s.elapsed_seconds, 'finished', s.finished
      ) ORDER BY s.score DESC, s.solved DESC, s.elapsed_seconds, s.actor
    )
    FROM math24_private.results s
    WHERE s.room_id = r.id AND (r.host_role <> 'observer' OR s.actor <> r.owner_id)
  ), '[]'::jsonb)
  FROM public.math24_rooms r
  WHERE r.id = p_room_id
    AND EXISTS (
      SELECT 1 FROM public.math24_room_members m WHERE m.room_id = r.id AND m.user_id = auth.uid()
    )
    AND (r.status = 'finished' OR (r.status = 'started' AND (
      r.started_at + pg_catalog.make_interval(mins => r.duration_minutes) <= pg_catalog.now()
      OR r.ranking_mode = 'live'
      OR (r.host_role = 'observer' AND r.owner_id = auth.uid())
    )));
$$;
REVOKE ALL ON FUNCTION public.math24_read_ranking(uuid) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.math24_read_ranking(uuid) TO authenticated;
NOTIFY pgrst, 'reload schema';
