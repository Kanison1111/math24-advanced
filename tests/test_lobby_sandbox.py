from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import tempfile
import threading
import unittest

from sandbox.lobby import CAPACITY, connection, server_for


SETTINGS = {
    "name": "ห้องทดสอบ", "nickname": "เจ้าของ", "count": 10, "duration": 1,
    "mode": "advanced", "difficulty": "easy", "ranking": "final",
    "hostRole": "player", "mix": [0, 0, 0],
}


class Player:
    def __init__(self, server):
        self.server = server
        self.cookie = None

    def request(self, action, payload=None, **headers):
        if self.cookie:
            headers.setdefault("Cookie", self.cookie)
        if payload is not None:
            headers.setdefault("Origin", "http://" + self.server.host_header)
            headers["Content-Type"] = "application/json"
        http = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            http.request("GET" if payload is None else "POST", "/api/" + action,
                         None if payload is None else json.dumps(payload), headers)
            response = http.getresponse()
            cookie = response.getheader("Set-Cookie")
            if cookie:
                self.cookie = cookie.split(";", 1)[0]
            return response.status, json.loads(response.read())
        finally:
            http.close()

    def ok(self, action, payload=None):
        status, data = self.request(action, payload)
        if status != 200:
            raise AssertionError((status, data))
        return data["room"]


class LobbyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = 12000
        self.server = server_for(folder.name, clock=lambda: self.now)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.host = self.player()

    def player(self):
        player = Player(self.server)
        player.ok("session", {})
        return player

    def join(self, room, name="ผู้เล่น"):
        player = self.player()
        player.ok("join", {"code": room["code"], "nickname": name})
        return player

    def start(self, host, room, competitors):
        for player in competitors:
            player.ok("ready", {"room": room["id"], "ready": True})
        return host.ok("start", {"room": room["id"]})

    def fixture_scores(self, room):
        with connection(self.server.database, write=True) as db:
            db.execute(
                """INSERT INTO results SELECT room,actor,name,15,3,1,0,20,1
                   FROM members WHERE room=?""", (room["id"],),
            )

    def test_identity_required_and_foreign_origin_rejected(self):
        fresh = Player(self.server)
        self.assertIsNone(fresh.ok("room"))
        self.assertEqual(fresh.request("create", SETTINGS)[0], 401)
        self.assertEqual(fresh.request("session", {}, Origin="https://example.invalid")[0], 403)
        self.assertIsNone(fresh.cookie)
        self.assertEqual(fresh.request("room", Host="example.invalid")[0], 403)

    def test_membership_and_room_scope_enforced_on_server(self):
        room = self.host.ok("create", SETTINGS)
        unrelated = self.player()
        unrelated.ok("create", {**SETTINGS, "name": "ห้อง B"})
        self.assertNotEqual(unrelated.ok("room")["id"], room["id"])
        for action in ("ready", "start", "finish", "leave"):
            payload = {"room": room["id"]}
            if action == "ready":
                payload["ready"] = True
            self.assertEqual(unrelated.request(action, payload)[0], 404)
        guest = self.join(room)
        self.assertEqual(guest.request("ready", {"room": room["id"], "ready": True, "actor": "host"})[0], 400)
        state = guest.ok("ready", {"room": room["id"], "ready": True})
        self.assertEqual([m["ready"] for m in state["members"]], [False, True])
        for action in ("start", "finish"):
            self.assertEqual(guest.request(action, {"room": room["id"]})[0], 403)
        guest.ok("leave", {"room": room["id"]})
        self.assertIsNone(guest.ok("room"))
        self.assertEqual(len(self.host.ok("room")["members"]), 1)

    def test_validation_and_same_room_retry(self):
        forged = {**SETTINGS, "owner": "client", "code": "000000"}
        self.assertEqual(self.host.request("create", forged)[0], 400)
        self.assertEqual(self.host.request("create", {**SETTINGS, "difficulty": "mixed"})[0], 400)
        room = self.host.ok("create", SETTINGS)
        self.assertRegex(room["code"], r"^[0-9]{6}$")
        self.assertEqual(self.host.ok("room")["id"], room["id"])
        guest = self.join(room)
        state = guest.ok("join", {"code": room["code"], "nickname": "different"})
        self.assertEqual(len(state["members"]), 2)

    def test_final_ranking_hidden_from_player_host_until_deadline(self):
        room = self.host.ok("create", SETTINGS)
        guest = self.join(room)
        self.fixture_scores(room)
        for player in (self.host, guest):
            self.assertIsNone(player.ok("room")["results"])
        self.assertEqual(self.host.request("start", {"room": room["id"]})[0], 409)
        running = self.start(self.host, room, [self.host, guest])
        self.assertIsNone(running["results"])
        self.assertIsNone(guest.ok("room")["results"])
        self.assertEqual(guest.request("ready", {"room": room["id"], "ready": False})[0], 409)
        self.now += 5
        self.assertEqual(self.host.ok("start", {"room": room["id"]})["deadline"], running["deadline"])
        self.now += 55
        self.assertEqual(guest.ok("room")["phase"], "finished")
        self.assertEqual(len(guest.ok("room")["results"]), 2)

    def test_observer_sees_final_results_live_without_own_score(self):
        room = self.host.ok("create", {**SETTINGS, "hostRole": "observer"})
        guest = self.join(room, "คนแรก")
        guest.ok("ready", {"room": room["id"], "ready": True})
        self.assertEqual(self.host.request("ready", {"room": room["id"], "ready": True})[0], 409)
        self.assertEqual(self.host.request("start", {"room": room["id"]})[0], 409)
        other = self.join(room, "คนที่สอง")
        self.fixture_scores(room)
        running = self.start(self.host, room, [guest, other])
        self.assertEqual({row["name"] for row in running["results"]}, {"คนแรก", "คนที่สอง"})
        self.assertIsNone(guest.ok("room")["results"])
        self.host.ok("finish", {"room": room["id"]})
        self.assertEqual(len(guest.ok("room")["results"]), 2)
        self.host.ok("leave", {"room": room["id"]})
        self.assertIsNone(guest.ok("room"))

    def test_live_ranking_visible_only_to_members(self):
        room = self.host.ok("create", {**SETTINGS, "ranking": "live"})
        guest = self.join(room)
        self.fixture_scores(room)
        self.start(self.host, room, [self.host, guest])
        self.assertEqual(len(guest.ok("room")["results"]), 2)
        self.assertIsNone(self.player().ok("room"))

    def test_failed_joins_consume_actor_and_source_limits(self):
        data = {"code": "000000", "nickname": "ผู้เล่น"}
        for _ in range(5):
            self.assertEqual(self.host.request("join", data)[0], 409)
        self.assertEqual(self.host.request("join", data)[0], 429)
        for _ in range(74):
            self.assertEqual(self.player().request("join", data)[0], 409)
        self.assertEqual(self.player().request("join", data)[0], 429)
        self.now += 600
        self.assertEqual(self.host.request("join", data)[0], 409)

    def test_capacity_last_slot_race(self):
        room = self.host.ok("create", SETTINGS)
        for _ in range(CAPACITY - 2):
            self.join(room)
        candidates = [self.player(), self.player()]
        barrier = threading.Barrier(2)

        def attempt(player):
            barrier.wait(timeout=5)
            return player.request("join", {"code": room["code"], "nickname": "ที่นั่งสุดท้าย"})

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(attempt, candidates))
        self.assertEqual(sorted(status for status, _ in outcomes), [200, 409])
        self.assertEqual(len(self.host.ok("room")["members"]), CAPACITY)

    def test_create_limit_counts_previous_rooms(self):
        for _ in range(3):
            room = self.host.ok("create", SETTINGS)
            self.host.ok("leave", {"room": room["id"]})
        self.assertEqual(self.host.request("create", SETTINGS)[0], 429)
        self.assertIsNone(self.host.ok("room"))
