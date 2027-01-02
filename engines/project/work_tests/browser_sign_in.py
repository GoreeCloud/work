# SPDX-License-Identifier: AGPL-3.0-only
"""Drives one browser for test_sign_in_browser.py. Reads the synthetic account from standard input."""
import json
import os
import sys

from playwright.sync_api import expect, sync_playwright

WORK, IDENTITY = "https://127.0.0.1:18444", "https://localhost:18443"
PAGE = WORK + "/fixture/v1/sign-in/"
YOURS = WORK + "/fixture/v1/your-work/"
GUIDE = YOURS.replace("your-work", "guide")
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
        """A first visit ends on the setup guide. The account page is always there."""
        self.page.wait_for_url(GUIDE)
        self.heading("Welcome to Work, Sam")
        self.page.goto(PAGE)
        self.heading("You’re signed in")

    def guide(self):
        """The setup guide with the keyboard, as far as a first project with two things to do."""
        page = self.page
        page.wait_for_url(GUIDE)
        self.heading("Welcome to Work, Sam")
        self.button("Set up your first project").press("Enter")
        self.heading("What are you working on?")
        page.get_by_label("Project name").fill("Website relaunch")
        expect(page.get_by_label("Short name")).to_have_value("WEBS")
        page.get_by_label("Short name").fill("web")
        page.get_by_label("Short name").press("Enter")
        self.heading("How does work move?")
        page.reload()
        self.heading("How does work move?")
        grips = page.locator(".steps .grip")  # Carry "In review" above "In progress", and back again.
        for start, end, names in ((3, 2, ["In review", "In progress"]), (3, 2, ["In progress", "In review"])):
            one, two = grips.nth(start).bounding_box(), grips.nth(end).bounding_box()
            page.mouse.move(one["x"] + 20, one["y"] + 20)
            page.mouse.down()
            page.mouse.move(two["x"] + 20, two["y"] + 4, steps=6)
            with page.expect_navigation():  # The new order is saved, and the page comes back with it.
                page.mouse.up()
            expect(page.locator(".steps b").nth(2)).to_have_text(names[0])
            expect(page.locator(".steps b").nth(3)).to_have_text(names[1])
        self.button("Looks right").click()
        self.heading("What comes first?")
        for at, title in enumerate(("Agree on the new menu", "Draw the home page"), 1):
            page.get_by_label("Next item").fill(title)
            page.keyboard.press("Enter")
            expect(page.locator(".g-things li")).to_have_count(at)
        self.shot("guide-things")
        self.button("Open my project").click()
        self.heading("Website relaunch")

    def first_tip(self):
        """A tip stays clear of its control, a tap beside it only puts it away, and using the control counts as seen."""
        page, tip, here = self.page, self.page.locator("#tip"), self.page.url
        expect(tip).to_contain_text("Something to do?")
        page.wait_for_timeout(600)  # It has slid in.
        ring, card, add = page.locator(".spot").bounding_box(), tip.bounding_box(), page.locator(".dock .add").bounding_box()
        assert ring["x"] <= add["x"] and ring["y"] <= add["y"] and ring["x"] + ring["width"] >= add["x"] + add["width"], "the ring is not around the button"
        assert card["y"] + card["height"] <= ring["y"] and card["x"] >= 0 and card["y"] >= 0, "the tip covers its own control"
        self.shot("tip")
        page.locator(".dock li a").first.click()
        expect(tip).to_have_count(0)
        assert page.url == here, "a tap beside the tip opened something"
        page.reload()
        page.locator(".dock .add").click()
        expect(tip).to_have_count(0)
        page.wait_for_timeout(500)
        expect(page.locator("#add .title")).to_be_focused()
        page.reload()
        expect(tip).to_contain_text("Done? Tick it.")
        page.keyboard.press("Escape")
        expect(tip).to_have_count(0)

    def add(self, title):
        page = self.page
        # The phone flow uses the bottom dock, not its desktop-only counterpart.
        add = page.get_by_role("navigation", name="Main, at the bottom").get_by_role("link", name="New item", exact=True)
        expect(page.locator(".list .add.wide")).to_be_hidden()
        expect(add).to_be_visible()
        add.click()
        expect(page.locator("#add .title")).to_be_focused()
        page.keyboard.type(title)
        page.locator("#add").get_by_role("button", name="Add item").click()
        expect(page.get_by_role("button", name=f"Finish: {title}")).to_be_visible()

    def screens(self):
        """A day in Work: a first project, two items of one's own, a comment, the board, and a lost connection."""
        page = self.page
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(PAGE)
        self.button("Sign in with Identity").click()
        self.password()
        self.guide()
        self.first_tip()
        page.get_by_role("button", name="Finish: Agree on the new menu").click()
        expect(page.get_by_role("button", name="Open again: Agree on the new menu")).to_be_visible()
        page.get_by_role("link", name="Board", exact=True).click()
        expect(page.locator(".board-nav [aria-current]")).to_have_count(1)
        page.locator(".board-nav a", has_text="Done").click()
        expect(page.get_by_role("link", name="Agree on the new menu")).to_be_in_viewport()
        self.shot("board")
        size = page.evaluate("[document.documentElement.scrollWidth, innerWidth]")
        assert size[0] <= size[1], "the board makes the whole page wider than the screen"
        page.set_viewport_size({"width": 1280, "height": 800})  # On a computer, a mouse carries an item to another step.
        page.reload()
        one, two = page.locator(".slips li", has_text="Draw the home page").bounding_box(), page.locator(".lane", has_text="In progress").bounding_box()
        page.mouse.move(one["x"] + 30, one["y"] + 20)
        page.mouse.down()
        page.mouse.move(two["x"] + 60, two["y"] + 120, steps=8)
        self.shot("carrying")
        with page.expect_response(lambda reply: reply.request.method == "POST" and "/state/" in reply.url):
            page.mouse.up()
        expect(page.locator(".lane", has_text="In progress").get_by_role("link", name="Draw the home page")).to_be_visible()
        page.reload()
        expect(page.locator(".lane", has_text="In progress").get_by_role("link", name="Draw the home page")).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(YOURS)
        page.keyboard.press("Escape")  # A tip is open.
        page.get_by_role("button", name="Finish: Draw the home page").click()
        expect(page.get_by_text("Nothing waits for you")).to_be_visible()
        for title in ("Water the plants", "Buy candles"):
            self.add(title)
            page.keyboard.press("Escape")  # Should a tip be open.
        page.get_by_role("button", name="Finish: Water the plants").click()
        expect(page.get_by_role("link", name="Water the plants")).to_have_count(0)
        page.get_by_role("button", name="Finish: Buy candles").click()
        expect(page.get_by_text("Nothing waits for you")).to_be_visible()
        self.shot("all-done")
        page.get_by_role("link", name="Projects").click()
        page.get_by_role("link", name="Website relaunch").click()
        page.get_by_role("link", name="List", exact=True).click()
        page.get_by_role("button", name="Open again: Buy candles").click()
        page.get_by_role("link", name="Buy candles").click()
        page.locator(".props summary", has_text="Priority").click()
        page.get_by_role("button", name="High", exact=True).click()
        expect(page.locator(".props .gold")).to_have_text("High")
        page.get_by_label("Comment", exact=True).fill("The long ones")
        page.keyboard.press("Control+Enter")
        expect(page.locator(".said")).to_contain_text("The long ones")
        self.shot("item")
        page.locator(".task-top .back").click()
        expect(page.get_by_text("High priority")).to_have_count(1)
        page.goto(YOURS)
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
        page.goto(YOURS)
        self.heading("You’re offline")
        assert "Buy candles" not in page.content(), "a private task was kept on the device"
        self.shot("offline")
        # The device says it is connected, but the first try still fails, as on a phone that has just found its network.
        self.context.route("**/worker.js", lambda route: route.abort(), times=1)
        self.context.set_offline(False)  # The offline page keeps asking and opens the page again by itself.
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
