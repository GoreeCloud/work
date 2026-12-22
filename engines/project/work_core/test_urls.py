# SPDX-License-Identifier: AGPL-3.0-only
from django.urls import path
from .api import ItemDetail, ItemPromotion, Items, WorkspaceAgenda

_WORKSPACE = 'fixture/v1/workspaces/<uuid:workspace_id>/'
_ITEMS = _WORKSPACE + 'projects/<uuid:project_id>/items/'
urlpatterns = [
    path(_WORKSPACE + 'agenda/', WorkspaceAgenda.as_view()),
    path(_ITEMS, Items.as_view()),
    path(_ITEMS + '<uuid:item_id>/', ItemDetail.as_view()),
    path(_ITEMS + '<uuid:item_id>/promotion/', ItemPromotion.as_view()),
]
