# SPDX-License-Identifier: AGPL-3.0-only
from django.urls import path, register_converter

from . import pages, personal, plans, screens


class Action:
    regex = "|".join(("finish", "reopen", *screens.FIELDS))
    to_python = to_url = staticmethod(str)


register_converter(Action, "work_action")
urlpatterns = [
    path("", screens.start, name="work-start"),
    path("your-work/", screens.yours, name="work-yours"),
    path("drafts/", screens.drafts, name="work-drafts"),
    path("projects/", screens.projects, name="work-projects"),
    path("projects/new/", personal.new_project, name="work-new-project"),
    path("projects/<uuid:project_id>/", screens.project, name="work-project"),
    path("projects/<uuid:project_id>/details/", personal.project_details, name="work-project-details"),
    path("projects/<uuid:project_id>/steps/", personal.project_steps, name="work-steps"),
    path("projects/<uuid:project_id>/cycles/", plans.cycles, name="work-cycles"),
    path("projects/<uuid:project_id>/cycles/<uuid:cycle_id>/", plans.cycles, name="work-cycle"),
    path("projects/<uuid:project_id>/modules/", plans.modules, name="work-modules"),
    path("projects/<uuid:project_id>/modules/<uuid:module_id>/", plans.modules, name="work-module"),
    path("projects/<uuid:project_id>/views/", plans.views, name="work-views"),
    path("projects/<uuid:project_id>/plan/", plans.plan, name="work-plan"),
    path("search/", pages.unlogged_query(screens.search), name="work-search"),
    path("guide/", personal.guide, name="work-guide"),
    path("tips/", personal.tips, name="work-tips"),
    path("settings/", personal.setting, name="work-settings"),
    path("settings/<slug:section>/", personal.setting, name="work-setting"),
    path("items/", screens.add, name="work-add"),
    path("items/<uuid:item_id>/<work_action:action>/", screens.act, name="work-act"),
    path("offline/", screens.offline, name="work-offline"),
    path("worker.js", screens.worker, name="work-worker"),
]
