"""Run end-to-end match checks through the real, isolated Supabase and match service."""

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import subprocess

from playwright.sync_api import expect, sync_playwright

from sandbox.supabase.preview import config_for, verify_local_mapping
from sandbox.supabase.smoke import create_room, join_room, participant, preview
from scripts.security.local_db import LocalDB, STAGING_PROJECT, literal


def solve(cards):
    return subprocess.check_output(
        ["node", "-e", """
const {findBasicSolution, findAdvancedSolution} = require('./math24-rules');
const cards = JSON.parse(process.argv[1]);
const answer = findBasicSolution(cards) ||
  ['!', '√', '^', 'log'].map(op => findAdvancedSolution(cards, op)).find(Boolean);
if (!answer) process.exit(1);
process.stdout.write(answer);
""", json.dumps(cards)], text=True,
    )


def browser_request(page, code, action, extra=None):
    return page.evaluate("""async ({code, action, extra}) => {
        const config = globalThis.math24SupabaseConfig;
        const client = globalThis.supabase.createClient(config.url, config.key);
        const {data: auth} = await client.auth.getSession();
        const {data: room} = await client.from('math24_rooms').select('id').eq('code', code).single();
        if (action === 'id') return room.id;
        if (action === 'end') {
            const {data} = await client.rpc('math24_finish_room', {p_room_id: room.id});
            return data;
        }
        if (action === 'direct') {
            const response = await client.rpc('math24_match_apply', {
                p_room_id: room.id, p_actor: auth.session.user.id, p_revision: 0, p_action: 'correct',
            });
            return {status: response.status, denied: Boolean(response.error)};
        }
        const response = await fetch(config.matchUrl + '/match', {
            method: 'POST',
            headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + auth.session.access_token},
            body: JSON.stringify({room: room?.id, action, ...extra}),
        });
        return await response.json();
    }""", {"code": code, "action": action, "extra": extra or {}})


def begin(player, others):
    for page in (player, *others):
        if page.locator("#ready").is_visible():
            page.locator("#ready").click()
            expect(page.locator("#ready")).to_have_text("ยกเลิกพร้อม")
    expect(player.locator("#start")).to_be_enabled(timeout=10_000)
    player.locator("#start").click()
    for page in others:
        expect(page.locator("#answer-form")).to_be_visible(timeout=10_000)


def answer(page, code, state):
    solution = solve(state["cards"])
    page.locator("#match-expression").fill(solution)
    page.locator("#submit-answer").click()
    expect(page.locator("#match-feedback")).to_contain_text("ถูกต้อง")
    return solution


def skip_to_end(page):
    for _ in range(5):
        if page.locator("#match-skip").is_visible():
            current = page.locator("#match-details").inner_text()
            page.locator("#match-skip").click()
            expect(page.locator("#leave-dialog")).to_be_visible()
            page.locator("#confirm-leave").click()
            expect(page.locator("#match-details")).not_to_have_text(current)


def live_round(browser, url):
    host_context, host = participant(browser, url, 1280)
    guest_context, guest = participant(browser, url, 360)
    try:
        code = create_room(host, "player", count="5")
        join_room(guest, code, "ผู้เล่นสด")
        begin(host, [guest])
        first = browser_request(host, code, "view")["state"]
        assert first["cards"] == browser_request(guest, code, "view")["state"]["cards"]
        assert browser_request(guest, code, "direct")["denied"]

        # A duplicate of the same revision cannot charge another hint or earn points.
        host.locator("#match-hint").click()
        expect(host.locator("#hint-text")).not_to_be_empty()
        after_hint = browser_request(host, code, "view")["state"]
        repeated = browser_request(host, code, "hint", {"revision": first["revision"]})
        assert repeated["outcome"] == "stale" and repeated["state"]["hintsUsed"] == 1

        solution = answer(host, code, after_hint)
        after = browser_request(host, code, "view")["state"]
        assert after["score"] == 15 and after["position"] == 2
        replay = browser_request(host, code, "answer", {"revision": after_hint["revision"], "expression": solution})
        assert replay["outcome"] == "stale" and replay["state"]["score"] == 15

        expect(guest.locator("#results")).to_contain_text("15 คะแนน", timeout=10_000)
        host.reload()
        expect(host.locator("#match-details")).to_have_text("ข้อ 2 จาก 5")
        skip_to_end(host)
        expect(host.locator("#match-details")).to_have_text("คุณเล่นครบแล้ว รอผู้เล่นที่เหลือ")
        skip_to_end(guest)
        expect(guest.locator("#results-status")).to_have_text("สรุปผลการแข่งขัน")
        expect(host.locator("#results-status")).to_have_text("สรุปผลการแข่งขัน", timeout=10_000)
        assert guest.evaluate("document.documentElement.scrollWidth <= innerWidth")
        room_id = browser_request(guest, code, "id")
        guest.locator("#leave").click()
        guest.locator("#confirm-leave").click()
        expect(guest.locator("#lobby")).to_be_hidden()
        revoked = browser_request(guest, code, "view", {"room": room_id})
        assert revoked["error"] == "room_unavailable"
    finally:
        host_context.close()
        guest_context.close()


def final_round(browser, url, db):
    host_context, host = participant(browser, url, 1280)
    participants = [participant(browser, url, 360) for _ in range(4)]
    players = [page for _, page in participants]
    try:
        code = create_room(host, "observer", count="5", ranking="final", mode="advanced")
        for index, page in enumerate(players[:3], 1):
            join_room(page, code, "ผู้เล่น " + str(index))
        fourth = players[3]
        fourth.locator("#join-tab").click()
        fourth.locator("#join-form [name=nickname]").fill("ผู้เล่น 4")
        fourth.locator("#join-form [name=code]").fill(code)
        fourth.locator("#join").click()
        expect(fourth.locator("#error")).to_contain_text("คำเชิญใช้ครั้งเดียว")
        if host.locator("#invite-batch-form").is_visible():
            host.locator("#invite-count").fill("2")
            host.locator("#issue-batch").click()
            expect(host.locator("#invite-links")).not_to_have_value("")
            links = host.locator("#invite-links").input_value().splitlines()
            assert len(links) == len(set(links)) == 2
            fourth.goto(links[0])
            expect(fourth.locator("#join-form [name=code]")).to_have_value(code)
            expect(fourth.locator("#join-form [name=invite]")).to_have_value(re.compile(r"^[0-9a-f]{32}$"))
            assert not fourth.evaluate("location.hash")
            fourth.locator("#join-form [name=nickname]").fill("ผู้เล่น 4")
        else:
            host.locator("#issue-invite").click()
            expect(host.locator("#issued-invite")).to_have_value(re.compile(r"^[0-9a-f]{32}$"))
            invite = host.locator("#issued-invite").input_value()
            fourth.locator("#join-form [name=invite]").fill(invite)
        fourth.locator("#join").click()
        expect(fourth.locator("#lobby-code")).to_have_text(code)

        begin(host, players)
        expect(host.locator("#answer-form")).to_be_hidden()
        first = players[0]
        assert browser_request(first, code, "end") is False
        state = browser_request(first, code, "view")["state"]
        answer(first, code, state)
        expect(host.locator("#results")).to_contain_text("20 คะแนน", timeout=10_000)
        expect(host.locator("#results")).not_to_contain_text("เจ้าของห้อง")
        expect(fourth.locator("#results")).to_be_hidden()
        expect(fourth.locator("#results-status")).to_contain_text("ซ่อนคะแนน")

        # Advance the disposable database fixture past the deadline without a
        # minute-long sleep. The result and late answer still go through real APIs.
        db.execute("UPDATE public.math24_rooms SET started_at=now()-interval '2 hours' WHERE code="
                   + literal(code))
        too_late = browser_request(fourth, code, "answer", {"revision": 0, "expression": "1+2+3+4"})
        assert too_late["state"]["phase"] == "finished" and too_late["state"]["score"] == 0
        expect(fourth.locator("#results-status")).to_have_text("สรุปผลการแข่งขัน", timeout=10_000)
        expect(fourth.locator("#results")).to_contain_text("20 คะแนน")
    finally:
        host_context.close()
        for context, _ in participants:
            context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--hosted-loopback", action="store_true",
                        help="Use the match service itself as the browser site")
    parser.add_argument("--https-site", help="Run against an HTTPS loopback reverse proxy")
    parser.add_argument("--certificate-spki", help="Base64 SPKI digest of the local test certificate")
    parser.add_argument("--staging-bootstrap", action="store_true",
                        help="Verify the standalone install in the dedicated fresh Local Supabase project")
    args = parser.parse_args()
    if args.https_site and not re.fullmatch(r"https://127\.0\.0\.1:[0-9]{1,5}", args.https_site):
        parser.error("--https-site accepts only an HTTPS loopback origin")
    if args.certificate_spki and not args.https_site:
        parser.error("--certificate-spki requires the HTTPS loopback fixture")
    mapping = json.loads(args.mapping.read_text())
    config = config_for(
        os.environ.get("MATH24_LOCAL_SUPABASE_URL", "http://127.0.0.1:54321"),
        os.environ["MATH24_LOCAL_SUPABASE_PUBLISHABLE_KEY"],
        mapping,
        match_url=os.environ.get("MATH24_LOCAL_MATCH_URL", "http://127.0.0.1:8767"),
    )
    db = LocalDB(STAGING_PROJECT) if args.staging_bootstrap else LocalDB()
    if args.staging_bootstrap:
        db.verify_staging_install()
    else:
        verify_local_mapping(db, config, mapping["baseline_sha256"])
    target = args.https_site or (config["matchUrl"] if args.hosted_loopback else None)
    site = nullcontext(target) if target else preview(config)
    browser_args = (
        ["--ignore-certificate-errors-spki-list=" + args.certificate_spki] if args.certificate_spki else []
    )
    with site as url, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"), args=browser_args)
        live_round(browser, url)
        print("PASS: player host, real Live scoring and hints, replay/privileged RPC rejection, all players finish.", flush=True)
        final_round(browser, url, db)
        print("PASS: observer, four competitors on one IP, invite, Final visibility, deadline and late answer.", flush=True)


if __name__ == "__main__":
    main()
