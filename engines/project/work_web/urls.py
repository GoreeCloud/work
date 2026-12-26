# SPDX-License-Identifier: AGPL-3.0-only
from django.urls import path, register_converter

from . import screens


class Action:
    regex = "finish|reopen|facts|words|step|move"
    to_python = to_url = staticmethod(str)


register_converter(Action, "work_action")
urlpatterns = [
    path("fixture/v1/", screens.start, name="work-start"),
    path("fixture/v1/today/", screens.today, name="work-today"),
    path("fixture/v1/inbox/", screens.inbox, name="work-inbox"),
    path("fixture/v1/upcoming/", screens.upcoming, name="work-upcoming"),
    path("fixture/v1/projects/", screens.projects, name="work-projects"),
    path("fixture/v1/projects/<uuid:project_id>/", screens.project, name="work-project"),
    path("fixture/v1/tasks/", screens.add, name="work-add"),
    path("fixture/v1/tasks/<uuid:item_id>/<work_action:action>/", screens.act, name="work-act"),
    path("fixture/v1/offline/", screens.offline, name="work-offline"),
    path("fixture/v1/worker.js", screens.worker, name="work-worker"),
]
