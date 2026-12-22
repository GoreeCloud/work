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


from work_core.service import edit, inbox_page, EditConflict, InboxCursor


def test_edit_preserves_identity_creator_and_advances_version(scope):
    original=capture(*args(scope),uuid4(),"Original",due_date=date(2026,12,14))
    updated=edit(*args(scope),original.id,expected_version=original.version,title=" Updated ",priority="urgent",due_date=None)
    assert updated.id==original.id and updated.title=="Updated"
    assert updated.priority=="urgent" and updated.due_date is None
    assert updated.version>original.version and read(*args(scope),original.id)==updated
    row=Issue.objects.get(pk=original.id)
    assert row.created_by_id==row.updated_by_id==scope[0].pk
    assert edit(*args(scope),updated.id,expected_version=updated.version,title="Updated")==updated


def test_stale_edit_never_overwrites(scope):
    original=capture(*args(scope),uuid4(),"First")
    current=edit(*args(scope),original.id,expected_version=original.version,title="Second")
    with pytest.raises(EditConflict):
        edit(*args(scope),original.id,expected_version=original.version,title="Stale")
    assert read(*args(scope),original.id)==current


def test_state_transition_completion_and_reopen(scope):
    original=capture(*args(scope),uuid4(),"Finish")
    done=State.objects.create(project=scope[2],name="Done",color="#60646C",group="completed")
    updated=edit(*args(scope),original.id,expected_version=original.version,state_id=done.pk)
    assert updated.state=="completed" and Issue.objects.get(pk=original.id).completed_at is not None
    assert inbox_page(*args(scope))==((),None)
    todo=State.objects.get(project=scope[2],default=True)
    reopened=edit(*args(scope),original.id,expected_version=updated.version,state_id=todo.pk)
    assert reopened.state=="unstarted" and Issue.objects.get(pk=original.id).completed_at is None
    assert inbox_page(*args(scope))==((reopened,),None)


def test_edit_rejects_foreign_state(scope):
    item=capture(*args(scope),uuid4(),"One")
    other=Project.objects.create(workspace=scope[1],name="Other",identifier="OTHER")
    state=State.objects.create(project=other,name="Done",color="#60646C",group="completed")
    with pytest.raises(ValidationError):
        edit(*args(scope),item.id,expected_version=item.version,state_id=state.pk)
    assert read(*args(scope),item.id)==item


@pytest.mark.parametrize("changes",[{"title":""},{"priority":"wrong"},{"due_date":datetime(2026,12,14)},{"state_id":"bad"}])
def test_edit_invalid_fields_atomic(scope,changes):
    item=capture(*args(scope),uuid4(),"One")
    with pytest.raises(ValidationError):
        edit(*args(scope),item.id,expected_version=item.version,**changes)
    assert read(*args(scope),item.id)==item


def test_edit_revocation(scope):
    item=capture(*args(scope),uuid4(),"One")
    ProjectMember.objects.filter(project=scope[2],member=scope[0]).update(is_active=False)
    with pytest.raises(PermissionDenied):
        edit(*args(scope),item.id,expected_version=item.version,title="Denied")


def test_paging_tied_dates_and_new_insert(scope):
    items=[capture(*args(scope),uuid4(),str(i)) for i in range(5)]
    Issue.objects.filter(project=scope[2]).update(created_at=items[0].version)
    first,cursor=inbox_page(*args(scope),limit=2)
    newest=capture(*args(scope),uuid4(),"Newest")
    second,cursor=inbox_page(*args(scope),limit=2,after=cursor)
    last,cursor=inbox_page(*args(scope),limit=2,after=cursor)
    ids=[item.id for item in (*first,*second,*last)]
    assert ids==sorted(item.id for item in items)
    assert cursor is None and newest.id not in ids


def test_paging_rejects_mismatched_cursor(scope):
    capture(*args(scope),uuid4(),"First")
    capture(*args(scope),uuid4(),"Second")
    _,cursor=inbox_page(*args(scope),limit=1)
    bad=InboxCursor(uuid4(),cursor.workspace_id,cursor.project_id,cursor.created_at,cursor.item_id)
    with pytest.raises(ValidationError):
        inbox_page(*args(scope),after=bad)
    with pytest.raises(ValidationError):
        inbox_page(*args(scope),limit=0)


@pytest.mark.django_db(transaction=True)
def test_concurrent_edits_one_winner(scope):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from django.db import close_old_connections, connections
    u,w,p=scope
    item=capture(*args(scope),uuid4(),"Initial")
    gate=Barrier(2)
    def attempt(title):
        close_old_connections()
        try:
            actor=User.objects.get(pk=u.pk)
            gate.wait(timeout=5)
            try:
                return edit(actor,w.pk,p.pk,item.id,expected_version=item.version,title=title)
            except EditConflict:
                return None
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs=[pool.submit(attempt,title) for title in ("First","Second")]
        results=[j.result(timeout=15) for j in jobs]
    winners=[r for r in results if r is not None]
    assert len(winners)==1 and read(*args(scope),item.id)==winners[0]


def test_original_capture_replay_after_edit(scope):
    token=uuid4()
    item=capture(*args(scope),token,"Original")
    updated=edit(*args(scope),item.id,expected_version=item.version,title="Updated")
    assert capture(*args(scope),token,"Original")==updated
    with pytest.raises(CaptureConflict):
        capture(*args(scope),token,"Updated")


def test_receipt_survives_hard_delete(scope):
    from work_ledger.models import CaptureReceipt
    token=uuid4()
    item=capture(*args(scope),token,"Deleted")
    Issue.objects.filter(pk=item.id).delete(soft=False)
    assert CaptureReceipt.objects.filter(pk=item.id).exists()
    with pytest.raises(CaptureConflict):
        capture(*args(scope),token,"Deleted")
    assert not Issue.objects.filter(pk=item.id).exists()


def test_receipt_and_item_rollback_together(scope):
    from unittest.mock import patch
    from work_ledger.models import CaptureReceipt
    token=uuid4()
    with patch.object(CaptureReceipt.objects,"create",side_effect=RuntimeError("fixture rollback")):
        with pytest.raises(RuntimeError):
            capture(*args(scope),token,"Retry")
    assert not Issue.objects.filter(project=scope[2]).exists()
    assert not CaptureReceipt.objects.exists()
    assert capture(*args(scope),token,"Retry").title=="Retry"


def test_http_capture_read_edit_replay(scope):
    from rest_framework.test import APIClient
    u,w,p=scope
    client=APIClient()
    client.force_authenticate(user=u)
    url=f'/fixture/v1/workspaces/{w.pk}/projects/{p.pk}/items/'
    body={'capture_token':str(uuid4()),'title':'Original','priority':'high'}
    response=client.post(url,body,format='json')
    assert response.status_code==200, response.data
    assert response['Cache-Control']=='no-store'
    item=response.json()
    detail=url+item['id']+'/'
    assert client.get(detail).json()==item
    updated=client.patch(detail,{'expected_version':item['version'],'title':'Updated'},format='json')
    assert updated.status_code==200,updated.data
    assert updated.json()['id']==item['id']
    assert client.post(url,body,format='json').json()==updated.json()
    assert client.patch(detail,{'expected_version':item['version'],'title':'Stale'},format='json').status_code==409
    assert client.get(url+'?limit=1').json()=={'items':[updated.json()],'has_more':False,'next_cursor':None}


def test_http_rejects_anonymous_and_scope(scope):
    from rest_framework.test import APIClient
    u,w,p=scope
    client=APIClient()
    url=f'/fixture/v1/workspaces/{w.pk}/projects/{p.pk}/items/'
    assert client.get(url).status_code in (401,403)
    client.force_authenticate(user=u)
    wrong=f'/fixture/v1/workspaces/{uuid4()}/projects/{p.pk}/items/'
    assert client.get(wrong).status_code==404
    ProjectMember.objects.filter(project=p,member=u).update(is_active=False)
    assert client.get(url).status_code==404


def test_http_strict_fields_and_revision(scope):
    from rest_framework.test import APIClient
    u,w,p=scope
    client=APIClient()
    client.force_authenticate(user=u)
    url=f'/fixture/v1/workspaces/{w.pk}/projects/{p.pk}/items/'
    assert client.post(url,{'capture_token':str(uuid4()),'title':'One','actor_id':str(u.pk)},format='json').status_code==400
    assert client.get(url+'?limit=0').status_code==400
    assert client.get(url+'?limit=1&limit=2').status_code==400
    item=capture(*args(scope),uuid4(),'One')
    detail=url+str(item.id)+'/'
    assert client.patch(detail,{'expected_version':'2026-12-14T12:00:00','title':'Bad'},format='json').status_code==400
    assert read(*args(scope),item.id)==item


def test_http_fixture_disabled(scope,settings):
    from rest_framework.test import APIClient
    u,w,p=scope
    settings.WORK_ITEM_CORE_FIXTURE_ENABLED=False
    client=APIClient()
    client.force_authenticate(user=u)
    url=f'/fixture/v1/workspaces/{w.pk}/projects/{p.pk}/items/'
    assert client.get(url).status_code==404
