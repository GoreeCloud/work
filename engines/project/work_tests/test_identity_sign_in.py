# SPDX-License-Identifier: AGPL-3.0-only
"""Sign-in with Identity, and sign-out started by it, against a synthetic provider. PyJWT signs, so Authlib is not checking its own work."""
import json
import logging
import time
from datetime import timedelta
from io import BytesIO, StringIO
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import jwt
import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.utils import timezone
from freezegun import freeze_time
from plane.db.models import Project, ProjectMember, Session, State, User, Workspace, WorkspaceMember
from work_identity import backchannel, client_key, oidc
from work_identity.models import IdentityAssociation
from work_ledger.models import Preference

pytestmark = pytest.mark.django_db
ISSUER = "https://identity.example.invalid/realms/personal"
OTHER_ISSUER = "https://identity.example.invalid/realms/other"
CALLBACK = "https://testserver/session/callback/"
HOME = "/session/"
KEY, OTHER_KEY = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))


def jwk(key, kid):
    return {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())), "kid": kid, "use": "sig"}


class Provider:
    """Answers the three URLs a relying party may call, and fails the test on any other request."""

    def __init__(self):
        self.metadata = {
            "issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/auth", "token_endpoint": f"{ISSUER}/token",
            "jwks_uri": f"{ISSUER}/certs", "id_token_signing_alg_values_supported": ["HS256", "RS256", "RS384", "none"],
            "authorization_response_iss_parameter_supported": True}
        self.keys = [jwk(KEY, "one")]
        self.claims, self.signing = {}, {"key": KEY, "algorithm": "RS256", "headers": {"kid": "one"}}
        self.id_token = self.answer = None
        self.calls, self.token_requests = [], []

    def send(self, request, **kwargs):
        self.calls.append(request.url)
        assert kwargs["verify"] is True and kwargs["timeout"] == 10
        if request.url == f"{ISSUER}/.well-known/openid-configuration":
            return self.reply(self.metadata)
        if request.url == f"{ISSUER}/certs":
            return self.reply({"keys": self.keys})
        if request.url == f"{ISSUER}/token":
            self.token_requests.append(request)
            if self.answer is not None:  # An error Response is falsy.
                return self.answer
            return self.reply({"access_token": "synthetic-access", "token_type": "Bearer", "expires_in": 60,
                               **self.identity()})
        raise AssertionError(f"unexpected outbound request: {request.url}")

    def identity(self):
        if self.id_token is not None:
            return {"id_token": self.id_token} if self.id_token else {}
        claims = {key: value for key, value in self.claims.items() if value is not None}
        return {"id_token": jwt.encode(claims, **self.signing)}

    @staticmethod
    def reply(body, status=200, headers=None):
        response = requests.Response()
        response.status_code, response._content = status, json.dumps(body).encode()
        response._content_consumed, response.raw, response.url = True, BytesIO(), ISSUER  # Enough to follow a redirect.
        response.headers.update({"Content-Type": "application/json", **(headers or {})})
        return response


@pytest.fixture
def provider(monkeypatch, settings):
    settings.WORK_IDENTITY_FIXTURE_ENABLED = settings.WORK_ITEM_CORE_FIXTURE_ENABLED = True
    settings.WORK_IDENTITY = {"issuer": ISSUER, "client_id": "work-web", "client_secret": "synthetic-secret",
                              "redirect_uri": CALLBACK}
    oidc._app.cache_clear()
    provider = Provider()

    def send(self, request, **kwargs):
        response = provider.send(request, **kwargs)
        response.request = request
        return response
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    yield provider
    oidc._app.cache_clear()
    # Sign-in hides request errors from the browser, so check here that only Identity was contacted.
    assert all(url.startswith(ISSUER + "/") for url in provider.calls)


def account(subject="subject-one", enabled=True, issuer=ISSUER, **flags):
    name = uuid4().hex
    user = User.objects.create(username=name, email=f"{name}@example.invalid", **flags)
    IdentityAssociation.objects.create(issuer=issuer, subject=subject, user=user, enabled=enabled)
    return user


class Browser:
    def __init__(self):
        self.client = Client(enforce_csrf_checks=True)

    def get(self, path=HOME, **data):
        return self.client.get(path, data, secure=True)

    def post(self, path, data=None, token=None):
        token = token or self.get().json()["csrf_token"]
        return self.client.post(path, data or {}, secure=True, HTTP_X_CSRFTOKEN=token, HTTP_REFERER="https://testserver/")

    def start(self, provider, subject="subject-one", **data):
        response = self.post(HOME + "sign-in/", data)
        assert response.status_code == 303, response.content
        query = {key: values[0] for key, values in parse_qs(urlsplit(response["Location"]).query).items()}
        now = int(time.time())
        provider.claims = {"iss": ISSUER, "aud": "work-web", "azp": "work-web", "sub": subject, "nonce": query["nonce"],
                           "iat": now, "exp": now + 60, "auth_time": now}
        return query

    def finish(self, query, **changes):
        params = {"state": query["state"], "code": "synthetic-code", "iss": ISSUER, **changes}
        return self.get(HOME + "callback/", **{key: value for key, value in params.items() if value is not None})

    def sign_in(self, provider, subject="subject-one"):
        return self.finish(self.start(provider, subject))

    @property
    def signed_in(self):
        return self.get().json()["signed_in"]


# A complete sign-in

def test_sign_in_uses_code_flow_with_pkce_and_opens_a_session(provider):
    account()
    browser = Browser()
    before = browser.get()
    assert before.json() == {"signed_in": False, "sign_in_available": True, "csrf_token": before.json()["csrf_token"]}
    query = browser.start(provider)
    assert query["response_type"] == "code" and query["scope"] == "openid" and query["client_id"] == "work-web"
    assert query["code_challenge_method"] == "S256" and query["redirect_uri"] == CALLBACK and "prompt" not in query
    old_key = browser.client.cookies["session-id"].value
    response = browser.finish(query)
    assert (response.status_code, response["Location"]) == (303, "/your-work/") and "no-store" in response["Cache-Control"]
    cookie = browser.client.cookies["session-id"]
    assert cookie.value != old_key and cookie["secure"] and cookie["httponly"] and cookie["samesite"] == "Lax"
    assert browser.signed_in
    sent = parse_qs(provider.token_requests[0].body)
    assert sent["grant_type"] == ["authorization_code"] and len(sent["code_verifier"][0]) >= 43
    assert "client_secret" not in sent and provider.token_requests[0].headers["Authorization"].startswith("Basic ")


def test_no_token_or_secret_is_stored_or_logged(provider, caplog):
    account()
    browser = Browser()
    with caplog.at_level(logging.DEBUG):
        browser.sign_in(provider)
        failed = Browser()
        failed.finish(failed.start(provider), code="private-code", error="access_denied", error_description="private-text")
    sessions = [session.get_decoded() for session in Session.objects.all()]
    kept = next(data for data in sessions if "_auth_user_id" in data)
    assert set(kept) == {"_auth_user_id", "_auth_user_backend", "_auth_user_hash", "identity_association",
                         "identity_session", "_session_expiry"}
    text = json.dumps(sessions) + caplog.text
    for secret in ("synthetic-access", "synthetic-secret", "synthetic-code", "private-code", "private-text", "verifier"):
        assert secret not in text


def test_session_reaches_the_core_api_but_grants_no_membership(provider):
    user = account()
    workspace = Workspace.objects.create(name="Fixture", slug="sign-in", owner=user)
    project = Project.objects.create(name="Inbox", identifier="INBOX", workspace=workspace, network=0)
    State.objects.create(project=project, name="Todo", color="#60646C", default=True, group="unstarted")
    items = f"/fixture/v1/workspaces/{workspace.pk}/projects/{project.pk}/items/"
    browser = Browser()
    assert browser.get(items).status_code == 401
    assert browser.get("/fixture/v1/spaces/").status_code == 401
    browser.sign_in(provider)
    assert [space["personal"] for space in browser.get("/fixture/v1/spaces/").json()["spaces"]] == [True]
    assert browser.get(items).status_code == 404
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15)
    ProjectMember.objects.create(project=project, member=user, role=15)
    body = json.dumps({"capture_token": str(uuid4()), "title": "First real sign-in"})
    send = {"content_type": "application/json", "secure": True}
    assert browser.client.post(items, body, **send).status_code == 403
    token = browser.get().json()["csrf_token"]
    created = browser.client.post(items, body, **send, HTTP_X_CSRFTOKEN=token, HTTP_REFERER="https://testserver/")
    assert created.status_code == 200 and browser.get(items).json()["items"] == [created.json()]


def test_fresh_sign_in_needs_a_recent_authentication(provider):
    account()
    browser = Browser()
    query = browser.start(provider, fresh="1")
    assert query["prompt"] == "login" and query["max_age"] == "0"
    provider.claims["auth_time"] -= 3600
    assert browser.finish(query).status_code == 400 and not browser.signed_in
    assert browser.finish(browser.start(provider, fresh="1")).status_code == 303
    ordinary = Browser()
    query = ordinary.start(provider)
    provider.claims["auth_time"] -= 3600
    assert ordinary.finish(query).status_code == 303


# Who may come in

@pytest.mark.parametrize("setup", [
    {"subject": "someone-else"}, {"enabled": False}, {"issuer": OTHER_ISSUER}, {"is_active": False}, {"is_bot": True},
    {"is_staff": True}, {"is_superuser": True}])
def test_unadmitted_people_are_refused_and_nothing_is_created(provider, setup):
    account(**setup)
    users, browser = User.objects.count(), Browser()
    response = browser.sign_in(provider)
    assert (response.status_code, response.json()) == (403, {"error": "not_admitted"})
    assert not browser.signed_in and User.objects.count() == users and IdentityAssociation.objects.count() == 1
    assert not Workspace.objects.exists()


def test_matching_email_is_never_used(provider):
    user = User.objects.create(username="same", email="same@example.invalid")
    browser = Browser()
    query = browser.start(provider, "unlinked")
    provider.claims.update(email=user.email, email_verified=True, preferred_username=user.username)
    assert browser.finish(query).status_code == 403


# Forged or altered answers

@pytest.mark.parametrize("change", [
    {"iss": OTHER_ISSUER}, {"iss": None}, {"aud": "other-client"}, {"aud": ["work-web", "other-client"]}, {"aud": None},
    {"azp": "other-client"}, {"nonce": "wrong"}, {"nonce": None}, {"nonce": None, "nonce_supported": False},
    {"exp": 1}, {"exp": None}, {"iat": None}, {"sub": None}, {"auth_time": None}, {"at_hash": "wrong"}])
def test_bad_claims_are_rejected(provider, change):
    account()
    browser = Browser()
    query = browser.start(provider)
    provider.claims.update(change)
    response = browser.finish(query)
    assert (response.status_code, response.json()) == (400, {"error": "sign_in_failed"})
    assert not browser.signed_in


def forge(name, claims):
    public = KEY.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    if name == "none":
        return jwt.encode(claims, None, algorithm="none", headers={"kid": "one"})
    if name == "wrong_key":
        return jwt.encode(claims, OTHER_KEY, algorithm="RS256", headers={"kid": "one"})
    if name == "unknown_kid":
        return jwt.encode(claims, OTHER_KEY, algorithm="RS256", headers={"kid": "two"})
    if name == "embedded_key":
        return jwt.encode(claims, OTHER_KEY, algorithm="RS256", headers={"jwk": jwk(OTHER_KEY, "one")})
    if name == "client_secret_hmac":
        return jwt.encode(claims, "synthetic-secret", algorithm="HS256", headers={"kid": "one"})
    if name == "public_key_hmac":
        # PyJWT refuses to make this forgery, so build it by hand.
        import base64
        import hashlib
        import hmac

        def part(value):
            return base64.urlsafe_b64encode(value).rstrip(b"=")
        head = part(json.dumps({"alg": "HS256", "kid": "one"}).encode()) + b"." + part(json.dumps(claims).encode())
        return (head + b"." + part(hmac.new(public, head, hashlib.sha256).digest())).decode()
    if name == "rs384":
        return jwt.encode(claims, KEY, algorithm="RS384", headers={"kid": "one"})
    if name == "unsigned_json":
        return json.dumps({"payload": "e30", "signatures": []})
    good = jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "one"})
    return {"altered": good[:-6] + "AAAAAA", "garbage": "not-a-token", "missing": ""}[name]


@pytest.mark.parametrize("name", ["none", "wrong_key", "unknown_kid", "embedded_key", "client_secret_hmac",
                                  "public_key_hmac", "rs384", "unsigned_json", "altered", "garbage", "missing"])
def test_forged_tokens_are_rejected(provider, name):
    account()
    browser = Browser()
    query = browser.start(provider)
    provider.id_token = forge(name, provider.claims)
    assert browser.finish(query).status_code == 400 and not browser.signed_in


def test_rotated_signing_key_is_picked_up(provider):
    account()
    Browser().sign_in(provider)
    provider.keys = [jwk(OTHER_KEY, "two")]
    provider.signing = {"key": OTHER_KEY, "algorithm": "RS256", "headers": {"kid": "two"}}
    assert Browser().sign_in(provider).status_code == 303


# The attempt belongs to one browser and works once

def test_callback_cannot_be_replayed_or_moved_to_another_browser(provider):
    account()
    browser, other = Browser(), Browser()
    query = browser.start(provider)
    assert other.finish(query).status_code == 400
    mine = other.start(provider)
    assert other.finish(query).status_code == 400
    assert other.finish(mine).status_code == 303
    used = len(provider.token_requests)
    assert other.finish(mine).status_code == 409
    other.post(HOME + "sign-out/")
    assert other.finish(mine).status_code == 400 and len(provider.token_requests) == used


@pytest.mark.parametrize("change", [{"iss": OTHER_ISSUER}, {"iss": None}, {"code": None}, {"error": "access_denied"},
                                    {"code": ["one", "two"]}])
def test_failed_callback_spends_the_attempt_without_calling_identity(provider, change):
    account()
    browser = Browser()
    query = browser.start(provider)
    assert browser.finish(query, **change).status_code == 400
    assert provider.token_requests == []
    if change != {"code": ["one", "two"]}:
        assert browser.finish(query).status_code == 400
    assert browser.sign_in(provider).status_code == 303


def test_new_attempt_replaces_the_old_one_and_attempts_expire(provider):
    account()
    browser = Browser()
    first, second = browser.start(provider), browser.start(provider)
    assert browser.finish(first).status_code == 400
    assert browser.finish(second).status_code == 303
    late = Browser()
    query = late.start(provider)
    waiting = Session.objects.get(session_key=late.client.cookies["session-id"].value)
    assert waiting.expire_date <= timezone.now() + timedelta(seconds=oidc.ATTEMPT_SECONDS)
    with freeze_time(timezone.now() + timedelta(seconds=oidc.ATTEMPT_SECONDS + 5)):
        assert late.finish(query).status_code == 400


def test_sign_in_and_sign_out_need_csrf_and_post(provider):
    account()
    browser = Browser()
    assert browser.client.post(HOME + "sign-in/", secure=True).status_code == 403
    assert browser.post(HOME + "sign-in/", token="a" * 64).status_code == 403
    assert browser.get(HOME + "sign-in/").status_code == 405
    for data in ({"next": "https://evil.example.invalid"}, {"fresh": "yes"}, {"username": "a", "password": "b"}):
        assert browser.post(HOME + "sign-in/", data).status_code == 400
    assert provider.calls == []
    browser.sign_in(provider)
    assert browser.client.post(HOME + "sign-out/", secure=True).status_code == 403
    assert browser.get(HOME + "sign-out/").status_code == 405 and browser.signed_in
    assert browser.post(HOME + "sign-in/").status_code == 409


# Ending access

def test_sign_out_ends_only_this_session(provider):
    account()
    account("subject-two")
    browser, other = Browser(), Browser()
    browser.sign_in(provider)
    other.sign_in(provider, "subject-two")
    stolen = browser.client.cookies["session-id"].value
    assert browser.post(HOME + "sign-out/").status_code == 204
    assert not browser.signed_in and other.signed_in
    browser.client.cookies["session-id"] = stolen
    assert not browser.signed_in


@pytest.mark.parametrize("change", ["disable", "deactivate", "promote", "issuer", "unconfigure", "expire"])
def test_access_ends_on_the_next_request(provider, settings, change):
    user = account()
    browser = Browser()
    browser.sign_in(provider)
    assert browser.signed_in
    if change == "expire":
        with freeze_time(timezone.now() + timedelta(hours=12, minutes=1)):
            assert not browser.signed_in
        return
    if change == "disable":
        IdentityAssociation.objects.filter(user=user).update(enabled=False)
    elif change == "deactivate":
        User.objects.filter(pk=user.pk).update(is_active=False)
    elif change == "promote":
        User.objects.filter(pk=user.pk).update(is_staff=True)
    elif change == "issuer":
        settings.WORK_IDENTITY = {**settings.WORK_IDENTITY, "issuer": OTHER_ISSUER}
    else:
        settings.WORK_IDENTITY = None
    assert not browser.signed_in


def test_sessions_started_any_other_way_are_ended(provider):
    user = account()
    browser = Browser()
    browser.client.force_login(user)
    assert not browser.signed_in


def test_admission_command(provider, settings):
    user = User.objects.create(username="new", email="new@example.invalid")
    other = User.objects.create(username="other", email="other@example.invalid")
    admin = User.objects.create(username="admin", email="admin@example.invalid", is_staff=True)

    def run(*args):
        out = StringIO()
        call_command("work_identity_admission", *args, stdout=out)
        return out.getvalue()

    def admit(who, subject="subject-one"):
        return run("admit", "--user", str(who.pk), "--issuer", ISSUER, "--subject", subject)
    admit(user)
    admit(user)
    browser = Browser()
    assert browser.sign_in(provider).status_code == 303
    for who, subject in ((user, "changed"), (other, "subject-one"), (admin, "admin"), (other, "has space")):
        with pytest.raises(CommandError):
            admit(who, subject)
    assert "sessions ended: 1" in run("revoke", "--user", str(user.pk)) and not browser.signed_in
    assert Browser().sign_in(provider).status_code == 403
    with pytest.raises(CommandError):
        run("revoke", "--user", str(other.pk))
    settings.WORK_IDENTITY_FIXTURE_ENABLED = False
    with pytest.raises(CommandError):
        admit(user)


# Configuration and outages fail closed

@pytest.mark.parametrize("change", [
    {"issuer": "http://identity.example.invalid/realms/personal"}, {"issuer": ISSUER + "/"}, {"issuer": ""},
    {"issuer": "https://user@identity.example.invalid/realms/personal"}, {"client_id": ""}, {"client_secret": ""},
    {"redirect_uri": "http://testserver/callback"}, {"client_secret": None}, {"unknown": "x"}])
def test_unsafe_configuration_disables_sign_in(provider, settings, change):
    settings.WORK_IDENTITY = {**settings.WORK_IDENTITY, **change}
    browser = Browser()
    assert browser.get().json()["sign_in_available"] is False
    assert browser.post(HOME + "sign-in/").status_code == 503 and provider.calls == []


@pytest.mark.parametrize("change", [
    {"issuer": OTHER_ISSUER}, {"token_endpoint": "https://evil.example.invalid/token"}, {"jwks_uri": None},
    {"authorization_endpoint": "http://identity.example.invalid/auth"}])
def test_unexpected_metadata_is_refused(provider, change):
    provider.metadata.update(change)
    assert Browser().post(HOME + "sign-in/").status_code == 503


def test_outage_and_redirects_never_sign_anyone_in(provider):
    account()
    browser = Browser()
    query = browser.start(provider)
    provider.answer = provider.reply({}, 302, {"Location": "https://evil.example.invalid/token"})
    assert browser.finish(query).status_code == 400
    query = browser.start(provider)
    provider.answer = provider.reply({"error": "server_error"}, 500)
    assert browser.finish(query).status_code == 400 and not browser.signed_in


def test_everything_is_off_without_the_fixture_gate(provider, settings):
    account()
    browser = Browser()
    query, token = browser.start(provider), browser.get().json()["csrf_token"]
    settings.WORK_IDENTITY_FIXTURE_ENABLED = False
    assert browser.get().status_code == browser.finish(query).status_code == 404
    assert browser.post(HOME + "sign-in/", token=token).status_code == 404


# Sign-out started from Identity

NOTICE_PATH = HOME + "identity-sign-out/"
EVENTS = {backchannel.EVENT: {}}


def signed_in(provider, subject="subject-one", sid="session-one"):
    browser = Browser()
    query = browser.start(provider, subject)
    if sid is not None:
        provider.claims["sid"] = sid
    assert browser.finish(query).status_code == 303 and browser.signed_in
    return browser


def notice_claims(**changes):
    now = int(time.time())
    values = {"iss": ISSUER, "aud": "work-web", "iat": now, "exp": now + 120, "jti": str(uuid4()), "sub": "subject-one",
              "sid": "session-one", "events": EVENTS, **changes}
    return {name: value for name, value in values.items() if value is not None}


def notice(key=KEY, kid="one", typ="logout+jwt", **changes):
    return jwt.encode(notice_claims(**changes), key, algorithm="RS256", headers={"kid": kid, "typ": typ})


def send_notice(value, **extra):
    """Identity has no Work cookie and no CSRF token."""
    return Client(enforce_csrf_checks=True).post(NOTICE_PATH, f"logout_token={value}", secure=True,
                                                 content_type="application/x-www-form-urlencoded", **extra)


def test_identity_ends_the_session_that_came_from_it(provider):
    account()
    account("subject-two")
    here, elsewhere, other = signed_in(provider), signed_in(provider, sid="session-two"), signed_in(provider, "subject-two")
    response = send_notice(notice())
    assert (response.status_code, response.content) == (200, b"") and "no-store" in response["Cache-Control"]
    assert not here.signed_in and elsewhere.signed_in and other.signed_in
    assert here.sign_in(provider).status_code == 303  # Identity decides whether this person may come back.


def test_without_a_session_name_every_session_of_that_person_ends(provider):
    account()
    account("subject-two")
    mine, other = [signed_in(provider), signed_in(provider, sid="session-two")], signed_in(provider, "subject-two")
    assert send_notice(notice(sid=None)).status_code == 200
    assert not any(browser.signed_in for browser in mine) and other.signed_in


def test_a_session_that_does_not_name_its_identity_session_ends_too(provider):
    account()
    browser = signed_in(provider, sid=None)
    assert send_notice(notice()).status_code == 200 and not browser.signed_in


def test_repeated_late_and_unknown_notices_change_nothing_else(provider):
    account()
    browser, sent = signed_in(provider), notice()
    assert send_notice(sent).status_code == 200 and not browser.signed_in
    assert send_notice(sent).status_code == 200
    assert send_notice(notice(sub="nobody-here")).status_code == 200
    again = signed_in(provider, sid="session-new")
    assert send_notice(sent).status_code == 200 and again.signed_in


def test_ends_even_when_the_link_was_switched_off(provider):
    from work_identity.models import IdentityAssociation
    account()
    signed_in(provider)
    IdentityAssociation.objects.update(enabled=False)
    assert send_notice(notice()).status_code == 200 and not Session.objects.filter(user_id__isnull=False).exists()


@pytest.mark.parametrize("change", [
    {"iss": OTHER_ISSUER}, {"iss": None}, {"aud": "other-client"}, {"aud": ["work-web", "other-client"]}, {"aud": None},
    {"exp": 1}, {"exp": None}, {"iat": None}, {"iat": 4102444800, "exp": 4102448400}, {"jti": None}, {"sub": None}, {"sub": "has space"},
    {"sub": "nul\x00"}, {"sub": "x" * 256}, {"sid": 7}, {"nonce": "anything"}, {"events": None}, {"events": {}},
    {"events": {"http://schemas.openid.net/event/other": {}}}, {"events": {backchannel.EVENT: "yes"}},
    {"events": [backchannel.EVENT]}, {"typ": "JWT"}, {"typ": "at+jwt"}])
def test_notices_that_break_the_rules_are_refused(provider, change):
    account()
    browser = signed_in(provider)
    response = send_notice(notice(**change))
    assert (response.status_code, response.json()) == (400, {"error": "sign_out_failed"}) and browser.signed_in


@pytest.mark.parametrize("name", ["none", "wrong_key", "embedded_key", "client_secret_hmac", "public_key_hmac", "rs384",
                                  "unsigned_json", "altered", "garbage", "missing"])
def test_forged_notices_are_refused(provider, name):
    account()
    browser = signed_in(provider)
    assert send_notice(forge(name, notice_claims())).status_code == 400 and browser.signed_in


def test_an_id_token_cannot_sign_anyone_out(provider):
    account()
    browser = signed_in(provider)
    assert send_notice(provider.identity()["id_token"]).status_code == 400 and browser.signed_in


@pytest.mark.parametrize("body,kind", [
    ("", "application/x-www-form-urlencoded"), ("logout_token=a&logout_token=b", "application/x-www-form-urlencoded"),
    (json.dumps({"logout_token": "a"}), "application/json")])
def test_malformed_requests_are_refused_without_asking_identity(provider, body, kind):
    response = Client().post(NOTICE_PATH, body, content_type=kind, secure=True)
    assert (response.status_code, response.json()) == (400, {"error": "invalid_input"}) and provider.calls == []
    assert Client().get(NOTICE_PATH, secure=True).status_code == 405


def test_an_oversized_notice_is_refused_without_asking_identity(provider):
    assert send_notice("a" * (backchannel.MAX_TOKEN + 1)).status_code == 400 and provider.calls == []


def test_new_signing_key_is_fetched_but_strangers_cannot_make_work_ask_endlessly(provider):
    account()
    browser = signed_in(provider)
    provider.keys = [jwk(OTHER_KEY, "two")]
    provider.signing = {"key": OTHER_KEY, "algorithm": "RS256", "headers": {"kid": "two"}}
    assert send_notice(notice(OTHER_KEY, "two")).status_code == 200 and not browser.signed_in
    before = len(provider.calls)
    answers = [send_notice(notice(OTHER_KEY, f"made-up-{number}")).status_code for number in range(12)]
    assert set(answers) == {400, 429} and len(provider.calls) - before <= 6
    # Known keys still work while that limit is reached.
    browser = signed_in(provider)
    assert send_notice(notice(OTHER_KEY, "two")).status_code == 200 and not browser.signed_in


def test_limit_outage_and_gate(provider, settings):
    account()
    browser, sent = signed_in(provider), notice()
    settings.WORK_RATE_LIMITS = {"identity_sign_out": (1, 60)}
    assert send_notice("a").status_code == 400
    limited = send_notice(sent, HTTP_ACCEPT="text/html")
    assert (limited.status_code, limited.json()) == (429, {"error": "rate_limited"}) and int(limited["Retry-After"]) > 0
    settings.WORK_RATE_LIMITS = {}
    settings.WORK_IDENTITY = None
    assert send_notice(sent).status_code == 400
    settings.WORK_IDENTITY_FIXTURE_ENABLED = False
    assert send_notice(sent).status_code == 404


def test_identity_unreachable_is_reported_as_a_failure(provider, monkeypatch):
    account()

    def down(self, request, **kwargs):
        provider.calls.append(request.url)
        raise requests.ConnectionError("private-address")
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", down)
    assert send_notice(notice()).status_code == 400


def test_notice_is_not_logged(provider, caplog):
    account()
    signed_in(provider)
    good, bad = notice(), notice(nonce="private-nonce")
    with caplog.at_level(logging.DEBUG):
        send_notice(good)
        send_notice(bad)
    assert "ended 1 Work sessions" in caplog.text
    for private in (good, bad, "private-nonce", "session-one", "subject-one"):
        assert private not in caplog.text


# Work's own key instead of a shared secret

@pytest.fixture
def key_file(tmp_path):
    client_key.create(tmp_path / "client.key")
    return tmp_path / "client.key"


def test_a_sign_in_with_works_own_key(provider, settings, key_file):
    settings.WORK_IDENTITY = {"issuer": ISSUER, "client_id": "work-web", "client_key": str(key_file), "redirect_uri": CALLBACK}
    for _ in range(2):
        IdentityAssociation.objects.exists() or account()
        browser = Browser()
        assert browser.sign_in(provider)["Location"] == "/your-work/" and browser.signed_in
    public = client_key.public_keys(client_key.load(key_file))["keys"][0]
    proofs = []
    for request in provider.token_requests:
        sent = {name: values[0] for name, values in parse_qs(request.body).items()}
        assert "Authorization" not in request.headers and "client_secret" not in sent and sent["client_id"] == "work-web"
        assert sent["client_assertion_type"] == "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
        assert jwt.get_unverified_header(sent["client_assertion"]) == {"alg": "ES256", "typ": "JWT", "kid": public["kid"]}
        proofs.append(jwt.decode(sent["client_assertion"], jwt.PyJWK(public).key, algorithms=["ES256"], audience=ISSUER,
                                 options={"require": ["iss", "sub", "aud", "exp", "iat", "jti"]}))
    assert len({proof["jti"] for proof in proofs}) == 2
    assert all(proof["iss"] == proof["sub"] == "work-web" and proof["exp"] - proof["iat"] <= 60 for proof in proofs)


def test_the_public_half_holds_no_private_part(key_file):
    public = client_key.public_keys(client_key.load(key_file))
    assert set(public["keys"][0]) == {"kty", "crv", "x", "y", "kid", "alg", "use"}
    with pytest.raises(FileExistsError):
        client_key.create(key_file)


@pytest.mark.parametrize("damage", ["missing", "open", "link", "empty", "other_kind", "other_curve", "long"])
def test_an_unusable_key_stops_the_sign_in(provider, settings, key_file, tmp_path, damage, caplog):
    path = tmp_path / "used.key"
    if damage == "link":
        path.symlink_to(key_file)
    elif damage != "missing":
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        curve = ec.generate_private_key(ec.SECP384R1()).private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        path.write_bytes({"open": key_file.read_bytes(), "empty": b"", "other_kind": other, "other_curve": curve, "long": key_file.read_bytes() + b"\n" * 5000}[damage])
        path.chmod(0o640 if damage == "open" else 0o600)
    with pytest.raises(client_key.UnusableKey):
        client_key.load(path)
    settings.WORK_IDENTITY = {"issuer": ISSUER, "client_id": "work-web", "client_key": str(path), "redirect_uri": CALLBACK}
    account()
    browser = Browser()
    assert browser.sign_in(provider).status_code == 400 and not browser.signed_in
    assert "PRIVATE KEY" not in caplog.text and provider.token_requests == []


def test_a_key_and_a_shared_secret_together_are_refused(provider, settings, key_file):
    settings.WORK_IDENTITY = {**settings.WORK_IDENTITY, "client_key": str(key_file)}
    assert Browser().get().json()["sign_in_available"] is False


# Letting a person in

def command(*arguments):
    out = StringIO()
    call_command("work_identity_admission", *arguments, stdout=out)
    return out.getvalue()


def test_the_person_who_runs_work_lets_someone_in(provider):
    made = command("welcome", "--name", " Sam  Example ", "--issuer", ISSUER, "--subject", "subject-one", "--workspace", "Example Studio", "--time-zone", "America/Chicago")
    person = User.objects.get(pk=made.split()[1])
    assert (person.display_name, person.user_timezone) == ("Sam Example", "America/Chicago") and person.email.endswith("@none.invalid")
    assert not (person.has_usable_password() or person.is_staff or person.is_superuser)
    browser = Browser()
    assert browser.sign_in(provider)["Location"] == "/your-work/"
    assert browser.get("/your-work/")["Location"] == "/guide/"  # The first visit.
    Preference.objects.filter(user=person).update(guide_ended_at=timezone.now())
    for name in ("your-work", "drafts", "projects", "projects/new", "settings", "settings/profile", "search"):
        assert browser.client.get(f"/{name}/", secure=True, HTTP_ACCEPT="text/html").status_code == 200, name
    assert b"none.invalid" not in browser.client.get("/settings/profile/", secure=True, HTTP_ACCEPT="text/html").content
    command("welcome", "--name", "Dana", "--issuer", ISSUER, "--subject", "subject-two", "--workspace", "Example Studio")
    roles = WorkspaceMember.objects.filter(workspace__name="Example Studio").order_by("-role").values_list("member__display_name", "role")
    assert list(roles) == [("Sam Example", 20), ("Dana", 15)]
    command("revoke", "--user", str(person.pk))
    assert not browser.signed_in
    assert [line.split(" ", 1)[1] for line in command("people").splitlines()] == ["may sign in Dana", "stopped Sam Example"]


@pytest.mark.parametrize("change", [{"--name": " "}, {"--name": "x" * 61}, {"--subject": "subject-one"}, {"--issuer": ""},
                                    {"--time-zone": "Mars/Base"}, {"--workspace": "y" * 81}])
def test_a_refused_welcome_leaves_nothing_behind(provider, change):
    account()
    before = (User.objects.count(), Workspace.objects.count(), IdentityAssociation.objects.count())
    words = {"--name": "Dana", "--issuer": ISSUER, "--subject": "subject-two", "--workspace": "Example Studio", **change}
    with pytest.raises(CommandError):
        command("welcome", *(part for pair in words.items() for part in pair))
    assert (User.objects.count(), Workspace.objects.count(), IdentityAssociation.objects.count()) == before


def test_someones_own_space_is_never_joined(provider):
    command("welcome", "--name", "Sam", "--issuer", ISSUER, "--subject", "subject-one")
    command("welcome", "--name", "Dana", "--issuer", ISSUER, "--subject", "subject-two", "--workspace", "Personal")
    assert WorkspaceMember.objects.filter(member__display_name="Dana").count() == 2
    assert all(WorkspaceMember.objects.filter(workspace=row.workspace).count() == 1 for row in WorkspaceMember.objects.all())
