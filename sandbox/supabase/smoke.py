"""Run with python -m sandbox.supabase.smoke against the dedicated Local Supabase."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import threading

from playwright.sync_api import expect, sync_playwright

from sandbox.supabase.preview import config_for, server_for, verify_local_mapping
from scripts.security.local_db import LocalDB


@contextmanager
def preview(config):
    with server_for(config, 0) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield "http://" + server.host_header
        finally:
            server.shutdown()
            thread.join()


def participant(browser, url, width):
    context = browser.new_context(viewport={"width": width, "height": 900})
    page = context.new_page()
    page.goto(url)
    expect(page.locator("#create")).to_be_enabled()
    return context, page


def create_room(page, role, **settings):
    page.locator("#create-form [name=name]").fill("Math 24 Local")
    if page.locator("#create-form [name=hostRole]").is_visible():
        page.locator("#create-form [name=hostRole]").select_option(role)
    for name, value in settings.items():
        page.locator(f'#create-form [name={name}]').select_option(value)
    page.locator("#create").click()
    expect(page.locator("#lobby-title")).to_have_text("Math 24 Local")
    return page.locator("#lobby-code").inner_text()


def join_room(page, code, name, invite=None):
    page.locator("#join-tab").click()
    page.locator("#join-form [name=nickname]").fill(name)
    page.locator("#join-form [name=code]").fill(code)
    if invite:
        page.locator("#join-form [name=invite]").fill(invite)
    page.locator("#join").click()
    expect(page.locator("#lobby-code")).to_have_text(code)


def identity(page):
    return page.evaluate("""async () => {
        const config = globalThis.math24SupabaseConfig;
        const client = globalThis.supabase.createClient(config.url, config.key);
        const {data, error} = await client.auth.getUser();
        if (error || !data.user?.is_anonymous) throw new Error('Missing anonymous user');
        return data.user.id;
    }""")


def test_outsider(context, url, code):
    page = context.new_page()
    page.goto(url)
    expect(page.locator("#create")).to_be_enabled()
    scoped = page.evaluate('''async code => {
        const config = globalThis.math24SupabaseConfig;
        const client = globalThis.supabase.createClient(config.url, config.key);
        const signup = await client.auth.signInAnonymously();
        if (signup.error) throw new Error('Outsider login failed');
        const {data, error} = await client.from('math24_rooms').select('id').eq('code', code);
        return !error && Array.isArray(data) && !data.length;
    }''', code)
    assert scoped, "A third authenticated browser could see the room before joining"


def close_room(owner, guest):
    owner.locator("#leave").click()
    owner.locator("#confirm-leave").click()
    expect(owner.locator("#lobby")).to_be_hidden()
    expect(guest.locator("#lobby")).to_be_hidden(timeout=10_000)


def player_case(browser, url):
    host_context, host = participant(browser, url, 1280)
    guest_context, guest = participant(browser, url, 360)
    outsider = browser.new_context()
    try:
        code = create_room(host, "player")
        test_outsider(outsider, url, code)
        join_room(guest, code, "ผู้เล่นที่สอง")
        expect(host.locator("#members")).to_contain_text("ผู้เล่นที่สอง", timeout=10_000)
        expect(host.locator("#start")).to_be_disabled()
        expect(guest.locator("#start")).to_be_hidden()
        guest_id = identity(guest)
        assert identity(host) != guest_id
        guest_context.set_offline(True)
        expect(guest.locator("#ready")).to_be_disabled(timeout=12_000)
        guest_context.set_offline(False)
        expect(guest.locator("#ready")).to_be_enabled(timeout=12_000)
        guest.reload()
        expect(guest.locator("#lobby-code")).to_have_text(code)
        assert identity(guest) == guest_id
        guest.locator("#ready").click()
        expect(guest.locator("#ready")).to_have_text("ยกเลิกพร้อม")
        if host.locator("#ready").is_visible():
            expect(host.locator("#start")).to_be_disabled()
            host.locator("#ready").click()
        expect(host.locator("#start")).to_be_enabled(timeout=10_000)
        host.locator("#start").click()
        expect(guest.locator("#phase")).to_contain_text("กำลังแข่งขัน", timeout=10_000)
        close_room(host, guest)
    finally:
        host_context.close()
        guest_context.close()
        outsider.close()


def observer_case(browser, url):
    host_context, host = participant(browser, url, 1280)
    first_context, first = participant(browser, url, 360)
    second_context, second = participant(browser, url, 360)
    try:
        code = create_room(host, "observer")
        expect(host.locator("#members")).to_contain_text("ผู้ดูการแข่งขัน")
        expect(host.locator("#ready")).to_be_hidden()
        join_room(first, code, "ผู้เล่นที่หนึ่ง")
        first.locator("#ready").click()
        expect(first.locator("#ready")).to_have_text("ยกเลิกพร้อม")
        expect(host.locator("#members")).to_contain_text("ผู้เล่นที่หนึ่ง", timeout=10_000)
        expect(host.locator("#start")).to_be_disabled()
        join_room(second, code, "ผู้เล่นที่สอง")
        second.locator("#ready").click()
        expect(host.locator("#start")).to_be_enabled(timeout=10_000)
        host.locator("#start").click()
        for page in (first, second):
            expect(page.locator("#phase")).to_contain_text("กำลังแข่งขัน", timeout=10_000)
        close_room(host, first)
        expect(second.locator("#lobby")).to_be_hidden(timeout=10_000)
    finally:
        host_context.close()
        first_context.close()
        second_context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mapping", type=Path, required=True)
    args = parser.parse_args()
    mapping = json.loads(args.mapping.read_text())
    config = config_for(
        os.environ.get("MATH24_LOCAL_SUPABASE_URL", "http://127.0.0.1:54321"),
        os.environ.get("MATH24_LOCAL_SUPABASE_PUBLISHABLE_KEY", ""),
        mapping,
    )
    verify_local_mapping(LocalDB(), config, mapping["baseline_sha256"])
    with preview(config) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        player_case(browser, url)
        print("PASS: two Local Supabase participants and one scoped outsider; create, join, ready, reconnect, reload, start, close.")
        if "hostRole" in config["fields"]["rooms"]:
            observer_case(browser, url)
            print("PASS: observer and two competitors; only competitors set ready and gate start.")


if __name__ == "__main__":
    main()
