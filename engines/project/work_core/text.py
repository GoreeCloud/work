# SPDX-License-Identifier: AGPL-3.0-only
"""An item's text, kept in the one Issue record as escaped Markdown that no browser can run."""
import html

from django.core.exceptions import ValidationError
from django.utils.html import strip_tags

MAX_BYTES = 1024 * 1024
_OPEN, _CLOSE = '<pre data-work-source="markdown">', "</pre>"
_EMPTY = ("", "<p></p>")


def to_body(text):
    return _OPEN + html.escape(text) + _CLOSE


def from_body(body):
    """The exact text Work stored, or None for a body written by something else."""
    if body in _EMPTY:
        return ""
    if not (body.startswith(_OPEN) and body.endswith(_CLOSE)):
        return None
    return html.unescape(body[len(_OPEN):-len(_CLOSE)])


def readable(body):
    """The text and its format. A formatted body is reduced to plain words, for reading only."""
    text = from_body(body)
    return (text, "markdown") if text is not None else (html.unescape(strip_tags(body)), "plain")


def checked(text):
    if not isinstance(text, str) or "\0" in text:
        raise ValidationError("Invalid text")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise ValidationError("Invalid text") from error
    if size > MAX_BYTES:
        raise ValidationError("Text is too long")
    return text
