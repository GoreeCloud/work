# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit admission and revocation. A sign-in never creates an account or an association."""
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from plane.db.models import Session

from .association import valid_principal
from .models import IdentityAssociation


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
