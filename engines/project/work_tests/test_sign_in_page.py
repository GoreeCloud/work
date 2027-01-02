# SPDX-License-Identifier: AGPL-3.0-only
"""The sign-in page and what a person's browser gets instead of JSON."""
import hashlib
import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from plane.db.models import User
from work_tests.test_identity_sign_in import HOME, ISSUER, Browser, account, provider  # noqa: F401
from work_web import pages

pytestmark = pytest.mark.django_db
PAGE = "/fixture/v1/sign-in/"
HTML = "text/html,application/xhtml+xml,*/*;q=0.8"


class Person(Browser):
    """Asks for pages the way a browser does and submits the forms it is given."""

    def visit(self, path=PAGE, **data):
        response = self.client.get(path, data, secure=True, HTTP_ACCEPT=HTML)
        return response, BeautifulSoup(response.content, "html.parser")

    def press(self, page, label, **changes):
        form = next(form for form in page.find_all("form") if form.button.get_text() == label)
        fields = {field["name"]: field.get("value", "") for field in form.find_all("input")}
        return self.client.post(form["action"], {**fields, **changes}, secure=True, HTTP_ACCEPT=HTML,
                                HTTP_REFERER="https://testserver" + PAGE)


def words(page):
    return " ".join(page.main.get_text(" ").split())


def buttons(page):
    return [button.get_text() for button in page.find_all("button")]


def test_page_is_plain_and_locked_down(provider):  # noqa: F811
    response, page = Person().visit()
    assert response.status_code == 200 and response["Content-Type"] == "text/html; charset=utf-8"
    assert page.h1.get_text() == "Sign in to Work" and buttons(page) == ["Sign in with Identity"]
    assert "no-store" in response["Cache-Control"] and response["X-Frame-Options"] == "DENY"
    assert response["Content-Security-Policy"] == (
        f"default-src 'none'; style-src 'self'; img-src 'self'; font-src 'self'; manifest-src 'self'; form-action 'self' {ISSUER.split('/realms')[0]}; "
        "base-uri 'none'; frame-ancestors 'none'")
    # Nothing scripted, inline or from another site, and nowhere to type a password.
    assert not page.find_all(["script", "style", "iframe", "object"]) and not page.find_all(style=True)
    assert not page.find_all(lambda tag: any(name.startswith("on") for name in tag.attrs))
    assert {field["type"] for field in page.find_all("input")} == {"hidden"}
    addresses = [link["href"] for link in page.find_all("link")] + [picture["src"] for picture in page.find_all("img")]
    assert len(addresses) == 8 and all(address.startswith("/") and not address.startswith("//") for address in addresses)
    assert page.html["lang"] == "en" and len(page.find_all("h1")) == len(page.find_all("main")) == 1
    assert provider.calls == []


def test_styles_and_icons_are_the_published_files():
    folder = Path(pages.__file__).parent / "assets"
    for part, pinned in (("gc-ui-1.1.0", pages.GC_UI), ("work", pages.ICONS)):
        assert {name: hashlib.sha256((folder / part / name).read_bytes()).hexdigest() for name in pinned} == pinned
    assert "MIT License" in (folder / "gc-ui-1.1.0/LICENSE").read_text()
    assert "SIL Open Font License, Version 1.1" in (folder / "inter/LICENSE").read_text()
    # The only file a style asks for is our own font.
    asked = [address for name, content in pages.FILES.items() if name.endswith(".css")
             for address in re.findall(rb"@import|url\(\s*['\"]?(?!data:)([^'\")]+)", content)]
    assert asked == [pages.NAMES["inter.woff2"].encode()]


def test_assets(provider, settings):  # noqa: F811
    person = Person()
    types = {".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2",
             ".js": "text/javascript; charset=utf-8"}
    for name in pages.FILES:
        response = person.client.get("/fixture/v1/assets/" + name, secure=True)
        assert response.status_code == 200 and response["Content-Type"] == types[Path(name).suffix]
        assert "immutable" in response["Cache-Control"] and response["X-Content-Type-Options"] == "nosniff"
    for link in person.visit()[1].find_all("link"):
        assert person.client.get(link["href"], secure=True).status_code == 200
    # Password managers fetch the fixed address without signing in, and need a real picture.
    response = person.client.get("/favicon.ico", secure=True)
    assert response["Content-Type"] == "image/x-icon" and response.content[:4] == b"\0\0\1\0" and not response.cookies
    manifest = person.client.get("/fixture/v1/work.webmanifest", secure=True).json()
    assert manifest["name"] == manifest["short_name"] == "Work" and manifest["start_url"] == "/fixture/v1/"
    assert [person.client.get(icon["src"], secure=True).content[:4] for icon in manifest["icons"]] == [b"\x89PNG"] * 2
    for wrong in ("sign_in.html", "tokens.css", "..%2Fpages.py"):
        assert person.client.get("/fixture/v1/assets/" + wrong, secure=True).status_code == 404
    settings.WORK_IDENTITY_FIXTURE_ENABLED = False
    for path in ("/favicon.ico", "/fixture/v1/work.webmanifest", "/fixture/v1/assets/" + name):
        assert person.client.get(path, secure=True).status_code == 404
    assert person.client.get(PAGE, secure=True, HTTP_ACCEPT=HTML).status_code == 404


def answer(person, provider, start):  # noqa: F811
    """Follow the redirect to Identity and come back the way a browser would."""
    assert start.status_code == 303 and start["Location"].startswith(ISSUER)
    person.post = lambda *args, **kwargs: start
    query = person.start(provider)
    del person.post
    return person.client.get(HOME + "callback/", {"state": query["state"], "code": "synthetic-code", "iss": ISSUER},
                             secure=True, HTTP_ACCEPT=HTML)


def test_sign_in_and_out_from_the_page(provider):  # noqa: F811
    user = account()
    User.objects.filter(pk=user.pk).update(display_name="<b>Sam</b>")
    person = Person()
    response = answer(person, provider, person.press(person.visit()[1], "Sign in with Identity"))
    assert (response.status_code, response["Location"]) == (303, "/fixture/v1/your-work/")
    response, page = person.visit(notice="not_admitted")
    assert page.h1.get_text() == "You’re signed in" and page.strong.get_text() == "<b>Sam</b>"
    assert buttons(page) == ["Sign out of Work"] and page.find("a", string="Open Work")["href"] == "/fixture/v1/your-work/" and not page.find(class_="work-notice")
    response = person.press(page, "Sign out of Work")
    assert (response.status_code, response["Location"]) == (303, PAGE + "?notice=signed_out")
    _, page = person.visit(response["Location"])
    assert page.h1.get_text() == "You’re signed out" and page.find(role="status")
    assert buttons(page) == ["Sign in with Identity", "Use a different account"] and not person.signed_in
    assert "prompt=login" in person.press(page, "Use a different account")["Location"]


def test_someone_without_access_is_told_and_can_switch(provider):  # noqa: F811
    person = Person()
    response = answer(person, provider, person.press(person.visit()[1], "Sign in with Identity"))
    assert (response.status_code, response["Location"]) == (303, PAGE + "?notice=not_admitted")
    _, page = person.visit(response["Location"])
    assert "You don’t have access to Work yet" in words(page) and page.find(role="alert")
    assert buttons(page) == ["Sign in with Identity", "Use a different account"] and not User.objects.exists()


def test_failures_return_to_the_page(provider, settings):  # noqa: F811
    person = Person()
    _, page = person.visit()
    assert person.press(page, "Sign in with Identity", csrfmiddlewaretoken="x" * 64)["Location"] == PAGE + "?notice=csrf_failed"
    assert person.press(page, "Sign in with Identity", password="x")["Location"] == PAGE + "?notice=invalid_input"
    response, _ = person.visit(HOME + "callback/", error="access_denied", state="wrong")
    assert response["Location"] == PAGE + "?notice=sign_in_failed"
    settings.WORK_RATE_LIMITS = {"sign_in": (1, 600)}
    person.press(page, "Sign in with Identity")
    limited = person.press(page, "Sign in with Identity")
    assert limited["Location"] == PAGE + "?notice=rate_limited" and int(limited["Retry-After"]) > 0
    for code in ("csrf_failed", "invalid_input", "sign_in_failed", "rate_limited"):
        assert person.visit(notice=code)[1].find(role="alert").get_text(strip=True)


def test_page_itself_is_limited_without_a_redirect_loop(provider, settings):  # noqa: F811
    settings.WORK_RATE_LIMITS = {"session": (1, 600)}
    person = Person()
    assert person.visit()[0].status_code == 200
    response, page = person.visit()
    assert response.status_code == 429 and int(response["Retry-After"]) > 0 and "Too many tries" in words(page)


def test_unavailable_identity_disables_the_button(provider, settings):  # noqa: F811
    settings.WORK_IDENTITY = None
    response, page = Person().visit()
    assert page.button.has_attr("disabled") and "isn’t available right now" in words(page)
    assert "form-action 'self';" in response["Content-Security-Policy"]


def test_an_address_cannot_put_words_on_the_page(provider):  # noqa: F811
    plain = words(Person().visit()[1])
    for notice in ("<script>alert(1)</script>", "Call 555-0100", "unknown", "x" * 5000):
        response, page = Person().visit(notice=notice)
        assert words(page) == plain and b"555-0100" not in response.content


def test_programs_still_get_json(provider):  # noqa: F811
    browser = Browser()
    assert browser.get(HOME + "callback/").json() == {"error": "sign_in_failed"}
    assert browser.client.post(HOME + "sign-in/", secure=True).json() == {"error": "csrf_failed"}
