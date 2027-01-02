# SPDX-License-Identifier: AGPL-3.0-only
"""The private trial: the pages alone, without the internal JSON contract, and Work's own words when something is wrong."""
from .page_urls import urlpatterns  # noqa: F401

handler400 = handler404 = "work_web.screens.nothing_here"
handler500 = "work_web.screens.broken"
