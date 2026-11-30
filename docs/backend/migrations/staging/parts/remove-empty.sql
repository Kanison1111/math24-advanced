-- Stop traffic and disable access first if there is any possibility of active users.
-- No CASCADE. This aborts if any app data other than the reproducible puzzle seed exists.
LOCK TABLE public.math24_rooms, public.math24_room_members, public.math24_join_limits,
  math24_private.create_limits, math24_private.results, math24_private.admission_budget,
  math24_private.join_invites, math24_private.puzzle_bank, math24_private.room_puzzles
  IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.math24_rooms)
     OR EXISTS (SELECT 1 FROM public.math24_room_members)
     OR EXISTS (SELECT 1 FROM public.math24_join_limits)
     OR EXISTS (SELECT 1 FROM math24_private.create_limits)
     OR EXISTS (SELECT 1 FROM math24_private.results)
     OR EXISTS (SELECT 1 FROM math24_private.admission_budget)
     OR EXISTS (SELECT 1 FROM math24_private.join_invites)
     OR EXISTS (SELECT 1 FROM math24_private.room_puzzles) THEN
    RAISE EXCEPTION 'Math 24 has data: disable access and preserve it instead of removing the schema';
  END IF;
END
$$;
