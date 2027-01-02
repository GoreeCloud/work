# SPDX-License-Identifier: AGPL-3.0-only
"""The pages and the internal JSON contract together, for tests only."""
from django.urls import include, path

urlpatterns = [path("", include("work_identity.page_urls")), path("", include("work_core.test_urls"))]
