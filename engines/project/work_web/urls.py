# SPDX-License-Identifier: AGPL-3.0-only
from django.urls import path, register_converter

from . import pages, personal, screens


class Action:
    regex = "|".join(("finish", "reopen", *screens.FIELDS))
    to_python = to_url = staticmethod(str)


register_converter(Action, "work_action")
urlpatterns = [
    path("fixture/v1/", screens.start, name="work-start"),
    path("fixture/v1/your-work/", screens.yours, name="work-yours"),
    path("fixture/v1/drafts/", screens.drafts, name="work-drafts"),
    path("fixture/v1/projects/", screens.projects, name="work-projects"),
    path("fixture/v1/projects/new/", personal.new_project, name="work-new-project"),
    path("fixture/v1/projects/<uuid:project_id>/", screens.project, name="work-project"),
    path("fixture/v1/projects/<uuid:project_id>/details/", personal.project_details, name="work-project-details"),
    path("fixture/v1/projects/<uuid:project_id>/steps/", personal.project_steps, name="work-steps"),
    path("fixture/v1/search/", pages.unlogged_query(screens.search), name="work-search"),
    path("fixture/v1/guide/", personal.guide, name="work-guide"),
    path("fixture/v1/tips/", personal.tips, name="work-tips"),
    path("fixture/v1/settings/", personal.setting, name="work-settings"),
    path("fixture/v1/settings/<slug:section>/", personal.setting, name="work-setting"),
    path("fixture/v1/items/", screens.add, name="work-add"),
    path("fixture/v1/items/<uuid:item_id>/<work_action:action>/", screens.act, name="work-act"),
    path("fixture/v1/offline/", screens.offline, name="work-offline"),
    path("fixture/v1/worker.js", screens.worker, name="work-worker"),
]
