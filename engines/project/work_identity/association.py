# SPDX-License-Identifier: AGPL-3.0-only
"""Internal lookup only. A caller must independently verify OIDC identity."""
from .models import IdentityAssociation


def admitted(associations):
    """Enabled links to active, ordinary accounts. Checked at sign-in and again on every request."""
    return associations.filter(enabled=True, user__is_active=True, user__is_bot=False, user__is_staff=False,
                               user__is_superuser=False)


def valid_principal(issuer, subject):
    return all(isinstance(value, str) and 0 < len(value) <= limit
               and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)
               for value, limit in ((issuer, 512), (subject, 255)))


def find_association(issuer, subject):
    """Return the admitted association, or None.

    Only use issuer and subject from a maintained, successfully validated
    OIDC transaction. This function does not validate tokens, create sessions,
    authorize resources, or perform enrollment. No email lookup or fallback.
    """
    if not valid_principal(issuer, subject):
        return None
    # Read the primary database, not a possibly stale replica.
    return admitted(IdentityAssociation.objects.using("default").filter(
        issuer=issuer, subject=subject)).select_related("user").first()


def associated_user_id(issuer, subject):
    """Return the admitted ordinary user's identifier, or None. Same limits as find_association."""
    association = find_association(issuer, subject)
    return association.user_id if association else None
