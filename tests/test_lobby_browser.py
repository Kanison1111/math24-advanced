import os
import tempfile
import threading
import unittest

from playwright.sync_api import expect, sync_playwright

from sandbox.lobby import server_for


class LobbyBrowserTests(unittest.TestCase):
    def test_two_contexts_resume_and_share_authoritative_lobby(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        server = server_for(folder.name)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        playwright = sync_playwright().start()
        self.addCleanup(playwright.stop)
        browser = playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        self.addCleanup(browser.close)
        host_context = browser.new_context(viewport={"width": 1280, "height": 900})
        guest_context = browser.new_context(viewport={"width": 360, "height": 800})
        self.addCleanup(host_context.close)
        self.addCleanup(guest_context.close)
        host, guest = host_context.new_page(), guest_context.new_page()
        base = "http://" + server.host_header
        for page in (host, guest):
            page.goto(base)
        host.locator("#create-form [name=name]").fill("Math 24 ทดสอบ")
        host.locator("#create-form [name=nickname]").fill("เจ้า")
        host.locator("#create-form [name=ranking]").select_option("final")
        host.locator("#create").click()
        expect(host.locator("#lobby-title")).to_have_text("Math 24 ทดสอบ")
        code = host.locator("#lobby-code").inner_text()

        guest.locator("#join-tab").focus()
        guest.keyboard.press("Enter")
        expect(guest.locator("#join-title")).to_be_focused()
        guest.locator("#join-form [name=nickname]").fill("ผู้เล่น")
        guest.locator("#join-form [name=code]").fill(code)
        guest.locator("#join").click()
        expect(guest.locator("#lobby-title")).to_have_text("Math 24 ทดสอบ")
        expect(host.locator("#members")).to_contain_text("ผู้เล่น")
        expect(host.locator("#start")).to_be_disabled()
        expect(guest.locator("#start")).to_be_hidden()

        guest_context.set_offline(True)
        host.locator("#ready").click()
        expect(guest.locator("#status")).to_contain_text("การเชื่อมต่อขัดข้อง")
        expect(guest.locator("#ready")).to_be_disabled()
        guest_context.set_offline(False)
        member = guest.locator("#members li").filter(has_text="เจ้า · เจ้าของห้อง")
        expect(member.locator(".readiness")).to_have_attribute("data-state", "ready")
        expect(member.locator(".readiness")).to_contain_text("พร้อม")
        guest.reload()
        expect(guest.locator("#lobby-code")).to_have_text(code)
        expect(guest.locator("#members")).to_contain_text("ผู้เล่น · คุณ")
        guest.locator("#ready").click()
        expect(host.locator("#start")).to_be_enabled()
        host.locator("#start").click()
        expect(guest.locator("#phase")).to_have_text("กำลังแข่งขันรอบทดสอบ")
        expect(guest.locator("#results-status")).to_contain_text("ซ่อนคะแนน")
        host.locator("#finish").click()
        expect(guest.locator("#phase")).to_have_text("จบรอบทดสอบแล้ว")

        for page in (host, guest):
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        guest.locator("#leave").click()
        expect(guest.locator("#cancel-leave")).to_be_focused()
        guest.keyboard.press("Escape")
        expect(guest.locator("#leave-dialog")).to_be_hidden()
        expect(guest.locator("#leave")).to_be_focused()
        guest.locator("#leave").click()
        guest.locator("#confirm-leave").click()
        expect(guest.locator("#lobby")).to_be_hidden()
        expect(host.locator("#members")).not_to_contain_text("ผู้เล่น")
