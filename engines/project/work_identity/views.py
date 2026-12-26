# SPDX-License-Identifier: AGPL-3.0-only
"""Sign-in, sign-out and session status. Fixture-only routes; see login_urls.py."""
import logging

from django.conf import settings
from django.contrib.auth import login, logout
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.middleware.csrf import get_token
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST, require_safe
from work_core.limits import RateLimited, client_address, hit
from work_core.personal import ensure_personal_space
from work_web import pages

from . import oidc
from .association import find_association
from .sessions import SESSION_KEY, SESSION_SECONDS

log = logging.getLogger(__name__)


class SeeOther(HttpResponseRedirect):
    status_code = 303


def error(request, code, status):
    """A person's browser goes back to the sign-in page, which explains; a program gets JSON.

    Leaving the callback address also removes the one-time code from the address bar.
    """
    if pages.wanted(request):
        return SeeOther(pages.address(code))
    return JsonResponse({"error": code}, status=status)


def _enabled(scope, limited=error):
    """Fixture gate, then a limit per network address, because nobody is signed in yet."""
    def decorate(view):
        def wrapped(request):
            if not getattr(settings, "WORK_IDENTITY_FIXTURE_ENABLED", False):
                return JsonResponse({"error": "unavailable"}, status=404)
            try:
                hit(scope, client_address(request))
            except RateLimited as reached:
                response = limited(request, "rate_limited", 429)
                response["Retry-After"] = str(reached.retry_after)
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
    if pages.wanted(request) and request.user.is_authenticated:
        return SeeOther(reverse("work-today") + "?notice=expired")
    return error(request, "csrf_failed", 403)


def _page(request, notice, status=200):
    return pages.sign_in_page(request, notice=notice, status=status)


@_enabled("session", limited=_page)
@require_safe
def page(request):
    return _page(request, request.GET.get("notice", ""))


def _public(view):
    """The page's files need no sign-in and hold nothing private, but stay behind the fixture gate."""
    def wrapped(request, **kwargs):
        if not getattr(settings, "WORK_IDENTITY_FIXTURE_ENABLED", False):
            return JsonResponse({"error": "unavailable"}, status=404)
        return view(**kwargs)
    return require_safe(wrapped)


asset, favicon, manifest = _public(pages.asset), _public(pages.favicon), _public(pages.manifest)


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
        return error(request, "already_signed_in", 409)
    if set(request.POST) - {"csrfmiddlewaretoken", "fresh"} or request.POST.get("fresh", "1") != "1":
        return error(request, "invalid_input", 400)
    try:
        return SeeOther(oidc.begin(request.session, fresh="fresh" in request.POST))
    except oidc.SignInUnavailable as problem:
        log.warning("Identity sign-in unavailable: %s", problem)
        return error(request, "identity_unavailable", 503)


@_unlogged_query
@_enabled("callback")
@require_GET
def callback(request):
    if request.user.is_authenticated:
        return error(request, "already_signed_in", 409)
    try:
        principal = oidc.finish(request.session, request.GET)
    except oidc.SignInUnavailable as problem:
        log.warning("Identity sign-in unavailable: %s", problem)
        return error(request, "identity_unavailable", 503)
    except oidc.SignInRejected as problem:
        log.warning("Identity sign-in rejected: %s", problem)
        return error(request, "sign_in_failed", 400)
    link = find_association(principal.issuer, principal.subject)
    if link is None:
        # Identity knows this person; Work has not admitted them. No account is created.
        return error(request, "not_admitted", 403)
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
    return SeeOther(pages.address("signed_out")) if pages.wanted(request) else HttpResponse(status=204)
