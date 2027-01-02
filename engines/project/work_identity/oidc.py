# SPDX-License-Identifier: AGPL-3.0-only
"""OpenID Connect relying party for GoreeCloud Identity: code flow with PKCE, nothing else.

Authlib does the protocol work. This module fixes the trust settings, keeps one sign-in
attempt per browser on the server, and returns only the verified issuer, subject and session name.
Tokens are used once and dropped; none are stored or sent to a browser.
"""
import hmac
import logging
import time
from dataclasses import dataclass, field
from functools import lru_cache
from urllib.parse import urlsplit

from authlib.integrations.django_client import DjangoIntegration, DjangoOAuth2App
from django.conf import settings

from . import client_key

# Authlib writes the PKCE verifier to its debug log.
logging.getLogger("authlib").setLevel(logging.INFO)

ATTEMPT_KEY = "identity_attempt"
ATTEMPT_SECONDS = 600
CLOCK_LEEWAY = 60


class SignInUnavailable(Exception):
    """Identity is not configured or cannot be reached."""


class SignInRejected(Exception):
    """The response from Identity did not prove who signed in."""


@dataclass(frozen=True)
class Config:
    issuer: str
    client_id: str
    redirect_uri: str
    client_secret: str = field(default="", repr=False)
    client_key: str = ""  # A file with Work's own key. Use this or the shared secret, never both.
    ca_bundle: str = ""


@dataclass(frozen=True)
class Principal:
    issuer: str
    subject: str
    sid: str = ""  # Identity's name for its own session, so that it can end this one later.


def _https(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and bool(parts.hostname) and parts.username is None and parts.password is None
            and not parts.query and not parts.fragment)


def load_config():
    """Read settings.WORK_IDENTITY. Anything missing or unsafe disables sign-in; there is no default issuer."""
    raw = getattr(settings, "WORK_IDENTITY", None) or {}
    try:
        config = Config(**raw)
    except TypeError:
        raise SignInUnavailable("Identity sign-in is not configured") from None
    if not all(isinstance(value, str) for value in vars(config).values()):
        raise SignInUnavailable("Identity sign-in is not configured")
    if not (config.client_id and bool(config.client_secret) != bool(config.client_key) and _https(config.issuer) and _https(config.redirect_uri)
            and not config.issuer.endswith("/")):
        raise SignInUnavailable("Identity sign-in is not configured")
    return config


class IdentityApp(DjangoOAuth2App):
    def __init__(self, config):
        super().__init__(
            DjangoIntegration("identity"), name="identity", client_id=config.client_id,
            client_secret=config.client_secret or None,
            server_metadata_url=config.issuer + "/.well-known/openid-configuration",
            client_kwargs={
                "scope": "openid", "code_challenge_method": "S256",
                "token_endpoint_auth_method": client_key.signer(config.client_key, config.issuer) if config.client_key else "client_secret_basic",
                "default_timeout": 10, "max_redirects": 0, "trust_env": False, "verify": config.ca_bundle or True,
            })
        self.issuer = config.issuer

    def load_server_metadata(self):
        metadata = super().load_server_metadata()
        if metadata.get("issuer") != self.issuer:
            raise SignInUnavailable("Identity published a different issuer")
        origin = urlsplit(self.issuer)[:2]
        for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            endpoint = metadata.get(name)
            if not isinstance(endpoint, str) or not _https(endpoint) or urlsplit(endpoint)[:2] != origin:
                raise SignInUnavailable("Identity published an unexpected endpoint")
        # Trust our own algorithm choice, not the provider's list.
        metadata["id_token_signing_alg_values_supported"] = ["RS256"]
        return metadata


@lru_cache(maxsize=1)
def _app(config):
    return IdentityApp(config)


def begin(session, *, fresh=False):
    """Start one attempt, replacing this browser's earlier one, and return Identity's address."""
    config = load_config()
    extra = {"prompt": "login", "max_age": "0"} if fresh else {}
    try:
        request = _app(config).create_authorization_url(config.redirect_uri, **extra)
    except SignInUnavailable:
        raise
    except Exception as error:  # Network, TLS and metadata failures all mean the same thing here.
        raise SignInUnavailable(type(error).__name__) from error
    session[ATTEMPT_KEY] = {"state": request["state"], "nonce": request["nonce"], "verifier": request["code_verifier"],
                            "started": int(time.time()), "fresh": fresh}
    session.set_expiry(ATTEMPT_SECONDS)  # An abandoned attempt should not leave a week-long session row.
    return request["url"]


def finish(session, params):
    """Consume the attempt and return the verified principal, or raise."""
    config = load_config()
    attempt = session.get(ATTEMPT_KEY)
    if any(len(params.getlist(name)) > 1 for name in params):
        raise SignInRejected("repeated_parameter")
    state = params.get("state", "")
    if not attempt or not hmac.compare_digest(state.encode(), attempt["state"].encode()):
        # Not this browser's attempt: leave a genuine one untouched.
        raise SignInRejected("unknown_attempt")
    del session[ATTEMPT_KEY]
    session.save()  # Spent before any network call, whatever happens next.
    now = time.time()
    if not 0 <= now - attempt["started"] <= ATTEMPT_SECONDS:
        raise SignInRejected("attempt_expired")
    if "error" in params or not params.get("code"):
        raise SignInRejected("provider_error")
    # RFC 9207: the response must name the issuer we asked.
    if params.get("iss", config.issuer) != config.issuer:
        raise SignInRejected("wrong_issuer")
    app = _app(config)
    try:
        if app.load_server_metadata().get("authorization_response_iss_parameter_supported") and "iss" not in params:
            raise SignInRejected("wrong_issuer")
        token = app.fetch_access_token(config.redirect_uri, code=params["code"], code_verifier=attempt["verifier"])
        claims = app.parse_id_token(token, nonce=attempt["nonce"], leeway=CLOCK_LEEWAY,
                                    claims_options={
                                        "iss": {"essential": True, "values": [config.issuer]},
                                        "auth_time": {"essential": True}})
    except (SignInRejected, SignInUnavailable):
        raise
    except Exception as error:  # Keep only the type: messages can carry codes or tokens.
        raise SignInRejected(type(error).__name__) from None
    if claims is None:
        raise SignInRejected("missing_id_token")
    if claims["aud"] not in (config.client_id, [config.client_id]):
        raise SignInRejected("shared_audience")
    if attempt["fresh"] and claims["auth_time"] < attempt["started"] - CLOCK_LEEWAY:
        raise SignInRejected("not_fresh")
    sid = claims.get("sid", "")
    if not isinstance(sid, str) or len(sid) > 255:
        raise SignInRejected("bad_session")
    return Principal(config.issuer, claims["sub"], sid)
