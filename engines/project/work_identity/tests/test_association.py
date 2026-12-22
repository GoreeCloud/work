# SPDX-License-Identifier: AGPL-3.0-only
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError

from work_identity.association import associated_user_id
from work_identity.models import IdentityAssociation

pytestmark = pytest.mark.django_db
PERSONAL = "https://identity.example.invalid/realms/personal"
OTHER = "https://identity.example.invalid/realms/other"


def user(**kwargs):
    ident = uuid.uuid4().hex
    return get_user_model().objects.create(username=ident, email=f"{ident}@example.invalid", **kwargs)


def admit(issuer=PERSONAL, subject="example-subject", account=None, enabled=True):
    return IdentityAssociation.objects.create(issuer=issuer, subject=subject,
                                              user=account or user(), enabled=enabled)


def test_default_denies_until_explicit_admission():
    account = user()
    association = IdentityAssociation.objects.create(issuer=PERSONAL, subject="subject", user=account)
    assert associated_user_id(PERSONAL, "subject") is None
    association.enabled = True
    association.save(update_fields=["enabled"])
    assert associated_user_id(PERSONAL, "subject") == account.pk
    association.enabled = False
    association.save(update_fields=["enabled"])
    assert associated_user_id(PERSONAL, "subject") is None


def test_exact_issuer_subject_pair_not_contact_email():
    a = admit(PERSONAL, "same-subject")
    b = admit(OTHER, "same-subject")
    assert a.user_id != b.user_id
    assert associated_user_id(PERSONAL, "same-subject") == a.user_id
    assert associated_user_id(OTHER, "same-subject") == b.user_id
    assert associated_user_id(PERSONAL, "Same-subject") is None
    assert associated_user_id(PERSONAL.upper(), "same-subject") is None
    assert associated_user_id(PERSONAL, b.user.email) is None


def test_unique_pair_and_one_to_one_are_database_constraints():
    a = admit()
    with pytest.raises(IntegrityError), transaction.atomic():
        admit(account=user())
    with pytest.raises(IntegrityError), transaction.atomic():
        admit(OTHER, "another", account=a.user)
    assert IdentityAssociation.objects.count() == 1


@pytest.mark.parametrize("flag", ["is_bot", "is_staff", "is_superuser"])
def test_privileged_or_service_user_not_admitted_by_ordinary_lookup(flag):
    a = admit(account=user(**{flag: True}))
    assert associated_user_id(a.issuer, a.subject) is None


def test_inactive_account_denied_on_fresh_lookup():
    a = admit()
    assert associated_user_id(a.issuer, a.subject) == a.user_id
    get_user_model().objects.filter(pk=a.user_id).update(is_active=False)
    assert associated_user_id(a.issuer, a.subject) is None


@pytest.mark.parametrize("issuer,subject", [(None, "x"), (PERSONAL, None),
    ("", "x"), (PERSONAL, ""), (PERSONAL, " x"), (PERSONAL, "x"*256),
    ("x"*513, "x"), (PERSONAL, "x\x00")])
def test_invalid_values_do_not_resolve(issuer, subject):
    assert associated_user_id(issuer, subject) is None


def test_empty_pair_rejected_by_database():
    with pytest.raises(IntegrityError), transaction.atomic():
        admit(subject="")
    with pytest.raises(IntegrityError), transaction.atomic():
        admit(issuer="")


def test_association_does_not_grant_workspace_membership_or_delete_user():
    from plane.db.models import WorkspaceMember
    a = admit()
    assert associated_user_id(a.issuer, a.subject) == a.user_id
    assert not WorkspaceMember.objects.filter(member_id=a.user_id).exists()
    with pytest.raises(ProtectedError):
        a.user.delete()
