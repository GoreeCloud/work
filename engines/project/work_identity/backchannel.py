# SPDX-License-Identifier: AGPL-3.0-only
"""Sign-out started from Identity: OpenID Connect Back-Channel Logout 1.0.

Identity posts a signed logout token straight to Work, without a browser. The signature is
checked by joserfc, the library Authlib uses; this module applies the rules of section 2.6.
"""
import time

from joserfc import jwt
from joserfc.errors import InvalidKeyIdError
from joserfc.jwk import KeySet
from joserfc.jws import JWSRegistry
from plane.db.models import Session
from work_core.limits import RateLimited, hit

from . import oidc
from .association import valid_principal
from .models import IdentityAssociation
from .sessions import SESSION_KEY, SID_KEY

EVENT = "http://schemas.openid.net/event/backchannel-logout"
MAX_TOKEN = 8192
_CLAIMS = ("iss", "aud", "iat", "exp", "jti", "sub", "events")


def _decode(app, token):
    def check(force):
        return jwt.decode(token, KeySet.import_key_set(app.fetch_jwk_set(force=force)),
                          registry=JWSRegistry(algorithms=["RS256"], strict_check_header=False))
    try:
        return check(False)
    except InvalidKeyIdError:
        # Perhaps a new signing key. Anyone can send an unknown key name, so asking Identity again is limited.
        hit("identity_keys", "")
        return check(True)


def verify(token):
    """Return the principal whose sessions must end, or raise. An empty sid means all of them."""
    config = oidc.load_config()
    if not 0 < len(token) <= MAX_TOKEN:
        raise oidc.SignInRejected("token_size")
    try:
        decoded = _decode(oidc._app(config), token)
        claims = decoded.claims
        jwt.JWTClaimsRegistry(now=int(time.time()), leeway=oidc.CLOCK_LEEWAY,
                              **{name: {"essential": True} for name in _CLAIMS}).validate(claims)
    except (RateLimited, oidc.SignInRejected, oidc.SignInUnavailable):
        raise
    except Exception as error:  # Keep only the type: messages can carry parts of the token.
        raise oidc.SignInRejected(type(error).__name__) from None
    # An ID token must never work here, nor a logout token meant for another application.
    if str(decoded.header.get("typ", "")).lower().removeprefix("application/") != "logout+jwt":
        raise oidc.SignInRejected("wrong_type")
    if claims["iss"] != config.issuer:
        raise oidc.SignInRejected("wrong_issuer")
    if claims["aud"] not in (config.client_id, [config.client_id]):
        raise oidc.SignInRejected("shared_audience")
    if "nonce" in claims or not isinstance(claims["events"], dict) or not isinstance(claims["events"].get(EVENT), dict):
        raise oidc.SignInRejected("not_a_logout")
    sid = claims.get("sid", "")
    if not valid_principal(config.issuer, claims["sub"]) or not isinstance(sid, str):
        raise oidc.SignInRejected("bad_subject")
    return oidc.Principal(config.issuer, claims["sub"], sid)


def end_sessions(principal):
    """End this person's Work sessions that came from that Identity session. Returns how many."""
    link = IdentityAssociation.objects.using("default").filter(
        issuer=principal.issuer, subject=principal.subject).first()
    if link is None:
        return 0

    def ends(session):
        data = session.get_decoded()
        # A session that does not say which Identity session it came from ends too: better one sign-in too many.
        return data.get(SESSION_KEY) != link.pk or not principal.sid or data.get(SID_KEY, "") in ("", principal.sid)
    keys = [session.session_key for session in Session.objects.filter(user_id=str(link.user_id)) if ends(session)]
    return Session.objects.filter(session_key__in=keys).delete()[0]
