"""Exercise ranking authorization on the migrated, dedicated Local Supabase."""

import json
import unittest
import uuid

from local_db import LocalDB, SqlError, literal


class RankingTests(unittest.TestCase):
    def setUp(self):
        self.db = LocalDB()
        self.actors = [str(uuid.uuid4()) for _ in range(4)]
        self.host, self.first, self.second, self.outsider = self.actors
        self.addCleanup(self.cleanup)
        for actor in self.actors:
            self.db.execute("INSERT INTO auth.users(id, aud, role, is_anonymous) VALUES ("
                            + literal(actor) + ", 'authenticated', 'authenticated', true)")

    def cleanup(self):
        self.db.execute("DELETE FROM auth.users WHERE id IN (" + ",".join(map(literal, self.actors)) + ")")

    def room(self, mode, role):
        response = json.loads(self.db.execute(
            "SELECT public.math24_create_room('Rank test', 5, 10, 'basic', 'easy', "
            + literal(mode) + ", 0, 0, 0, " + literal(role) + ")", actor=self.host))
        self.assertIs(response["ok"], True)
        self.room_id = response["room_id"]
        self.code = response["code"]
        for index, actor in enumerate((self.first, self.second)):
            joined = json.loads(self.db.execute(
                f"SELECT public.math24_join_room({literal(self.code)},'Player {index}')", actor=actor))
            self.assertIs(joined["ok"], True)

    def start(self, role):
        competitors = (self.host, self.first, self.second) if role == "player" else (self.first, self.second)
        for actor in competitors:
            self.assertEqual(self.db.execute(
                f"SELECT public.math24_set_ready({literal(self.room_id)},true)", actor=actor), "t")
        self.assertEqual(self.db.execute(
            f"SELECT public.math24_start_room({literal(self.room_id)})", actor=self.host), "t")
        self.db.execute(
            """INSERT INTO math24_private.results
               (room_id, actor, nickname, score, solved, hints, skipped, elapsed_seconds)
               SELECT room_id, user_id, nickname, 20, 1, 0, 0, 12
               FROM public.math24_room_members WHERE room_id=""" + literal(self.room_id) +
            " ON CONFLICT (room_id, actor) DO UPDATE SET score=20, solved=1, elapsed_seconds=12"
        )


    def rank(self, actor):
        value = self.db.execute(f"SELECT public.math24_read_ranking({literal(self.room_id)})",
                                actor=actor, unauthenticated=actor is None)
        return json.loads(value) if value else None

    def test_final_player_host_waits_for_deadline(self):
        self.room("final", "player")
        self.assertIsNone(self.rank(self.host))
        self.start("player")
        self.assertIsNone(self.rank(self.host))
        self.assertIsNone(self.rank(self.first))
        self.db.execute("UPDATE public.math24_rooms SET started_at=now()-interval '11 minutes' WHERE id="
                        + literal(self.room_id))
        self.assertEqual(len(self.rank(self.host)), 3)
        self.assertEqual(len(self.rank(self.first)), 3)

    def test_final_observer_reads_other_players_only(self):
        self.room("final", "observer")
        self.start("observer")
        self.assertEqual({row["name"] for row in self.rank(self.host)}, {"Player 0", "Player 1"})
        self.assertIsNone(self.rank(self.first))
        self.db.execute("UPDATE public.math24_rooms SET status='finished' WHERE id=" + literal(self.room_id))
        self.assertEqual(len(self.rank(self.first)), 2)

    def test_live_rankings_revoked_on_leave(self):
        self.room("live", "player")
        self.start("player")
        self.assertEqual(len(self.rank(self.first)), 3)
        self.assertIsNone(self.rank(self.outsider))
        self.db.execute(f"SELECT public.math24_leave_room({literal(self.room_id)})", actor=self.first)
        self.assertIsNone(self.rank(self.first))

    def test_no_session_or_direct_table_access(self):
        self.room("live", "player")
        self.start("player")
        with self.assertRaises(SqlError) as denied:
            self.rank(None)
        self.assertEqual(denied.exception.state, "42501")
        for statement in ("SELECT 1 FROM math24_private.results",
                          "UPDATE math24_private.results SET score=100"):
            with self.subTest(statement=statement), self.assertRaises(SqlError) as denied:
                self.db.execute(statement, actor=self.host)
            self.assertEqual(denied.exception.state, "42501")


if __name__ == "__main__":
    unittest.main(verbosity=2)
