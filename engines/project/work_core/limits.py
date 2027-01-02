# SPDX-License-Identifier: AGPL-3.0-only
"""Request limits counted in PostgreSQL, so they are exact across processes and need no extra service."""
import ipaddress
import math
import time

from django.conf import settings
from django.db import connection
from django.utils.crypto import salted_hmac

# scope: (requests, seconds). Sign-in and sign-out scopes count per network address, identity_keys for all of Work,
# the others per account.
DEFAULTS = {"session": (240, 60), "sign_in": (20, 600), "callback": (40, 600),
            "identity_sign_out": (600, 60), "identity_keys": (6, 60), "report": (5, 3600), "read": (300, 60), "write": (60, 60)}


class RateLimited(Exception):
    def __init__(self, retry_after):
        super().__init__("Too many requests")
        self.retry_after = retry_after


def _address(raw):
    try:
        address = ipaddress.ip_address((raw or "").strip())
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def client_address(request):
    """The nearest address not in WORK_TRUSTED_PROXIES. A forwarded header from anyone else is ignored.

    One IPv6 customer usually holds a whole /64, so those addresses count together.
    """
    trusted = [ipaddress.ip_network(network) for network in getattr(settings, "WORK_TRUSTED_PROXIES", ())]
    address = _address(request.META.get("REMOTE_ADDR"))
    hops = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")
    while address is not None and hops and any(address in network for network in trusted):
        earlier = _address(hops.pop())
        if earlier is None:
            break
        address = earlier
    if address is None:
        return "unknown"
    return str(ipaddress.ip_network((address, 64), strict=False) if address.version == 6 else address)


def hit(scope, subject):
    """Count one request and raise RateLimited once the scope's limit is passed."""
    limit, seconds = {**DEFAULTS, **getattr(settings, "WORK_RATE_LIMITS", {})}[scope]
    now = time.time()
    start = int(now // seconds * seconds)
    key = salted_hmac("work.rate", f"{scope}:{subject}", algorithm="sha256").hexdigest()
    with connection.cursor() as cursor:
        cursor.execute("""
            INSERT INTO work_ledger_ratewindow AS w (key, window_start, expires_at, count) VALUES (%s, %s, %s, 1)
            ON CONFLICT (key) DO UPDATE SET window_start = EXCLUDED.window_start, expires_at = EXCLUDED.expires_at,
                count = CASE WHEN w.window_start = EXCLUDED.window_start THEN LEAST(w.count + 1, 1000000) ELSE 1 END
            RETURNING count""", [key, start, start + seconds])
        count = cursor.fetchone()[0]
        if count == 1:
            # Each new window clears some finished ones, so the table needs no scheduled cleanup.
            cursor.execute("""
                DELETE FROM work_ledger_ratewindow WHERE key IN (
                    SELECT key FROM work_ledger_ratewindow WHERE expires_at < %s LIMIT 100 FOR UPDATE SKIP LOCKED)""",
                           [int(now)])
    if count > limit:
        raise RateLimited(max(1, math.ceil(start + seconds - now)))
