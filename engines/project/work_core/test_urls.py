# SPDX-License-Identifier: AGPL-3.0-only
from django.urls import path
from .api import Items, ItemDetail
urlpatterns = [
    path('fixture/v1/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/items/', Items.as_view()),
    path('fixture/v1/workspaces/<uuid:workspace_id>/projects/<uuid:project_id>/items/<uuid:item_id>/', ItemDetail.as_view()),
]
