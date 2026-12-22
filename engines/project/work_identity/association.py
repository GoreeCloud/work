# SPDX-License-Identifier: AGPL-3.0-only
"""Internal lookup only. A caller must independently verify OIDC identity."""
from .models import IdentityAssociation


def associated_user_id(issuer, subject):
    """Return the admitted ordinary user's identifier, or None.

    Only use issuer and subject from a maintained, successfully validated
    OIDC transaction. This function does not validate tokens, create sessions,
    authorize resources, or perform enrollment. No email lookup or fallback.
    """
    if not isinstance(issuer, str) or not isinstance(subject, str):
        return None
    if not issuer or not subject or len(issuer) > 512 or len(subject) > 255:
        return None
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in issuer + subject):
        return None
    # Read the primary database, not a possibly stale replica.
    return (
        IdentityAssociation.objects.using("default")
        .filter(issuer=issuer, subject=subject, enabled=True, user__is_active=True,
                user__is_bot=False, user__is_staff=False, user__is_superuser=False)
        .values_list("user_id", flat=True)
        .first()
    )
