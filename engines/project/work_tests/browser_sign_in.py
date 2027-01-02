# SPDX-License-Identifier: AGPL-3.0-only
"""Drives one browser for test_sign_in_browser.py. Reads the synthetic account from standard input."""
import json
import os
import sys

from playwright.sync_api import expect, sync_playwright

WORK, IDENTITY = "https://127.0.0.1:18444", "https://localhost:18443"
PAGE = WORK + "/fixture/v1/sign-in/"
TODAY = WORK + "/fixture/v1/today/"
ENGINE = os.environ.get("WORK_BROWSER", "chromium")
SHOTS = os.environ.get("WORK_BROWSER_SHOTS")


class Run:
    def __init__(self, browser, account):
        self.account, self.browser, self.problems = account, browser, []
        # Firefox and WebKit cannot pin a key. They may only reach the two loopback servers.
        self.context = browser.new_context(ignore_https_errors=ENGINE != "chromium", locale="en-US")
        self.context.route("**/*", lambda route: route.continue_() if route.request.url.startswith((WORK + "/", IDENTITY + "/"))
                           else route.abort())
        self.page = self.context.new_page()
        self.page.on("console", lambda m: self.problems.append(m.text)
                     if m.type == "error" and self.page.url.startswith(WORK) and "favicon" not in m.location.get("url", "") else None)
        self.page.on("pageerror", lambda error: self.problems.append(str(error)))

    def shot(self, name):
        if SHOTS:
            self.page.screenshot(path=f"{SHOTS}/{ENGINE}-{name}.png", full_page=True)

    def heading(self, text):
        expect(self.page.get_by_role("heading", level=1)).to_have_text(text)

    def button(self, name):
        return self.page.get_by_role("button", name=name, exact=True)

    def password(self):
        self.page.wait_for_url(IDENTITY + "/**")
        name = self.page.locator("#username")
        if name.count() and name.is_editable():
            name.fill(self.account["email"])
        self.page.locator("#password").fill(self.account["password"])
        self.page.locator("#kc-login").click()

    def no_access(self):
        self.page.goto(PAGE)
        self.button("Sign in with Identity").click()
        self.password()
        self.page.wait_for_url(PAGE + "?notice=not_admitted")
        expect(self.page.get_by_role("alert")).to_contain_text("You don’t have access to Work yet")
        self.shot("no-access")
        self.button("Use a different account").click()
        self.page.wait_for_url(IDENTITY + "/**")
        expect(self.page.locator("#password")).to_be_visible()

    def sign_in(self):
        self.page.goto(PAGE)
        self.page.keyboard.press("Tab")
        if ENGINE != "webkit":  # WebKit on Linux keeps Tab off buttons by default.
            expect(self.button("Sign in with Identity")).to_be_focused()
        self.button("Sign in with Identity").press("Enter")
        self.password()
        self.arrive()
        expect(self.page.get_by_role("main")).to_contain_text("Sam Example")
        self.shot("signed-in")
        cookie = next(c for c in self.context.cookies(WORK) if c["name"] not in ("csrftoken",))
        assert cookie["secure"] and cookie["httpOnly"] and cookie["sameSite"] == "Lax", "session cookie is not protected"
        self.button("Sign out of Work").click()
        self.page.wait_for_url(PAGE + "?notice=signed_out")
        self.heading("You’re signed out")
        expect(self.page.get_by_role("status")).to_contain_text("still be signed in to Identity")
        self.shot("signed-out")
        # Identity still remembers this browser, so returning needs no password.
        self.button("Sign in with Identity").click()
        self.arrive()
        self.button("Sign out of Work").click()
        self.button("Use a different account").click()
        self.password()
        self.arrive()

    def arrive(self):
        """Signing in ends on Today; the account page is one press away."""
        self.page.wait_for_url(TODAY)
        self.heading("Today")
        self.page.get_by_role("link", name="Your account").first.click()
        self.page.wait_for_url(PAGE)
        self.heading("You’re signed in")

    def add(self, title):
        page = self.page
        # The phone flow uses the bottom dock, not its desktop-only counterpart.\n        add = page.get_by_role("navigation", name="Main, at the bottom").get_by_role("link", name="Add a task", exact=True)\n        expect(page.locator(".top-line .add.wide")).to_be_hidden()\n        expect(add).to_be_visible()\n        add.click()
        expect(page.locator("#new-title")).to_be_focused()
        page.keyboard.type(title)
        page.keyboard.press("Enter")
        expect(page.get_by_role("button", name=f"Finish: {title}")).to_be_visible()

    def screens(self):
        """A day in Work: add two tasks, finish both, open one again, and lose the connection."""
        page = self.page
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(PAGE)
        self.button("Sign in with Identity").click()
        self.password()
        page.wait_for_url(TODAY)
        expect(page.get_by_text("Nothing planned for today")).to_be_visible()
        self.add("Water the plants")
        self.add("Buy candles")
        for done, title in ((1, "Water the plants"), (2, "Buy candles")):
            page.get_by_role("button", name=f"Finish: {title}").click()
            expect(page.locator(".bar b")).to_have_text(f"{done} of 2")
        expect(page.get_by_text("That was everything")).to_be_visible()
        expect(page.locator(".fly")).to_have_count(0)
        self.shot("all-done")
        page.get_by_role("button", name="Open again: Buy candles").click()
        expect(page.locator(".bar b")).to_have_text("1 of 2")
        page.get_by_role("link", name="Buy candles").click()
        page.get_by_label("Priority").locator("visible=true").first.select_option("high")
        expect(page.locator(".facts")).to_be_visible()
        page.get_by_role("link", name="Back to the list").click()
        expect(page.get_by_text("High priority")).to_have_count(1)
        if ENGINE != "chromium":
            return  # Only Chromium can trust this run's throwaway certificate, which a service worker needs.
        page.evaluate("navigator.serviceWorker.ready.then(() => new Promise((done) => setTimeout(done, 500)))")
        page.reload()
        assert page.evaluate("navigator.serviceWorker.controller !== null"), "the app does not control its own pages"
        self.context.unroute_all()  # Requests the app answers itself never leave the browser.
        self.context.set_offline(True)
        expect(page.locator("#offline")).to_be_visible()
        page.get_by_role("button", name="Finish: Buy candles").click()
        expect(page.get_by_role("button", name="Finish: Buy candles")).to_be_visible()
        page.goto(TODAY)
        self.heading("You’re offline")
        assert "Buy candles" not in page.content(), "a private task was kept on the device"
        self.shot("offline")
        self.context.set_offline(False)  # The offline page notices and opens Today again by itself.
        expect(page.get_by_role("button", name="Finish: Buy candles")).to_be_visible()
        self.problems = [text for text in self.problems if "ERR_INTERNET_DISCONNECTED" not in text and "ERR_FAILED" not in text]

    def layout(self):
        for scheme in ("light", "dark"):
            self.page.emulate_media(color_scheme=scheme, reduced_motion="reduce")
            for width, height in ((320, 640), (390, 844), (844, 390), (1280, 800), (1920, 1080)):
                self.page.set_viewport_size({"width": width, "height": height})
                self.page.goto(PAGE + "?notice=not_admitted")
                self.heading("Sign in to Work")
                assert self.page.evaluate("document.fonts.ready.then(() => document.fonts.check('17px \"Work Inter\"'))"), "font"
                assert self.page.get_by_role("main").locator("img").evaluate("i => i.complete && i.naturalWidth > 0"), "icon"
                art = self.page.locator(".work-art").bounding_box()
                assert art["width"] >= 300 and art["height"] >= 200, f"artwork at {width}px: {art}"
                size = self.page.evaluate("[document.documentElement.scrollWidth, innerWidth]")
                assert size[0] <= size[1], f"page is wider than a {width}px screen"
                for name in ("Sign in with Identity", "Use a different account"):
                    box = self.button(name).bounding_box()
                    assert box["height"] >= 44 and box["x"] >= 0 and box["x"] + box["width"] <= width, f"{name} at {width}px"
                self.shot(f"{scheme}-{width}")
            background = self.page.evaluate("getComputedStyle(document.body).backgroundColor")
            assert background == {"light": "rgb(255, 255, 255)", "dark": "rgb(11, 20, 28)"}[scheme], background


def main(steps):
    account = json.load(sys.stdin)
    with sync_playwright() as playwright:
        # Trust exactly this run's throwaway key, instead of turning certificate checks off.
        options = {"args": ["--ignore-certificate-errors-spki-list=" + account["pin"]]} if ENGINE == "chromium" else {}
        if os.environ.get("WORK_BROWSER_PATH"):
            options["executable_path"] = os.environ["WORK_BROWSER_PATH"]
        elif ENGINE == "chromium":
            options["channel"] = "chrome"
        browser = getattr(playwright, ENGINE).launch(**options)
        try:
            for step in steps:
                run = Run(browser, account)
                try:
                    getattr(run, step.replace("-", "_"))()
                except Exception:
                    print("stopped at", run.page.url.split("?")[0], "|", run.page.locator("body").inner_text(timeout=2000)[:600])
                    raise
                assert not run.problems, run.problems
                run.context.close()
        finally:
            browser.close()


if __name__ == "__main__":
    main(sys.argv[1:])
