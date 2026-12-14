# SPDX-License-Identifier: AGPL-3.0-only
from django.db import models

class CaptureReceipt(models.Model):
    # Deliberately no cascading foreign key: an item deletion must not allow replay.
    item_id = models.UUIDField(primary_key=True, editable=False)
    request_digest = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
