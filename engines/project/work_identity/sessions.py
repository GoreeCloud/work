# SPDX-License-Identifier: AGPL-3.0-only
from django.contrib.auth import logout

from . import oidc
from .association import admitted
from .models import IdentityAssociation

SESSION_KEY = "identity_association"
SID_KEY = "identity_session"
SESSION_SECONDS = 12 * 60 * 60


class IdentitySessionMiddleware:
    """End any signed-in session that Identity did not start or that is no longer admitted.

    Runs right after AuthenticationMiddleware, so every route is covered and a revoked
    link, disabled account or changed issuer takes effect on the next request.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and not self._valid(request):
            logout(request)
        return self.get_response(request)

    @staticmethod
    def _valid(request):
        try:
            issuer = oidc.load_config().issuer
        except oidc.SignInUnavailable:
            return False
        return admitted(IdentityAssociation.objects.using("default").filter(
            pk=request.session.get(SESSION_KEY), user_id=request.user.pk, issuer=issuer)).exists()
