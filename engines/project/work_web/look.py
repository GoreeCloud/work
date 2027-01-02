# SPDX-License-Identifier: AGPL-3.0-only
"""How Work looks in this browser. Kept in one cookie of fixed words, so each device has its own look."""
from dataclasses import dataclass

THEMES = {"auto": "Like this device", "light": "Light", "dark": "Dark"}
COOKIE = "work_look"


@dataclass(frozen=True)
class Look:
    theme: str = "auto"
    glass: bool = True
    movement: bool = True


def read(request):
    """Anything but the fixed words counts as no choice."""
    theme, _, rest = request.COOKIES.get(COOKIE, "").partition(".")
    if theme in THEMES and rest in ("11", "10", "01", "00"):
        return Look(theme, rest[0] == "1", rest[1] == "1")
    return Look()


def write(response, theme, glass, movement):
    theme = theme if theme in THEMES else "auto"
    # Scripts may read it: the offline page is the same for everyone and takes its look from here.
    response.set_cookie(COOKIE, f"{theme}.{int(glass)}{int(movement)}", max_age=365 * 24 * 3600, secure=True, samesite="Lax", path="/")
