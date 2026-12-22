# SPDX-License-Identifier: AGPL-3.0-only
"""Sign-in, sign-out and session status. Fixture-only routes; see login_urls.py."""
import logging

from django.conf import settings
from django.contrib.auth import login, logout
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST
from work_core.limits import RateLimited, client_address, hit
from work_core.personal import ensure_personal_space

from . import oidc
from .association import find_association
from .sessions import SESSION_KEY, SESSION_SECONDS

log = logging.getLogger(__name__)


class SeeOther(HttpResponseRedirect):
    status_code = 303


def error(code, status):
    return JsonResponse({"error": code}, status=status)


def _enabled(scope):
    """Fixture gate, then a limit per network address, because nobody is signed in yet."""
    def decorate(view):
        def wrapped(request):
            if not getattr(settings, "WORK_IDENTITY_FIXTURE_ENABLED", False):
                return error("unavailable", 404)
            try:
                hit(scope, client_address(request))
            except RateLimited as limited:
                response = error("rate_limited", 429)
                response["Retry-After"] = str(limited.retry_after)
                return response
            return view(request)
        return never_cache(wrapped)
    return decorate


def _unlogged_query(view):
    """Hide the callback's query from request logging: it carries the one-time code."""
    def wrapped(request):
        request.GET  # Parse before clearing; Django caches the result.
        request.META["QUERY_STRING"] = ""
        return view(request)
    return wrapped


def csrf_failure(request, reason=""):
    return error("csrf_failed", 403)


@_enabled("session")
@require_GET
def status(request):
    try:
        oidc.load_config()
        available = True
    except oidc.SignInUnavailable:
        available = False
    return JsonResponse({"signed_in": request.user.is_authenticated, "sign_in_available": available,
                         "csrf_token": get_token(request)})


@_enabled("sign_in")
@require_POST
@csrf_protect
def sign_in(request):
    if request.user.is_authenticated:
        return error("already_signed_in", 409)
    if set(request.POST) - {"csrfmiddlewaretoken", "fresh"} or request.POST.get("fresh", "1") != "1":
        return error("invalid_input", 400)
    try:
        return SeeOther(oidc.begin(request.session, fresh="fresh" in request.POST))
    except oidc.SignInUnavailable as problem:
        log.warning("Identity sign-in unavailable: %s", problem)
        return error("identity_unavailable", 503)


@_unlogged_query
@_enabled("callback")
@require_GET
def callback(request):
    if request.user.is_authenticated:
        return error("already_signed_in", 409)
    try:
        principal = oidc.finish(request.session, request.GET)
    except oidc.SignInUnavailable as problem:
        log.warning("Identity sign-in unavailable: %s", problem)
        return error("identity_unavailable", 503)
    except oidc.SignInRejected as problem:
        log.warning("Identity sign-in rejected: %s", problem)
        return error("sign_in_failed", 400)
    link = find_association(principal.issuer, principal.subject)
    if link is None:
        # Identity knows this person; Work has not admitted them. No account is created.
        return error("not_admitted", 403)
    ensure_personal_space(link.user)
    login(request, link.user)  # Issues a new session key and CSRF token.
    request.session[SESSION_KEY] = link.pk
    request.session.set_expiry(SESSION_SECONDS)
    return SeeOther(settings.WORK_IDENTITY_LANDING)


@_enabled("session")
@require_POST
@csrf_protect
def sign_out(request):
    """Ends the Work session only. The Identity session stays, so sign_in may not ask for a password again."""
    logout(request)
    return HttpResponse(status=204)
