-- App-owned base schema, authored against the reviewed schema contract.
CREATE TABLE public.math24_rooms (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  code text NOT NULL CONSTRAINT math24_rooms_code_key UNIQUE CHECK (code ~ '^[0-9]{6}$'),
  name text NOT NULL CHECK (pg_catalog.char_length(pg_catalog.btrim(name)) BETWEEN 1 AND 60),
  owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  question_count integer NOT NULL CHECK (question_count IN (5, 10, 15, 20)),
  duration_minutes integer NOT NULL CHECK (duration_minutes BETWEEN 1 AND 120),
  mode text NOT NULL CHECK (mode IN ('basic', 'advanced')),
  difficulty text NOT NULL CHECK (difficulty IN ('easy', 'medium', 'hard', 'mixed')),
  mix_easy integer NOT NULL DEFAULT 0 CHECK (mix_easy BETWEEN 0 AND 20),
  mix_medium integer NOT NULL DEFAULT 0 CHECK (mix_medium BETWEEN 0 AND 20),
  mix_hard integer NOT NULL DEFAULT 0 CHECK (mix_hard BETWEEN 0 AND 20),
  ranking_mode text NOT NULL CHECK (ranking_mode IN ('live', 'final')),
  status text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'started', 'finished')),
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  expires_at timestamptz NOT NULL DEFAULT (pg_catalog.now() + interval '24 hours'),
  started_at timestamptz,
  CONSTRAINT math24_mix_valid CHECK (
    (difficulty = 'mixed' AND mix_easy + mix_medium + mix_hard = question_count)
    OR (difficulty <> 'mixed' AND mix_easy = 0 AND mix_medium = 0 AND mix_hard = 0)
  )
);

CREATE TABLE public.math24_room_members (
  room_id uuid NOT NULL REFERENCES public.math24_rooms(id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  nickname text NOT NULL CHECK (pg_catalog.char_length(pg_catalog.btrim(nickname)) BETWEEN 1 AND 24),
  role text NOT NULL CHECK (role IN ('host', 'player')),
  is_ready boolean NOT NULL DEFAULT false,
  joined_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  PRIMARY KEY (room_id, user_id)
);
CREATE INDEX math24_room_members_user_idx ON public.math24_room_members (user_id);

CREATE TABLE public.math24_join_limits (
  user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  window_started timestamptz NOT NULL DEFAULT pg_catalog.now(),
  attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0)
);

CREATE FUNCTION public.math24_is_member(p_room_id uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $$
  SELECT EXISTS (
    SELECT 1 FROM public.math24_room_members m
    WHERE m.room_id = p_room_id AND m.user_id = (SELECT auth.uid())
  )
$$;

ALTER TABLE public.math24_rooms ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.math24_room_members ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.math24_join_limits ENABLE ROW LEVEL SECURITY;
CREATE POLICY math24_room_read ON public.math24_rooms FOR SELECT TO authenticated
  USING (public.math24_is_member(id));
CREATE POLICY math24_member_read ON public.math24_room_members FOR SELECT TO authenticated
  USING (public.math24_is_member(room_id));
