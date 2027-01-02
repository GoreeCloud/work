# SPDX-License-Identifier: AGPL-3.0-only
"""Real sign-ins through the Keycloak version GoreeCloud Identity is built from. Started by run_identity_engine.sh."""
import json
import os
import queue
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

import pytest
import requests
from bs4 import BeautifulSoup
from django.test import Client
from plane.db.models import User
from work_identity import admission, client_key, oidc

URL = os.environ.get("WORK_ENGINE_URL")
pytestmark = [pytest.mark.django_db, pytest.mark.skipif(not URL, reason="needs run_identity_engine.sh")]
HOME = "/session/"
CALLBACK = "https://testserver/session/callback/"
BROWSER_CALLBACK = "https://127.0.0.1:18444/session/callback/"  # See test_sign_in_browser.py.
EMAIL = "same-person@example.invalid"


class Engine:
    """Two separate Identity Spaces, each with its own account for the same email address."""

    def __init__(self):
        self.http = requests.Session()
        self.http.verify = os.environ["WORK_ENGINE_CA"]
        self.secret, self.password, self.people = uuid4().hex, uuid4().hex, {}
        self.renew()
        suffix = uuid4().hex[:8]
        self.spaces = [f"personal-{suffix}", f"restricted-{suffix}"]
        self.create()

    def renew(self):
        """The administrator's token lasts one minute, less than a browser test."""
        token = self.http.post(f"{URL}/realms/master/protocol/openid-connect/token", timeout=30, data={
            "grant_type": "password", "client_id": "admin-cli", "username": "fixture-admin",
            "password": os.environ["WORK_ENGINE_PASSWORD"]})
        token.raise_for_status()
        self.http.headers["Authorization"] = "Bearer " + token.json()["access_token"]

    def create(self):
        for space in self.spaces:
            self.admin("POST", "", json={"realm": space, "enabled": True, "loginWithEmailAllowed": True})
            # Same record as identity/integrations/oidc/client_registration.py --kind web, then activated.
            self.admin("POST", f"/{space}/clients", json={
                "clientId": "work-web", "enabled": True, "publicClient": False, "protocol": "openid-connect",
                "standardFlowEnabled": True, "directAccessGrantsEnabled": False, "implicitFlowEnabled": False,
                "serviceAccountsEnabled": False, "fullScopeAllowed": False, "redirectUris": [CALLBACK, BROWSER_CALLBACK], "webOrigins": [],
                "defaultClientScopes": ["basic"], "optionalClientScopes": [], "clientAuthenticatorType": "client-secret",
                "secret": self.secret,
                "attributes": {"pkce.code.challenge.method": "S256", "post.logout.redirect.uris": "-"}})
            created = self.admin("POST", f"/{space}/users", json={
                "username": "person", "email": EMAIL, "emailVerified": True, "firstName": "Same", "lastName": "Person",
                "enabled": True, "credentials": [{"type": "password", "value": self.password, "temporary": False}]})
            self.people[space] = created.headers["Location"].rsplit("/", 1)[1]

    def admin(self, method, path, **kwargs):
        response = self.http.request(method, f"{URL}/admin/realms{path}", timeout=30, **kwargs)
        response.raise_for_status()
        return response

    def issuer(self, space):
        return f"{URL}/realms/{space}"


@pytest.fixture(scope="module")
def engine():
    engine = Engine()
    yield engine
    engine.renew()
    for space in engine.spaces:
        engine.admin("DELETE", f"/{space}")


@pytest.fixture
def notices(engine):
    """Receives what Identity posts to Work when a session ends; each test then hands it to Work unchanged."""
    received, here = queue.Queue(), os.environ.get("WORK_ENGINE_SEES_TESTS_AT", "127.0.0.1")

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            received.put((self.headers["Content-Type"], self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass
    server = HTTPServer((here, 0), Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    engine.renew()
    space = engine.spaces[0]
    engine.admin("POST", f"/{space}/users/{engine.people[space]}/logout")  # Sessions that earlier tests left open.
    client = engine.admin("GET", f"/{space}/clients?clientId=work-web").json()[0]

    def register(**attributes):
        engine.renew()
        engine.admin("PUT", f"/{space}/clients/{client['id']}", json={
            **client, "frontchannelLogout": False, "attributes": {**client["attributes"], **attributes}})
    register(**{"backchannel.logout.url": f"http://{here}:{server.server_port}/", "backchannel.logout.session.required": "true",
                "backchannel.logout.revoke.offline.tokens": "false"})

    def deliver(wait=20):
        """Hand the next notice to Work, as Identity would: no cookie and no CSRF token."""
        kind, body = received.get(timeout=wait)
        return Client(enforce_csrf_checks=True).post(HOME + "identity-sign-out/", body, content_type=kind, secure=True)
    deliver.none_waiting = received.empty
    yield deliver
    register(**{"backchannel.logout.url": ""})
    server.shutdown()


@pytest.fixture
def use(engine, settings):
    settings.WORK_IDENTITY_FIXTURE_ENABLED = settings.WORK_ITEM_CORE_FIXTURE_ENABLED = True

    def use(space):
        settings.WORK_IDENTITY = {"issuer": engine.issuer(space), "client_id": "work-web", "client_secret": engine.secret,
                                  "redirect_uri": CALLBACK, "ca_bundle": os.environ["WORK_ENGINE_CA"]}
    yield use
    oidc._app.cache_clear()


class Person:
    """One browser: a Work cookie jar and an Identity cookie jar."""

    def __init__(self, engine):
        self.engine, self.work, self.identity = engine, Client(enforce_csrf_checks=True), requests.Session()
        self.identity.verify = os.environ["WORK_ENGINE_CA"]
        self.asked_for_password = None

    def state(self):
        return self.work.get(HOME, secure=True).json()

    def post(self, path, data=None):
        return self.work.post(HOME + path, data or {}, secure=True, HTTP_X_CSRFTOKEN=self.state()["csrf_token"],
                              HTTP_REFERER="https://testserver/")

    def authenticate(self, **data):
        """Go through Identity and return the address it sends the browser back to."""
        start = self.post("sign-in/", data)
        assert start.status_code == 303, start.content
        page = self.identity.get(start["Location"], allow_redirects=False, timeout=30)
        self.asked_for_password = page.status_code == 200
        if self.asked_for_password:
            form = BeautifulSoup(page.text, "html.parser").find("form", id="kc-form-login")
            page = self.identity.post(form["action"], allow_redirects=False, timeout=30,
                                      data={"username": EMAIL, "password": self.engine.password})
        assert page.status_code in (302, 303), page.status_code
        assert page.headers["Location"].startswith(CALLBACK + "?")
        return page.headers["Location"].removeprefix("https://testserver")

    def sign_in(self, **data):
        return self.work.get(self.authenticate(**data), secure=True)


def local_account(engine, space):
    name = uuid4().hex
    user = User.objects.create(username=name, email=f"{name}@example.invalid")
    admission.admit(user.pk, engine.issuer(space), engine.people[space])
    return user


def test_sign_in_sign_out_return_and_fresh_sign_in(engine, use):
    space = engine.spaces[0]
    use(space)
    user, person = local_account(engine, space), Person(engine)
    response = person.sign_in()
    assert (response.status_code, response["Location"]) == (303, "/your-work/"), response.content
    assert person.asked_for_password and person.state()["signed_in"]
    assert person.work.session["_auth_user_id"] == str(user.pk)
    assert person.post("sign-out/").status_code == 204 and not person.state()["signed_in"]
    # The Identity session is still there, so returning needs no password, but a fresh sign-in does.
    assert person.sign_in().status_code == 303 and not person.asked_for_password
    person.post("sign-out/")
    assert person.sign_in(fresh="1").status_code == 303 and person.asked_for_password


def test_sign_in_with_works_own_key_instead_of_a_secret(engine, use, settings, tmp_path):
    """The client is the one that Identity's own list of approved apps makes for a website with a key."""
    space = engine.spaces[0]
    engine.renew()
    public = client_key.create(tmp_path / "client.key")
    engine.admin("POST", f"/{space}/clients", json={
        "clientId": "work-key", "enabled": True, "publicClient": False, "protocol": "openid-connect", "standardFlowEnabled": True,
        "directAccessGrantsEnabled": False, "implicitFlowEnabled": False, "serviceAccountsEnabled": False, "fullScopeAllowed": False,
        "redirectUris": [CALLBACK], "webOrigins": [], "defaultClientScopes": ["basic"], "optionalClientScopes": [], "clientAuthenticatorType": "client-jwt",
        "attributes": {"pkce.code.challenge.method": "S256", "post.logout.redirect.uris": "-", "use.jwks.string": "true", "use.jwks.url": "false",
                       "jwks.string": json.dumps(public), "token.endpoint.auth.signing.alg": "ES256", "token.endpoint.auth.signing.max.exp": "60",
                       "access.token.header.type.rfc9068": "true", "access.token.signed.response.alg": "RS256", "access.token.lifespan": "300"}})
    use(space)
    settings.WORK_IDENTITY = {"issuer": engine.issuer(space), "client_id": "work-key", "client_key": str(tmp_path / "client.key"),
                              "redirect_uri": CALLBACK, "ca_bundle": os.environ["WORK_ENGINE_CA"]}
    local_account(engine, space)
    person = Person(engine)
    for _ in range(2):  # Each proof works once, so the second sign-in needs a new one.
        assert person.sign_in().status_code == 303 and person.state()["signed_in"]
        person.post("sign-out/")
    (tmp_path / "client.key").unlink()
    client_key.create(tmp_path / "client.key")  # A key that Identity does not know.
    assert person.sign_in().status_code == 400 and not person.state()["signed_in"]


def test_same_email_in_another_space_is_a_different_person(engine, use):
    personal, restricted = engine.spaces
    owner = local_account(engine, personal)
    use(restricted)
    stranger = Person(engine)
    response = stranger.sign_in()
    assert (response.status_code, response.json()) == (403, {"error": "not_admitted"})
    other = local_account(engine, restricted)
    assert stranger.sign_in().status_code == 303 and stranger.work.session["_auth_user_id"] == str(other.pk) != str(owner.pk)
    # Pointing Work at the other space ends sessions from this one.
    use(personal)
    assert not stranger.state()["signed_in"]


def test_real_code_works_once_and_only_in_its_own_browser(engine, use):
    space = engine.spaces[0]
    use(space)
    local_account(engine, space)
    person, thief = Person(engine), Person(engine)
    answer = person.authenticate()
    thief.post("sign-in/")
    assert thief.work.get(answer, secure=True).status_code == 400 and not thief.state()["signed_in"]
    assert person.work.get(answer, secure=True).status_code == 303
    person.post("sign-out/")
    assert person.work.get(answer, secure=True).status_code == 400 and not person.state()["signed_in"]


def test_account_disabled_in_identity_cannot_sign_in_again(engine, use):
    space = engine.spaces[0]
    use(space)
    local_account(engine, space)
    person = Person(engine)
    answer = person.authenticate()
    path = f"/{space}/users/{engine.people[space]}"
    engine.admin("PUT", path, json={"enabled": False})
    try:
        assert person.work.get(answer, secure=True).status_code == 400 and not person.state()["signed_in"]
    finally:
        engine.admin("PUT", path, json={"enabled": True})


def test_ending_one_identity_session_ends_only_the_work_session_from_it(engine, use, notices):
    space = engine.spaces[0]
    use(space)
    local_account(engine, space)
    phone, computer = Person(engine), Person(engine)
    assert phone.sign_in().status_code == computer.sign_in().status_code == 303
    engine.admin("DELETE", f"/{space}/sessions/{phone.work.session['identity_session']}")
    assert notices().status_code == 200
    assert not phone.state()["signed_in"] and computer.state()["signed_in"] and notices.none_waiting()


def test_signing_someone_out_everywhere_in_identity_ends_all_their_work_sessions(engine, use, notices):
    space = engine.spaces[0]
    use(space)
    local_account(engine, space)
    people = [Person(engine), Person(engine)]
    assert all(person.sign_in().status_code == 303 for person in people)
    engine.admin("POST", f"/{space}/users/{engine.people[space]}/logout")
    assert [notices().status_code for _ in people] == [200, 200]
    assert not any(person.state()["signed_in"] for person in people)


def test_disabling_someone_in_identity_sends_no_notice_until_they_are_also_signed_out(engine, use, notices):
    """Pins what the engine does. If disabling ever sends a notice by itself, update IDENTITY-SIGN-IN.md."""
    space = engine.spaces[0]
    use(space)
    local_account(engine, space)
    person = Person(engine)
    assert person.sign_in().status_code == 303
    path = f"/{space}/users/{engine.people[space]}"
    engine.admin("PUT", path, json={"enabled": False})
    try:
        with pytest.raises(queue.Empty):
            notices(wait=3)
        assert person.state()["signed_in"]
        engine.admin("POST", path + "/logout")
        assert notices().status_code == 200 and not person.state()["signed_in"]
    finally:
        engine.admin("PUT", path, json={"enabled": True})
