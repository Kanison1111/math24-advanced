"""Serve the Multiplayer UI against an isolated, reviewed Local Supabase."""

import argparse
import base64
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re

from sandbox.lobby import ASSETS, Handler, ROOT, Rejected
from scripts.security.local_db import Blocked, LocalDB, SqlError, literal

PREVIEW = Path(__file__).resolve().parent
SDK = PREVIEW / "node_modules/@supabase/supabase-js/dist/umd/supabase.js"
ROOM_KEYS = {
    "id", "code", "ownerId", "status", "name", "count", "duration",
    "mode", "difficulty", "ranking", "mixEasy", "mixMedium", "mixHard",
}
MEMBER_KEYS = {"actor", "name", "ready"}


def public_key(key):
    if re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", key):
        return True
    try:
        header, claims, signature = key.split(".")
        if not all(re.fullmatch(r"[A-Za-z0-9_-]+", part) for part in (header, claims, signature)):
            return False
        contents = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
        return isinstance(contents, dict) and contents.get("role") == "anon"
    except (ValueError, UnicodeError):
        return False


def config_for(url, key, mapping, *, match_url=None, admissions=False):
    match = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})", url)
    if not match or not 1024 <= int(match[1]) <= 65535:
        raise ValueError("Use the HTTP endpoint of the dedicated loopback Local Supabase.")
    if not public_key(key):
        raise ValueError("Use the local publishable key or a legacy key with the anon role.")
    if not isinstance(mapping, dict) or mapping.get("reviewed") is not True or not re.fullmatch(
        r"[0-9a-f]{64}", str(mapping.get("baseline_sha256"))
    ):
        raise ValueError("The UI mapping must reference a reviewed schema baseline.")
    fields = {}
    for name, expected in (("rooms", ROOM_KEYS), ("members", MEMBER_KEYS)):
        columns = mapping.get(name)
        if name == "rooms" and isinstance(columns, dict) and "hostRole" in columns:
            expected = expected | {"hostRole"}
            if columns["hostRole"] != "host_role":
                raise ValueError("Use host_role only after applying the reviewed local migration.")
        if not isinstance(columns, dict) or set(columns) != expected or any(
            not isinstance(column, str) or not re.fullmatch(r"[a-z_][a-z0-9_]*", column)
            for column in columns.values()
        ) or len(set(columns.values())) != len(expected):
            raise ValueError("Map every UI field to a distinct reviewed column.")
        fields[name] = columns
    config = {"url": url, "key": key, "fields": fields}
    if match_url:
        port = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})", match_url)
        if not port or not 1024 <= int(port[1]) <= 65535:
            raise ValueError("Use a loopback match service endpoint.")
        config["matchUrl"] = match_url
    if match_url or admissions:
        config["admissions"] = True
    return config


class PreviewHandler(Handler):
    def do_POST(self):
        self.respond(405, {"error": "not_found"})

    def do_GET(self):
        try:
            self.check_host()
            if self.path == "/":
                html = (ROOT / "sandbox/lobby.html").read_text()
                html = html.replace("<body>", '<body data-lobby-backend="supabase">', 1)
                scripts = (
                    '<script defer src="./supabase-sdk.js"></script>\n'
                    '  <script defer src="./supabase-config.js"></script>\n'
                    '  <script defer src="./supabase-adapter.js"></script>\n  '
                )
                html = html.replace('<script defer src="./lobby.js">', scripts + '<script defer src="./lobby.js">', 1)
                self.respond(200, html.encode(), "text/html")
            elif self.path == "/supabase-sdk.js":
                self.respond(200, SDK.read_bytes(), "text/javascript")
            elif self.path == "/supabase-config.js":
                script = "globalThis.math24SupabaseConfig = " + json.dumps(self.server.config) + ";"
                self.respond(200, script.encode(), "text/javascript")
            elif self.path == "/supabase-adapter.js":
                self.respond(200, (PREVIEW / "adapter.js").read_bytes(), "text/javascript")
            elif self.path in ASSETS:
                path, kind = ASSETS[self.path]
                self.respond(200, (ROOT / path).read_bytes(), kind)
            else:
                self.respond(404, {"error": "not_found"})
        except Rejected as error:
            self.respond(error.status, {"error": error.code})


def server_for(config, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), PreviewHandler)
    server.config = config
    server.host_header = f"127.0.0.1:{server.server_port}"
    return server


def verify_local_mapping(db, config, baseline_hash):
    marker = db.rows("SELECT sha256, verified FROM math24_security_harness.baseline")
    if marker != [{"sha256": baseline_hash, "verified": True}]:
        raise Blocked("Restore and verify the same baseline before opening the preview.")
    if config.get("admissions") and db.rows(
        "SELECT to_regprocedure('public.math24_issue_invite(uuid)') IS NOT NULL AS enabled"
    ) != [{"enabled": True}]:
        raise Blocked("Apply the reviewed admission migration before enabling invitations.")
    if config.get("matchUrl") and db.rows(
        "SELECT to_regprocedure('public.math24_match_state(uuid,uuid)') IS NOT NULL AS enabled"
    ) != [{"enabled": True}]:
        raise Blocked("Apply the reviewed match migration before enabling the match service.")
    for name, table in (("rooms", "math24_rooms"), ("members", "math24_room_members")):
        columns = db.rows(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='public' "
            "AND table_name=" + literal(table)
        )
        if not set(config["fields"][name].values()) <= {row["column_name"] for row in columns}:
            raise Blocked("The UI mapping differs from the restored Local Supabase columns.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mapping", required=True, type=Path)
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    try:
        mapping = json.loads(args.mapping.read_text())
    except (OSError, ValueError):
        parser.error("Could not read the reviewed UI mapping.")
    try:
        config = config_for(
            os.environ.get("MATH24_LOCAL_SUPABASE_URL", "http://127.0.0.1:54321"),
            os.environ.get("MATH24_LOCAL_SUPABASE_PUBLISHABLE_KEY", ""),
            mapping,
            match_url=os.environ.get("MATH24_LOCAL_MATCH_URL"),
            admissions=os.environ.get("MATH24_LOCAL_ADMISSIONS") == "1",
        )
    except ValueError as error:
        parser.error(str(error))
    if not SDK.is_file():
        parser.error("Install the pinned SDK with npm ci --prefix sandbox/supabase.")
    try:
        verify_local_mapping(LocalDB(), config, mapping["baseline_sha256"])
    except (Blocked, SqlError, OSError) as error:
        parser.error("Could not verify the Local Supabase baseline: " + str(error))
    with server_for(config, args.port) as server:
        print(f"Math 24 Local Supabase preview: http://{server.host_header}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
