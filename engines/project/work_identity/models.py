# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit account associations; never create accounts or grant access."""
from django.conf import settings
from django.db import models
from django.db.models import Q


class IdentityAssociation(models.Model):
    # PostgreSQL C collation preserves exact identity comparisons.
    issuer = models.CharField(max_length=512, db_collation="C")
    subject = models.CharField(max_length=255, db_collation="C")
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                related_name="work_identity_association")
    enabled = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["issuer", "subject"], name="work_identity_principal_unique"),
            models.CheckConstraint(condition=~Q(issuer="") & ~Q(subject=""),
                                   name="work_identity_principal_nonempty"),
        ]
