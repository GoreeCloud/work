# SPDX-License-Identifier: AGPL-3.0-only
"""Every address that a person's browser uses."""
from django.urls import include, path

from . import views

urlpatterns = [
    path("session/", views.status),
    path("sign-in/", views.page, name="work-sign-in-page"),
    path("assets/<str:name>", views.asset, name="work-asset"),
    path("work.webmanifest", views.manifest, name="work-manifest"),
    path("favicon.ico", views.favicon, name="work-favicon"),
    path("session/sign-in/", views.sign_in, name="work-sign-in"),
    path("session/callback/", views.callback),
    path("session/sign-out/", views.sign_out, name="work-sign-out"),
    path("session/identity-sign-out/", views.identity_sign_out, name="work-identity-sign-out"),
    path("", include("work_web.urls")),
]
