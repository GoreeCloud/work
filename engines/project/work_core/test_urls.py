# SPDX-License-Identifier: AGPL-3.0-only
from django.urls import path
from .api import Agenda, ItemDetail, ItemPromotion, Items, ItemText, Spaces

_WORKSPACE = 'fixture/v1/workspaces/<uuid:workspace_id>/'
_ITEMS = _WORKSPACE + 'projects/<uuid:project_id>/items/'
urlpatterns = [
    path('fixture/v1/spaces/', Spaces.as_view()),
    path('fixture/v1/agenda/', Agenda.as_view()),
    path(_WORKSPACE + 'agenda/', Agenda.as_view()),
    path(_ITEMS, Items.as_view()),
    path(_ITEMS + '<uuid:item_id>/', ItemDetail.as_view()),
    path(_ITEMS + '<uuid:item_id>/text/', ItemText.as_view()),
    path(_ITEMS + '<uuid:item_id>/promotion/', ItemPromotion.as_view()),
]
