# SPDX-License-Identifier: AGPL-3.0-only
"""The sign-in page and what a person's browser gets instead of JSON."""
import hashlib
import importlib
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from bs4 import BeautifulSoup
from django.core.exceptions import ImproperlyConfigured
from django.test import Client
from django.urls import set_urlconf
from plane.db.models import User
from work_identity import client_key, oidc
from work_identity.models import IdentityAssociation
from work_tests.test_identity_sign_in import HOME, ISSUER, Browser, account, provider  # noqa: F401
from work_web import pages

pytestmark = pytest.mark.django_db
PAGE = "/sign-in/"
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
        response = person.client.get("/assets/" + name, secure=True)
        assert response.status_code == 200 and response["Content-Type"] == types[Path(name).suffix]
        assert "immutable" in response["Cache-Control"] and response["X-Content-Type-Options"] == "nosniff"
    for link in person.visit()[1].find_all("link"):
        assert person.client.get(link["href"], secure=True).status_code == 200
    # Password managers fetch the fixed address without signing in, and need a real picture.
    response = person.client.get("/favicon.ico", secure=True)
    assert response["Content-Type"] == "image/x-icon" and response.content[:4] == b"\0\0\1\0" and not response.cookies
    manifest = person.client.get("/work.webmanifest", secure=True).json()
    assert manifest["name"] == manifest["short_name"] == "Work" and manifest["start_url"] == "/"
    assert [person.client.get(icon["src"], secure=True).content[:4] for icon in manifest["icons"]] == [b"\x89PNG"] * 2
    for wrong in ("sign_in.html", "tokens.css", "..%2Fpages.py"):
        assert person.client.get("/assets/" + wrong, secure=True).status_code == 404
    settings.WORK_IDENTITY_FIXTURE_ENABLED = False
    for path in ("/favicon.ico", "/work.webmanifest", "/assets/" + name):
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
    assert (response.status_code, response["Location"]) == (303, "/your-work/")
    response, page = person.visit(notice="not_admitted")
    assert page.h1.get_text() == "You’re signed in" and page.strong.get_text() == "<b>Sam</b>"
    assert buttons(page) == ["Sign out of Work"] and page.find("a", string="Open Work")["href"] == "/your-work/" and not page.find(class_="work-notice")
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


# The private trial

HOST = "work.example.org"


@pytest.fixture
def trial(tmp_path, monkeypatch):
    """Load the trial's settings as a server would, without changing the running ones."""
    (tmp_path / "secret_key").write_text("s" * 60)
    (tmp_path / "database_password").write_text("p" * 40)
    client_key.create(tmp_path / "client.key")
    for file in tmp_path.iterdir():
        file.chmod(0o600)
    given = {"WORK_TRIAL": "private", "WORK_HOST": HOST, "WORK_DATABASE": "/run/database", "WORK_SECRETS": str(tmp_path), "WORK_PROXIES": "192.0.2.0/24",
             "WORK_IDENTITY_ISSUER": ISSUER, "WORK_IDENTITY_CLIENT": "work-web", "WORK_IDENTITY_ACCOUNT_URL": "https://identity.example.invalid/account"}

    def load(**changes):
        for name, value in {**given, **changes}.items():
            monkeypatch.delenv(name, raising=False) if value is None else monkeypatch.setenv(name, value)
        monkeypatch.delitem(sys.modules, "plane.settings.work_trial", raising=False)
        return importlib.import_module("plane.settings.work_trial")
    yield SimpleNamespace(load=load, folder=tmp_path)
    sys.modules.pop("plane.settings.work_trial", None)


@pytest.mark.parametrize("change", [
    {"WORK_TRIAL": None}, {"WORK_TRIAL": "public"}, {"WORK_HOST": None}, {"WORK_HOST": "*"}, {"WORK_HOST": "a.example,b.example"}, {"WORK_HOST": ".example.org"},
    {"WORK_HOST": "localhost"}, {"WORK_HOST": "Work.example.org"}, {"WORK_HOST": HOST + "\n.evil"}, {"WORK_DATABASE": "database.example"}, {"WORK_DATABASE": None},
    {"WORK_SECRETS": None}, {"WORK_SECRETS": "/nowhere"}, {"WORK_PROXIES": None}, {"WORK_PROXIES": "everyone"}, {"WORK_IDENTITY_ISSUER": None},
    {"WORK_IDENTITY_ISSUER": "http://identity.example.invalid/realms/personal"}, {"WORK_IDENTITY_ISSUER": ISSUER + "/"}, {"WORK_IDENTITY_CLIENT": None},
    {"WORK_IDENTITY_ACCOUNT_URL": "http://identity.example.invalid/account"}])
def test_the_trial_never_starts_half_made(trial, change):
    with pytest.raises(ImproperlyConfigured) as refused:
        trial.load(**change)
    assert "ssss" not in str(refused.value) and "pppp" not in str(refused.value)


@pytest.mark.parametrize("name", ["secret_key", "database_password", "client.key"])
@pytest.mark.parametrize("damage", ["missing", "open", "link", "short"])
def test_the_trial_needs_its_private_files(trial, name, damage):
    path = trial.folder / name
    if damage == "open":
        path.chmod(0o644)
    elif damage == "short":
        if name == "client.key":
            pytest.skip("The key itself is checked when it signs")
        path.write_text("short")
    else:
        path.rename(trial.folder / "elsewhere")
        if damage == "link":
            path.symlink_to(trial.folder / "elsewhere")
    with pytest.raises(ImproperlyConfigured):
        trial.load()


def test_the_trial_is_closed_by_default(trial, monkeypatch):
    for name, value in {"DEBUG": "1", "ALLOWED_HOSTS": "*", "CORS_ALLOWED_ORIGINS": "https://evil.example", "DATABASE_URL": "postgresql://other@192.0.2.9/other", "SECRET_KEY": "public",
                        "ENABLE_READ_REPLICA": "1", "SESSION_COOKIE_NAME": "x", "COOKIE_DOMAIN": ".example.org", "REDIS_URL": "redis://192.0.2.9"}.items():
        monkeypatch.setenv(name, value)
    found = trial.load()
    assert found.DEBUG is False and found.ALLOWED_HOSTS == [HOST] and found.SECRET_KEY == "s" * 60
    assert list(found.DATABASES) == ["default"] and found.DATABASES["default"]["HOST"] == "/run/database" and found.DATABASE_ROUTERS == []
    assert not found.CORS_ALLOW_ALL_ORIGINS and not found.CORS_ALLOW_CREDENTIALS and found.CORS_ALLOWED_ORIGINS == [] and found.CSRF_TRUSTED_ORIGINS == [f"https://{HOST}"]
    assert found.SESSION_COOKIE_NAME.startswith("__Host-") and found.CSRF_COOKIE_NAME.startswith("__Host-") and found.SESSION_COOKIE_DOMAIN is None and found.CSRF_COOKIE_DOMAIN is None
    assert found.SESSION_COOKIE_SECURE and found.CSRF_COOKIE_SECURE and found.SESSION_COOKIE_HTTPONLY
    assert "192.0.2.9" not in repr([found.CACHES, found.CELERY_BROKER_URL, found.REDIS_URL, found.DATABASES])
    assert not any("logger" in name.lower() or "cors" in name.lower() for name in found.MIDDLEWARE)
    with pytest.raises(ImproperlyConfigured):
        importlib.import_module("plane.settings.production")


@pytest.fixture
def running(trial, settings, provider):  # noqa: F811
    """Work itself under the trial's settings, except for the database."""
    found = trial.load()
    for name in dir(found):
        if name.isupper() and name not in ("DATABASES", "INSTALLED_APPS", "LOGGING") and getattr(settings, name, None) != getattr(found, name):
            setattr(settings, name, getattr(found, name))
    oidc._app.cache_clear()
    yield found
    set_urlconf(None)


def test_a_person_uses_the_trial(running, provider):  # noqa: F811
    account()
    asked = {"HTTP_HOST": HOST, "HTTP_X_FORWARDED_PROTO": "https", "HTTP_ACCEPT": "text/html", "REMOTE_ADDR": "192.0.2.4", "HTTP_X_FORWARDED_FOR": "198.51.100.7"}
    browser = Client(enforce_csrf_checks=True)
    assert browser.get("/", **asked)["Location"] == "/your-work/" and browser.get("/your-work/", **asked)["Location"] == "/sign-in/"
    form = BeautifulSoup(browser.get("/sign-in/", **asked).content, "html.parser").find("form")
    token = form.find("input", {"name": "csrfmiddlewaretoken"})["value"]
    assert browser.cookies["__Host-work-form"]["secure"] and browser.cookies["__Host-work-form"]["path"] == "/"
    sent = {"csrfmiddlewaretoken": token}
    assert browser.post(form["action"], sent, **asked, HTTP_ORIGIN="https://evil.example")["Location"] == "/sign-in/?notice=csrf_failed"
    start = browser.post(form["action"], sent, **asked, HTTP_ORIGIN=f"https://{HOST}")
    query = {key: values[0] for key, values in parse_qs(urlsplit(start["Location"]).query).items()}
    assert start["Location"].startswith(ISSUER) and query["redirect_uri"] == f"https://{HOST}/session/callback/"
    now = int(time.time())
    provider.claims = {"iss": ISSUER, "aud": "work-web", "azp": "work-web", "sub": "subject-one", "nonce": query["nonce"], "iat": now, "exp": now + 60, "auth_time": now}
    done = browser.get("/session/callback/", {"state": query["state"], "code": "synthetic-code", "iss": ISSUER}, **asked)
    assert (done.status_code, done["Location"]) == (303, "/your-work/"), done.content
    cookie = browser.cookies["__Host-work"]
    assert cookie["secure"] and cookie["httponly"] and cookie["path"] == "/" and not cookie["domain"]
    assert b"client_assertion=" in provider.token_requests[0].body.encode() and "Authorization" not in provider.token_requests[0].headers
    assert browser.get("/your-work/", **asked)["Location"] == "/guide/"  # The first visit.
    for name in ("guide", "projects", "settings"):
        assert browser.get(f"/{name}/", **asked).status_code == 200
    assert browser.get("/your-work/", **{**asked, "HTTP_HOST": "other.example.org"}).status_code == 404
    IdentityAssociation.objects.update(enabled=False)  # Access ends with the next request.
    assert browser.get("/projects/", **asked)["Location"] == "/sign-in/"


def test_the_trial_has_no_other_ways_in(running):
    browser = Client(raise_request_exception=False)
    asked = {"HTTP_HOST": HOST, "HTTP_X_FORWARDED_PROTO": "https"}
    for path in ("/fixture/v1/spaces/", "/fixture/v1/agenda/", "/api/instances/", "/api/users/me/", "/auth/sign-in/", "/auth/sign-up/", "/god-mode/", "/admin/", "/static/x.js", "/nowhere"):
        answer = browser.get(path, **asked)
        assert answer.status_code == 404 and b"There\xe2\x80\x99s nothing here" in answer.content, path
        assert "default-src 'none'" in answer["Content-Security-Policy"]


def test_a_failure_tells_a_visitor_nothing(running, monkeypatch):
    monkeypatch.setattr("work_identity.views.pages.sign_in_page", lambda *a, **k: 1 / 0)
    answer = Client(raise_request_exception=False).get("/sign-in/", HTTP_HOST=HOST, HTTP_X_FORWARDED_PROTO="https")
    assert answer.status_code == 500 and b"Your work is safe" in answer.content and b"division" not in answer.content


def test_the_package_opens_nothing_and_pins_everything():
    folder = Path(__file__).resolve().parents[3] / "deploy/trial"
    compose, image = (folder / "compose.yaml").read_text(), (folder / "Containerfile").read_text()
    assert not re.search(r"^\s*(ports|privileged|cap_add|extra_hosts|env_file):", compose, re.M) and "docker.sock" not in compose
    assert all(re.search(r"@sha256:[0-9a-f]{64}", line) for line in re.findall(r"^FROM .*|^\s+image: .*", image + compose, re.M) if "FROM base" not in line and "WORK_IMAGE" not in line)
    assert "read_only: true" in compose and "cap_drop: [ALL]" in compose and "no-new-privileges:true" in compose
