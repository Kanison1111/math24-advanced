"""Loopback-only multiplayer lobby with a disposable SQLite database."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import sqlite3
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
CAPACITY = 50
SESSION_AGE = 86400
COOKIE = "math24_sandbox"
ASSETS = {
    "/": ("sandbox/lobby.html", "text/html"),
    "/lobby.js": ("sandbox/lobby.js", "text/javascript"),
    "/theme.css": ("theme.css", "text/css"),
    "/singleplayer.css": ("singleplayer.css", "text/css"),
    "/multiplayer.css": ("multiplayer.css", "text/css"),
    "/math24-rules.js": ("math24-rules.js", "text/javascript"),
    "/index.html": ("index.html", "text/html"),
    "/multiplayer.html": ("multiplayer.html", "text/html"),
    "/multiplayer.js": ("multiplayer.js", "text/javascript"),
}
SCHEMA = """
CREATE TABLE sessions (actor TEXT PRIMARY KEY, token_hash TEXT UNIQUE, expires INTEGER);
CREATE TABLE rooms (
    id TEXT PRIMARY KEY, code TEXT UNIQUE, owner TEXT REFERENCES sessions(actor),
    settings TEXT NOT NULL, started INTEGER, deadline INTEGER, finished INTEGER
);
CREATE TABLE members (
    actor TEXT PRIMARY KEY REFERENCES sessions(actor),
    room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    name TEXT NOT NULL, ready INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX members_room ON members(room);
CREATE TABLE attempts (
    action TEXT, subject TEXT, window INTEGER, count INTEGER NOT NULL,
    PRIMARY KEY (action, subject, window)
);
-- Reserved for a future authoritative scorer. The HTTP API only reads these rows.
CREATE TABLE results (
    room TEXT REFERENCES rooms(id) ON DELETE CASCADE, actor TEXT, name TEXT NOT NULL,
    score INTEGER NOT NULL, solved INTEGER NOT NULL, hints INTEGER NOT NULL,
    skipped INTEGER NOT NULL, elapsed INTEGER NOT NULL, finished INTEGER NOT NULL,
    PRIMARY KEY (room, actor)
);
"""


class Rejected(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


def fail(status, code):
    raise Rejected(status, code)


def require_fields(data, *fields):
    if set(data) != set(fields):
        fail(400, "invalid_input")


def name_field(value, limit):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= limit
            or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value)):
        fail(400, "invalid_input")
    return value.strip()


def create_settings(data):
    require_fields(data, "name", "nickname", "count", "duration", "mode",
                   "difficulty", "ranking", "mix", "hostRole")
    nickname = name_field(data["nickname"], 24)
    count, duration, mix = data["count"], data["duration"], data["mix"]
    if (
        type(count) is not int or count not in (5, 10, 15, 20)
        or type(duration) is not int or not 1 <= duration <= 120
        or data["mode"] not in ("basic", "advanced")
        or data["difficulty"] not in ("easy", "medium", "hard", "mixed")
        or data["ranking"] not in ("live", "final")
        or data["hostRole"] not in ("observer", "player")
        or not isinstance(mix, list) or len(mix) != 3
        or any(type(number) is not int or not 0 <= number <= 20 for number in mix)
        or (sum(mix) != count if data["difficulty"] == "mixed" else any(mix))
    ):
        fail(400, "invalid_input")
    return {**data, "name": name_field(data["name"], 60), "nickname": nickname}


@contextmanager
def connection(path, write=False):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    finally:
        db.close()


def consume(db, action, subject, now, maximum):
    window = now // 600
    db.execute("DELETE FROM attempts WHERE window < ?", (window,))
    row = db.execute(
        """INSERT INTO attempts VALUES (?, ?, ?, 1)
           ON CONFLICT DO UPDATE SET count=count+1 RETURNING count""",
        (action, subject, window),
    ).fetchone()
    return row["count"] <= maximum


def current_room(db, actor):
    return db.execute(
        "SELECT rooms.* FROM rooms JOIN members ON rooms.id=members.room WHERE members.actor=?",
        (actor,),
    ).fetchone()


def phase(room, now):
    if room["started"] is None:
        return "waiting"
    if room["finished"] is not None or now >= room["deadline"]:
        return "finished"
    return "running"


def roster(db, room):
    observer = json.loads(room["settings"])["hostRole"] == "observer"
    return [
        {"name": row["name"], "ready": bool(row["ready"]), "actor": row["actor"],
         "owner": row["actor"] == room["owner"],
         "observer": observer and row["actor"] == room["owner"]}
        for row in db.execute("SELECT actor,name,ready FROM members WHERE room=? ORDER BY rowid",
                              (room["id"],))
    ]


def can_start(players):
    competitors = [player for player in players if not player["observer"]]
    return len(competitors) >= 2 and all(player["ready"] for player in competitors)


def snapshot(db, actor, now):
    room = current_room(db, actor)
    if room is None:
        return None

    settings = json.loads(room["settings"])
    players = roster(db, room)
    state = phase(room, now)
    owner = actor == room["owner"]
    visible = state == "finished" or (
        state == "running" and (settings["ranking"] == "live"
                               or (owner and settings["hostRole"] == "observer"))
    )
    results = None
    if visible:
        results = [dict(row) for row in db.execute(
            """SELECT name,score,solved,hints,skipped,elapsed,finished FROM results
               WHERE room=? AND NOT (? AND actor=?)
               ORDER BY score DESC, solved DESC, elapsed, name""",
            (room["id"], settings["hostRole"] == "observer", room["owner"]),
        )]
    settings.pop("nickname")
    return {
        **settings, "id": room["id"], "code": room["code"], "phase": state, "owner": owner,
        "deadline": room["deadline"], "canStart": owner and state == "waiting" and can_start(players),
        "members": [dict({"self": player["actor"] == actor},
                         **{key: value for key, value in player.items() if key != "actor"})
                    for player in players],
        "results": results,
    }


def create(db, actor, data, room):
    settings = create_settings(data)
    if room is not None:
        if room["owner"] == actor and json.loads(room["settings"]) == settings:
            return
        fail(409, "already_in_room")
    room_id = secrets.token_hex(16)
    for _ in range(10):
        code = f"{secrets.randbelow(1_000_000):06d}"
        if db.execute("SELECT 1 FROM rooms WHERE code=?", (code,)).fetchone() is None:
            break
    else:
        fail(503, "server_unavailable")
    db.execute("INSERT INTO rooms (id, code, owner, settings) VALUES (?, ?, ?, ?)",
               (room_id, code, actor, json.dumps(settings)))
    db.execute("INSERT INTO members (actor,room,name) VALUES (?, ?, ?)",
               (actor, room_id, settings["nickname"]))


def join(db, actor, data, room):
    require_fields(data, "code", "nickname")
    code, name = data["code"], name_field(data["nickname"], 24)
    if not isinstance(code, str) or re.fullmatch(r"[0-9]{6}", code) is None:
        fail(400, "invalid_input")
    if room is not None:
        if room["code"] == code:
            return
        fail(409, "already_in_room")
    target = db.execute("SELECT id,started FROM rooms WHERE code=?", (code,)).fetchone()
    if target is None or target["started"] is not None or db.execute(
        "SELECT count(*) FROM members WHERE room=?", (target["id"],)
    ).fetchone()[0] >= CAPACITY:
        fail(409, "room_unavailable")
    db.execute("INSERT INTO members (actor,room,name) VALUES (?, ?, ?)",
               (actor, target["id"], name))


def change_room(db, actor, action, data, room, now):
    require_fields(data, *("room", "ready") if action == "ready" else ("room",))
    if room is None or room["id"] != data["room"]:
        fail(404, "room_unavailable")
    owner = actor == room["owner"]
    state = phase(room, now)
    if action == "leave":
        if owner:
            db.execute("DELETE FROM rooms WHERE id=?", (room["id"],))
        else:
            db.execute("DELETE FROM members WHERE actor=?", (actor,))
        return
    if action == "ready":
        if type(data["ready"]) is not bool:
            fail(400, "invalid_input")
        if state != "waiting" or (owner and json.loads(room["settings"])["hostRole"] == "observer"):
            fail(409, "invalid_state")
        db.execute("UPDATE members SET ready=? WHERE actor=?", (data["ready"], actor))
        return
    if not owner:
        fail(403, "owner_only")
    if action == "start" and state == "waiting":
        if not can_start(roster(db, room)):
            fail(409, "players_unready")
        deadline = now + json.loads(room["settings"])["duration"] * 60
        db.execute("UPDATE rooms SET started=?,deadline=? WHERE id=?", (now, deadline, room["id"]))
    if action == "finish":
        if state == "waiting":
            fail(409, "invalid_state")
        if state == "running":
            db.execute("UPDATE rooms SET finished=? WHERE id=?", (now, room["id"]))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # Do not write request paths, identities, or headers to logs.
        pass

    def respond(self, status, data, kind="application/json", cookie=None):
        content = json.dumps(data).encode() if kind == "application/json" else data
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(content)

    def actor(self, db, now):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        token = cookies.get(COOKIE)
        if token is not None:
            row = db.execute("SELECT actor FROM sessions WHERE token_hash=? AND expires>?",
                             (sha256(token.value.encode()).hexdigest(), now)).fetchone()
            return row["actor"] if row else None
        return None

    def check_host(self):
        if self.headers.get("Host") != self.server.host_header:
            fail(403, "invalid_origin")

    def do_GET(self):
        try:
            self.check_host()
            if self.path in ASSETS:
                path, kind = ASSETS[self.path]
                self.respond(200, (ROOT / path).read_bytes(), kind)
                return
            if self.path != "/api/room":
                fail(404, "not_found")
            with connection(self.server.database) as db:
                now = int(self.server.clock())
                actor = self.actor(db, now)
                result = snapshot(db, actor, now) if actor else None
            self.respond(200, {"room": result})
        except Rejected as error:
            self.respond(error.status, {"error": error.code})

    def do_POST(self):
        try:
            self.check_host()
            if self.headers.get("Origin") != "http://" + self.server.host_header:
                fail(403, "invalid_origin")
            if self.headers.get_content_type() != "application/json":
                fail(415, "invalid_input")
            length = self.headers.get("Content-Length", "")
            if not length.isascii() or not length.isdecimal() or len(length) > 4 or not 1 <= int(length) <= 4096:
                fail(400, "invalid_input")
            try:
                data = json.loads(self.rfile.read(int(length)))
            except (ValueError, RecursionError):
                fail(400, "invalid_input")
            if not isinstance(data, dict):
                fail(400, "invalid_input")
            action = self.path.removeprefix("/api/")
            if self.path != "/api/" + action or action not in (
                "session", "create", "join", "ready", "start", "finish", "leave"
            ):
                fail(404, "not_found")
            self.mutate(action, data)
        except Rejected as error:
            self.respond(error.status, {"error": error.code})

    def mutate(self, action, data):
        cookie = None
        error = None
        with connection(self.server.database, write=True) as db:
            now = int(self.server.clock())
            actor = self.actor(db, now)
            # This loopback service sees every browser as one source. The shared
            # budget complements the actor budget across fresh sessions.
            source = self.client_address[0]
            if action == "session":
                require_fields(data)
                if actor is None:
                    if not consume(db, action, source, now, 120):
                        error = (429, "rate_limited")
                    else:
                        actor, token = secrets.token_hex(16), secrets.token_urlsafe(32)
                        db.execute("INSERT INTO sessions VALUES (?, ?, ?)",
                                   (actor, sha256(token.encode()).hexdigest(), now + SESSION_AGE))
                        cookie = f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_AGE}"
            else:
                if actor is None:
                    fail(401, "session_required")
                room = current_room(db, actor)
                if action in ("create", "join"):
                    actor_allowed = consume(db, action, actor, now, 3 if action == "create" else 5)
                    source_allowed = consume(db, action, source, now, 20 if action == "create" else 80)
                    if not actor_allowed or not source_allowed:
                        error = (429, "rate_limited")
                    else:
                        # Start a savepoint after consuming the budget. Expected
                        # denials leave the budget committed and room state intact.
                        db.execute("SAVEPOINT room_action")
                        try:
                            (create if action == "create" else join)(db, actor, data, room)
                        except Rejected as rejected:
                            db.execute("ROLLBACK TO room_action")
                            error = (rejected.status, rejected.code)
                        db.execute("RELEASE room_action")
                else:
                    change_room(db, actor, action, data, room, now)
            result = snapshot(db, actor, now) if not error else None
        if error:
            fail(*error)
        self.respond(200, {"room": result}, cookie=cookie)


def server_for(directory, port=0, clock=time.time):
    database = Path(directory) / "lobby.sqlite"
    # Use only the fresh database in the disposable directory.
    with sqlite3.connect(database) as db:
        db.executescript("BEGIN;\n" + SCHEMA)
    db.close()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.database = database
    server.clock = clock
    server.host_header = f"127.0.0.1:{server.server_port}"
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="math24-lobby-") as directory:
        with server_for(directory, args.port) as server:
            print(f"Math 24 lobby sandbox: http://{server.host_header}/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
