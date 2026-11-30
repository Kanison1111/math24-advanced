"""Exercise a 50-member room through real, isolated Supabase Auth/PostgREST."""

import concurrent.futures
import json
import os
import re
import ssl
from statistics import median, quantiles
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import ProxyHandler, HTTPSHandler, Request, build_opener


def main():
    url = os.environ.get("MATH24_LOCAL_SUPABASE_LOAD_URL", "http://127.0.0.1:54321")
    if not re.fullmatch(r"https?://127\.0\.0\.1:[0-9]{1,5}", url):
        raise SystemExit("Use the reviewed local test Auth/PostgREST endpoint.")
    key = os.environ["MATH24_LOCAL_SUPABASE_PUBLISHABLE_KEY"]
    ca = os.environ.get("MATH24_LOCAL_HTTPS_CA")
    context = ssl.create_default_context(cafile=ca) if ca else ssl.create_default_context()
    http = build_opener(ProxyHandler({}), HTTPSHandler(context=context))

    def call(path, session=None, payload=None):
        headers = {"apikey": key}
        if session:
            headers["Authorization"] = "Bearer " + session
        data = json.dumps(payload).encode() if payload is not None else None
        if data:
            headers["Content-Type"] = "application/json"
        request = Request(url + path, data=data, headers=headers)
        try:
            with http.open(request, timeout=12) as response:
                raw = response.read()
                return json.loads(raw)
        except HTTPError as error:
            raise RuntimeError(f"Local API {path.split('?')[0]} returned HTTP {error.code}") from None

    def signup():
        session = call("/auth/v1/signup", payload={"data": {}})
        return session["access_token"], session["user"]["id"]

    def rpc(name, session, **fields):
        return call("/rest/v1/rpc/math24_" + name, session, fields)

    def enter(session, name, room, invite):
        return rpc("join_room", session, p_code=room["code"], p_nickname=name, p_invite=invite)

    owner, owner_id = signup()
    room = rpc("create_room", owner, p_name="Classroom load", p_question_count=5, p_duration_minutes=10,
               p_mode="basic", p_difficulty="easy", p_ranking_mode="final",
               p_mix_easy=0, p_mix_medium=0, p_mix_hard=0, p_host_role="observer")
    assert room["ok"]
    room_id = room["room_id"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        try:
            started = perf_counter()
            invites = rpc("issue_invites", owner, p_room_id=room_id, p_count=49)
            assert len(invites) == len(set(invites)) == 49
            assert rpc("issue_invites", owner, p_room_id=room_id, p_count=1) is None

            def enroll(item):
                index, invitation = item
                session, actor = signup()
                assert enter(session, f"Student {index}", room, invitation)["ok"]
                assert rpc("set_ready", session, p_room_id=room_id, p_ready=True)
                return session, actor

            students = list(pool.map(enroll, enumerate(invites, 1)))
            assert len({owner_id, *(actor for _, actor in students)}) == 50
            classroom = perf_counter() - started
            extra, _ = signup()
            assert rpc("issue_invites", students[0][0], p_room_id=room_id, p_count=1) is None
            replacement = rpc("issue_invites", owner, p_room_id=room_id, p_count=1)[0]
            assert enter(extra, "Extra", room, replacement)["ok"] is False
            assert rpc("start_room", owner, p_room_id=room_id)
            sessions = [owner, *(session for session, _ in students)]
            print(f"PASS: 50 Auth users joined from one source in {classroom:.2f}s; 51st rejected.", flush=True)

            def poll(sample):
                index, session = sample
                t0 = perf_counter()
                roster = call(
                    f"/rest/v1/math24_room_members?select=nickname,is_ready&room_id=eq.{room_id}", session,
                )
                snapshot = rpc("match_snapshot", session, p_room_id=room_id)
                assert len(roster) == 50
                if index == 0:
                    assert len(snapshot["ranking"]) == 49 and "cards" not in snapshot["state"]
                else:
                    assert snapshot["ranking"] is None and len(snapshot["state"]["cards"]) == 4
                response_size = sum(len(json.dumps(item).encode()) for item in (roster, snapshot))
                return (perf_counter() - t0) * 1000, response_size

            samples = []
            for _ in range(3):
                samples.extend(pool.map(poll, enumerate(sessions)))
            times, sizes = zip(*samples)
            print(f"PASS: 150 paired polls (300 HTTP requests), 12 workers; "
                  f"p50 {median(times):.0f} ms, p95 {quantiles(times, n=20)[18]:.0f} ms, "
                  f"median JSON {median(sizes):.0f} bytes per pair.", flush=True)
        finally:
            assert rpc("leave_room", owner, p_room_id=room_id)


if __name__ == "__main__":
    main()
