# SPDX-License-Identifier: AGPL-3.0-only
from django.urls import include, path

from . import views

urlpatterns = [
    path("fixture/v1/session/", views.status),
    path("fixture/v1/sign-in/", views.page, name="work-sign-in-page"),
    path("fixture/v1/assets/<str:name>", views.asset, name="work-asset"),
    path("fixture/v1/work.webmanifest", views.manifest, name="work-manifest"),
    path("favicon.ico", views.favicon, name="work-favicon"),
    path("fixture/v1/session/sign-in/", views.sign_in, name="work-sign-in"),
    path("fixture/v1/session/callback/", views.callback),
    path("fixture/v1/session/sign-out/", views.sign_out, name="work-sign-out"),
    path("fixture/v1/session/identity-sign-out/", views.identity_sign_out, name="work-identity-sign-out"),
    path("", include("work_web.urls")),
    path("", include("work_core.test_urls")),
]
