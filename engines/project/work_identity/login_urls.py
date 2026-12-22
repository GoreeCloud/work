# SPDX-License-Identifier: AGPL-3.0-only
from django.urls import include, path

from . import views

urlpatterns = [
    path("fixture/v1/session/", views.status),
    path("fixture/v1/session/sign-in/", views.sign_in),
    path("fixture/v1/session/callback/", views.callback),
    path("fixture/v1/session/sign-out/", views.sign_out),
    path("", include("work_core.test_urls")),
]
