# SPDX-License-Identifier: AGPL-3.0-only
"""Work's sign-in page and the files that all of its pages use. The sign-in page has no scripts; nothing comes from other sites."""
import hashlib
import json
from collections import namedtuple
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.template import Context, Engine
from django.urls import reverse
from work_identity import oidc

_HERE = Path(__file__).parent
# Exact files from the published GoreeCloud UI 1.1.0 archive. Replace them together, never edit them.
GC_UI = {name: digest for digest, name in (
    ("ce3a5dacbce5d6bd380f83e94b56fd191f5a2db45f7adb3289645c7e6e078bbc", "tokens.css"),
    ("5b5648ff50e8a792f233527f6ccc345fc0d36253221d099af1980787a7fab491", "components.css"))}
# Exact files from GoreeCloud/brand-assets products/work, approved by the founder on December 26, 2026.
ICONS = {"app-icon.svg": "dd4fe1d313715de3b5c5719847966e42298fbe83d1964723674d61332fdfe266", "icon-192.png": "e4b0b51ed9aab5bf20051b27c7a9ebba3db5c7b9b2dda9a0beb2afd08723cb72",
         "icon-512.png": "9a7f5e59b921099e5362a78040b41292ecf17ae8e7f712f52eb349b27751c8d7", "favicon.ico": "c60d827ac4c05d31980b8a6e7a33a741f5df0c4cec5373d108b186ba3c5d07bf"}
TYPES = {".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
         ".woff2": "font/woff2", ".js": "text/javascript; charset=utf-8"}


def _load():
    """Every file under a name that changes with its content, so browsers may keep it for good."""
    files, names = {}, {}
    for path in [*(_HERE / "assets/work" / name for name in ICONS), _HERE / "assets/inter/inter.woff2",
                 *(_HERE / "assets/gc-ui-1.1.0" / name for name in GC_UI), *(_HERE / "assets" / name for name in ("work.css", "screens.css", "work.js"))]:
        content = path.read_bytes()
        if path.name == "work.css":
            content = content.replace(b'"inter.woff2"', f'"{names["inter.woff2"]}"'.encode())
        names[path.name] = f"{path.stem}.{hashlib.sha256(content).hexdigest()[:16]}{path.suffix}"
        files[names[path.name]] = content
    return files, names


FILES, NAMES = _load()
_TEMPLATE = Engine(dirs=[_HERE / "templates"]).get_template("sign_in.html")

Notice = namedtuple("Notice", "lead text calm", defaults=(False,))
_NOTICES = {
    "not_admitted": Notice("You don’t have access to Work yet.", "Ask the person who runs this server to add you."),
    "identity_unavailable": Notice("Sign-in isn’t available right now.", "Try again in a few minutes."),
    "rate_limited": Notice("Too many tries.", "Wait a few minutes, then try again."),
    "csrf_failed": Notice("This page was open too long.", "Try again."),
    "sign_in_failed": Notice("That sign-in didn’t finish.", "Try again."),
    "invalid_input": Notice("That sign-in didn’t finish.", "Try again."),
    "signed_out": Notice("", "You may still be signed in to Identity on this device.", True),
}


def wanted(request):
    """True for a person's browser, false for a program, which keeps getting JSON."""
    return "text/html" in request.headers.get("Accept", "")


def address(notice=""):
    return reverse("work-sign-in-page") + (f"?notice={notice}" if notice else "")


def unlogged_query(view):
    """Hide an address's query from request logging, where it holds something private."""
    def wrapped(request):
        request.GET  # Parse before clearing; Django caches the result.
        request.META["QUERY_STRING"] = ""
        return view(request)
    return wrapped


def asset_url(name):
    return reverse("work-asset", args=[NAMES[name]])


def scope():
    """The part of the site that belongs to the installed app."""
    return reverse("work-start")


def worker():
    """The service worker, or one that removes itself from every device when WORK_APP_WITHDRAWN is set."""
    if getattr(settings, "WORK_APP_WITHDRAWN", False):
        return (_HERE / "assets/withdrawn.js").read_text()
    kept = [reverse("work-offline"), *(asset_url(name) for name in NAMES if name not in ("favicon.ico", "icon-512.png"))]
    version = hashlib.sha256("".join([*FILES, *(path.read_text() for path in sorted((_HERE / "templates").glob("*.html")))]).encode()).hexdigest()[:16]
    values = {"VERSION": version, "OFFLINE": reverse("work-offline"), "KEPT": kept, "NEVER": [reverse("work-sign-in-page"), reverse("work-start") + "session/"]}
    return f"const WORK = {json.dumps(values)};\n" + (_HERE / "assets/worker.js").read_text()


def sign_in_page(request, *, notice="", status=200):
    try:
        issuer = urlsplit(oidc.load_config().issuer)
        available, identity = True, f" {issuer.scheme}://{issuer.netloc}"
    except oidc.SignInUnavailable:
        available, identity = False, ""
    signed_in = request.user.is_authenticated
    if not signed_in and not available:
        notice = "identity_unavailable"
    heading = "You’re signed in" if signed_in else "You’re signed out" if notice == "signed_out" else "Sign in to Work"
    response = HttpResponse(_TEMPLATE.render(Context({
        "heading": heading, "signed_in": signed_in, "available": available,
        "name": signed_in and (request.user.display_name or request.user.email),
        # Only fixed messages: the address can choose one, but can never supply its words.
        "notice": None if signed_in else _NOTICES.get(notice),
        "offer_other": available and notice in ("not_admitted", "signed_out"),
        "home": reverse("work-today"), "sign_in": reverse("work-sign-in"), "sign_out": reverse("work-sign-out"),
        "sheets": [asset_url(name) for name in (*GC_UI, "work.css")], "icon": asset_url("app-icon.svg"),
        "touch_icon": asset_url("icon-192.png"), "favicon": reverse("work-favicon"), "manifest": reverse("work-manifest"),
        "csrf_token": get_token(request)})), status=status)
    # Browsers apply form-action to the redirect after a form too, so Identity's origin must be listed.
    response["Content-Security-Policy"] = (f"default-src 'none'; style-src 'self'; img-src 'self'; font-src 'self'; manifest-src 'self'; form-action 'self'{identity}; "
                                           "base-uri 'none'; frame-ancestors 'none'")
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Frame-Options"] = "DENY"
    response["Referrer-Policy"] = "same-origin"
    response["Cross-Origin-Opener-Policy"] = "same-origin"
    return response


def asset(name):
    if name not in FILES:
        return HttpResponse(status=404)
    response = HttpResponse(FILES[name], content_type=TYPES[Path(name).suffix])
    response["Cache-Control"] = "public, max-age=31536000, immutable"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def favicon():
    """The fixed address that browsers and password managers try first."""
    response = asset(NAMES["favicon.ico"])
    response["Cache-Control"] = "public, max-age=86400"
    return response


def manifest():
    response = JsonResponse({
        "name": "Work", "short_name": "Work", "description": "Your entire life and work, organized.", "id": "/",
        "start_url": reverse("work-start"), "scope": scope(), "display": "standalone", "background_color": "#FFFFFF", "theme_color": "#8FD3F4",
        "icons": [{"src": asset_url(f"icon-{size}.png"), "sizes": f"{size}x{size}", "type": "image/png"} for size in (192, 512)],
    }, content_type="application/manifest+json")
    response["Cache-Control"] = "public, max-age=86400"
    return response
