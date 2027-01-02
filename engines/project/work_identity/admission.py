# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit admission and revocation. A sign-in never creates an account or an association."""
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from plane.db.models import Session, Workspace, WorkspaceMember

from work_core.personal import ensure_personal_space

from .association import valid_principal
from .models import IdentityAssociation

# The engine needs an address for every account. This ending can never receive mail, and Work never shows it.
NO_EMAIL = "@none.invalid"


@transaction.atomic
def admit(user_id, issuer, subject):
    """Link one existing ordinary account to one Identity subject. Never relinks silently."""
    if not valid_principal(issuer, subject):
        raise ValidationError("Invalid issuer or subject")
    user = get_user_model().objects.select_for_update().filter(
        pk=user_id, is_active=True, is_bot=False, is_staff=False, is_superuser=False).first()
    if user is None:
        raise ValidationError("An active, ordinary Work account is required")
    current = IdentityAssociation.objects.filter(user=user).first()
    if current is not None and (current.issuer, current.subject) != (issuer, subject):
        raise ValidationError("This account is linked to a different Identity subject")
    try:
        with transaction.atomic():
            IdentityAssociation.objects.update_or_create(
                user=user, defaults={"issuer": issuer, "subject": subject, "enabled": True})
    except IntegrityError:
        raise ValidationError("This Identity subject is linked to a different account") from None


@transaction.atomic
def revoke(user_id):
    """Disable the link and end every session the account has. Returns the number of sessions ended."""
    if not IdentityAssociation.objects.filter(user_id=user_id).update(enabled=False):
        raise ValidationError("This account has no Identity link")
    return Session.objects.filter(user_id=str(user_id)).delete()[0]


def _words(text, longest):
    text = " ".join(text.split())
    if not text or len(text) > longest or not text.isprintable():
        raise ValidationError("A name needs 1 to %d ordinary characters" % longest)
    return text


@transaction.atomic
def welcome(name, issuer, subject, *, workspace="", time_zone="UTC"):
    """Make the Work account of one person Identity already knows, and let them in. Only whoever runs the server can.

    The account has no password and no real email address: Identity alone signs the person in. With a workspace, the person
    joins the one with that name; the first person in a new one looks after it.
    """
    from work_ledger.models import PersonalSpace
    name_in_engine = uuid4().hex
    person = get_user_model()(username=name_in_engine, email=name_in_engine + NO_EMAIL, display_name=_words(name, 60), user_timezone=time_zone)
    person.set_unusable_password()
    if time_zone not in dict(person.USER_TIMEZONE_CHOICES):
        raise ValidationError("Unknown time zone")
    person.save()
    admit(person.pk, issuer, subject)
    ensure_personal_space(person)
    if workspace:
        workspace = _words(workspace, 80)
        found = list(Workspace.objects.select_for_update().filter(name=workspace).exclude(
            pk__in=PersonalSpace.objects.values("workspace_id"))[:2])
        if len(found) > 1:
            raise ValidationError("More than one workspace has this name")
        home = found[0] if found else Workspace(name=workspace, slug=f"work-{uuid4().hex[:24]}", owner=person)
        if not found:
            home.save(created_by_id=person.pk)
        WorkspaceMember(workspace=home, member=person, role=15 if found else 20).save(created_by_id=person.pk)
    return person
