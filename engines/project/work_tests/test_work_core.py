# SPDX-License-Identifier: AGPL-3.0-only
from datetime import date, datetime
from uuid import uuid4
import pytest
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from plane.db.models import Issue, Project, ProjectMember, State, User, Workspace, WorkspaceMember
from work_core.service import capture, read, inbox, CaptureConflict

pytestmark = pytest.mark.django_db

@pytest.fixture
def scope(settings):
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED=True
    user=User.objects.create(email="work-fixture@example.invalid", username="work-fixture", is_active=True)
    workspace=Workspace.objects.create(name="Fixture", slug="work-core-fixture", owner=user)
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=20)
    project=Project.objects.create(name="Inbox", identifier="INBOX", workspace=workspace, network=0)
    ProjectMember.objects.create(project=project, member=user, role=20)
    State.objects.create(project=project, name="Todo", color="#60646C", default=True, group="unstarted")
    return user, workspace, project

def args(scope):
    u,w,p=scope
    return u,w.pk,p.pk

def test_capture_read_inbox_same_identity(scope):
    token=uuid4()
    item=capture(*args(scope), token, "  Plan dinner  ", due_date=date(2026,12,14), priority="high")
    assert item.title=="Plan dinner"
    assert capture(*args(scope),token,"Plan dinner",due_date=date(2026,12,14),priority="high")==item
    assert read(*args(scope),item.id)==item
    assert inbox(*args(scope))==((item,),False)
    assert Issue.objects.filter(pk=item.id).count()==1
    assert Issue.objects.get(pk=item.id).created_by_id==scope[0].pk

def test_changed_retry_conflicts(scope):
    t=uuid4()
    capture(*args(scope),t,"First")
    with pytest.raises(CaptureConflict):
        capture(*args(scope),t,"Different")
    assert Issue.objects.filter(project=scope[2]).count()==1

def test_cross_project_denied(scope):
    u,w,p=scope
    other=Project.objects.create(name="Other",identifier="OTHER",workspace=w,network=0)
    with pytest.raises(PermissionDenied):
        inbox(u,w.pk,other.pk)
    with pytest.raises(PermissionDenied):
        capture(u,w.pk,other.pk,uuid4(),"Not allowed")

def test_cross_workspace_denied(scope):
    with pytest.raises(PermissionDenied):
        inbox(scope[0],uuid4(),scope[2].pk)

def test_guest_and_inactive_membership_denied(scope):
    u,w,p=scope
    ProjectMember.objects.filter(project=p,member=u).update(role=5)
    with pytest.raises(PermissionDenied):
        inbox(*args(scope))
    ProjectMember.objects.filter(project=p,member=u).update(role=20,is_active=False)
    with pytest.raises(PermissionDenied):
        inbox(*args(scope))

def test_workspace_revocation_denied(scope):
    u,w,p=scope
    WorkspaceMember.objects.filter(workspace=w,member=u).update(is_active=False)
    with pytest.raises(PermissionDenied):
        inbox(*args(scope))

def test_item_from_other_project_not_visible(scope):
    u,w,p=scope
    other=Project.objects.create(name="Other",identifier="OTHER",workspace=w,network=0)
    ProjectMember.objects.create(project=other,member=u,role=20)
    State.objects.create(project=other,name="Todo",color="#60646C",default=True,group="unstarted")
    item=capture(u,w.pk,other.pk,uuid4(),"Other")
    with pytest.raises(ObjectDoesNotExist):
        read(*args(scope),item.id)

def test_archived_item_cannot_be_recreated(scope):
    token=uuid4()
    item=capture(*args(scope),token,"Archived")
    Issue.objects.filter(pk=item.id).update(archived_at=date(2026,12,14))
    with pytest.raises(CaptureConflict):
        capture(*args(scope),token,"Archived")
    assert inbox(*args(scope))==((),False)

@pytest.mark.parametrize("title,kwargs",[("",{}),("x"*256,{}),("valid",{"priority":"unknown"}),("valid",{"due_date":datetime(2026,12,14)})])
def test_invalid_capture(scope,title,kwargs):
    with pytest.raises(ValidationError):
        capture(*args(scope),uuid4(),title,**kwargs)
    assert not Issue.objects.filter(project=scope[2]).exists()

def test_fixture_disabled(scope,settings):
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED=False
    with pytest.raises(PermissionDenied):
        inbox(*args(scope))

def test_inbox_reports_truncation(scope):
    capture(*args(scope),uuid4(),"One")
    capture(*args(scope),uuid4(),"Two")
    rows,more=inbox(*args(scope),limit=1)
    assert len(rows)==1 and more
    with pytest.raises(ValidationError):
        inbox(*args(scope),limit=101)

def test_soft_deleted_capture_conflicts(scope):
    from django.utils import timezone
    token=uuid4()
    item=capture(*args(scope),token,"Deleted")
    Issue.objects.filter(pk=item.id).update(deleted_at=timezone.now())
    with pytest.raises(CaptureConflict):
        capture(*args(scope),token,"Deleted")
    with pytest.raises(ObjectDoesNotExist):
        read(*args(scope),item.id)


def test_disabled_account_rechecked(scope):
    User.objects.filter(pk=scope[0].pk).update(is_active=False)
    with pytest.raises(PermissionDenied):
        capture(*args(scope),uuid4(),"Denied")


def test_completed_excluded_from_inbox(scope):
    item=capture(*args(scope),uuid4(),"Done")
    state=State.objects.create(project=scope[2],name="Done",color="#60646C",group="completed")
    Issue.objects.filter(pk=item.id).update(state=state)
    assert read(*args(scope),item.id).state=="completed"
    assert inbox(*args(scope))==((),False)


@pytest.mark.django_db(transaction=True)
def test_concurrent_retry_single_record(scope):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from django.db import close_old_connections, connections
    u,w,p=scope
    token=uuid4()
    gate=Barrier(2)
    def attempt():
        close_old_connections()
        try:
            actor=User.objects.get(pk=u.pk)
            gate.wait(timeout=5)
            return capture(actor,w.pk,p.pk,token,"Concurrent")
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs=[pool.submit(attempt) for _ in range(2)]
        first,second=[job.result(timeout=15) for job in jobs]
    assert first==second
    assert Issue.objects.filter(project=p).count()==1
