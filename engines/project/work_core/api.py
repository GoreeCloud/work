# SPDX-License-Identifier: AGPL-3.0-only
"""Internal HTTP contract for synthetic fixture tests only."""
from dataclasses import asdict
from datetime import datetime
from uuid import UUID
from django.core import signing
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView
from .limits import RateLimited, hit
from .personal import spaces
from .service import (agenda, capture, read, edit, inbox_page, promote, read_text,
                      AudienceConfirmationRequired, CaptureConflict, EditConflict, InboxCursor, PromotionBlocked,
                      TextNotEditable)

CURSOR_MAX_AGE = 24 * 60 * 60


def _cursor_salt(actor_id, workspace_id, project_id):
    # Scope lives in the signature, so a cursor fails for anyone else and reveals no account ID.
    return f'work.inbox.v1:{actor_id}:{workspace_id}:{project_id}'


def encode_cursor(cursor):
    return signing.dumps([cursor.created_at.isoformat(), str(cursor.item_id)],
                         salt=_cursor_salt(cursor.actor_id, cursor.workspace_id, cursor.project_id))


def decode_cursor(raw, actor_id, workspace_id, project_id):
    if len(raw) > 512:
        raise ValidationError('Invalid cursor')
    try:
        created_at, item_id = signing.loads(raw, salt=_cursor_salt(actor_id, workspace_id, project_id),
                                            max_age=CURSOR_MAX_AGE)
        return InboxCursor(actor_id, workspace_id, project_id, datetime.fromisoformat(created_at), UUID(item_id))
    except (signing.BadSignature, ValueError, TypeError) as error:
        raise ValidationError('Invalid cursor') from error


def query_values(request, *allowed):
    params = request.query_params
    if set(params) - set(allowed) or any(len(params.getlist(key)) > 1 for key in params):
        raise ValidationError('Invalid query')
    return params


def bounded_int(raw):
    if len(raw) > 3 or not raw.isascii() or not raw.isdecimal():
        raise ValidationError('Invalid number')
    return int(raw)


class StrictSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields):
            raise serializers.ValidationError({'non_field_errors':['Unknown or invalid fields']})
        return super().to_internal_value(data)


class RevisionField(serializers.Field):
    def to_internal_value(self, data):
        if not isinstance(data, str) or len(data) > 40:
            raise serializers.ValidationError('Invalid revision')
        try:
            value = datetime.fromisoformat(data)
            if timezone.is_naive(value):
                raise ValueError
            return value
        except ValueError:
            raise serializers.ValidationError('Invalid revision')


class CaptureInput(StrictSerializer):
    capture_token = serializers.UUIDField()
    title = serializers.CharField(max_length=255)
    priority = serializers.ChoiceField(choices=('none','low','medium','high','urgent'), required=False)
    due_date = serializers.DateField(required=False, allow_null=True)


class EditInput(StrictSerializer):
    expected_version = RevisionField()
    title = serializers.CharField(max_length=255, required=False)
    priority = serializers.ChoiceField(choices=('none','low','medium','high','urgent'), required=False)
    due_date = serializers.DateField(required=False, allow_null=True)
    state_id = serializers.UUIDField(required=False)
    text = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)


class PromotionInput(StrictSerializer):
    expected_version = RevisionField()
    target_project_id = serializers.UUIDField()
    target_workspace_id = serializers.UUIDField(required=False)
    target_state_id = serializers.UUIDField(required=False)
    acknowledge_audience = serializers.BooleanField(required=False)


class FixtureView(APIView):
    authentication_classes = (SessionAuthentication,)
    permission_classes = (IsAuthenticated,)
    parser_classes = (JSONParser,)
    renderer_classes = (JSONRenderer,)
    throttle_classes = ()  # Counted below; the imported throttle needs Redis and is not exact.

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        hit("read" if request.method in ("GET", "HEAD", "OPTIONS") else "write", request.user.pk)

    def handle_exception(self, exc):
        if isinstance(exc, (CaptureConflict, EditConflict)):
            return Response({'error':'conflict'}, status=status.HTTP_409_CONFLICT)
        if isinstance(exc, RateLimited):
            return Response({'error':'rate_limited'}, status=status.HTTP_429_TOO_MANY_REQUESTS,
                            headers={'Retry-After': str(exc.retry_after)})
        if isinstance(exc, PromotionBlocked):
            return Response({'error':'promotion_blocked', 'blockers':exc.blockers}, status=status.HTTP_409_CONFLICT)
        if isinstance(exc, TextNotEditable):
            return Response({'error':'text_not_editable'}, status=status.HTTP_409_CONFLICT)
        if isinstance(exc, AudienceConfirmationRequired):
            return Response({'error':'audience_confirmation_required'}, status=status.HTTP_409_CONFLICT)
        if isinstance(exc, (PermissionDenied, ObjectDoesNotExist)):
            return Response({'error':'unavailable'}, status=status.HTTP_404_NOT_FOUND)
        if isinstance(exc, ValidationError):
            return Response({'error':'invalid input'}, status=status.HTTP_400_BAD_REQUEST)
        return super().handle_exception(exc)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response['Cache-Control'] = 'no-store'
        return response


class Items(FixtureView):
    def post(self, request, workspace_id, project_id):
        data = CaptureInput(data=request.data)
        data.is_valid(raise_exception=True)
        # Same 200 for successful first capture or replay, with current representation.
        return Response(asdict(capture(request.user, workspace_id, project_id, **data.validated_data)))

    def get(self, request, workspace_id, project_id):
        params = query_values(request, 'limit', 'cursor')
        after = None
        if 'cursor' in params:
            after = decode_cursor(params['cursor'], request.user.pk, workspace_id, project_id)
        items, cursor = inbox_page(request.user, workspace_id, project_id,
                                   limit=bounded_int(params.get('limit', '50')), after=after)
        return Response({'items':[asdict(item) for item in items], 'has_more':cursor is not None,
                         'next_cursor':encode_cursor(cursor) if cursor else None})


class ItemDetail(FixtureView):
    def get(self, request, workspace_id, project_id, item_id):
        return Response(asdict(read(request.user, workspace_id, project_id, item_id)))

    def patch(self, request, workspace_id, project_id, item_id):
        data=EditInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(asdict(edit(request.user, workspace_id, project_id, item_id, **data.validated_data)))


class ItemText(FixtureView):
    def get(self, request, workspace_id, project_id, item_id):
        query_values(request)
        return Response(asdict(read_text(request.user, workspace_id, project_id, item_id)))


class ItemPromotion(FixtureView):
    def post(self, request, workspace_id, project_id, item_id):
        data = PromotionInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(asdict(promote(request.user, workspace_id, project_id, item_id, **data.validated_data)))


class Agenda(FixtureView):
    def get(self, request, workspace_id=None):
        params = query_values(request, 'timezone', 'days', 'limit')
        return Response(asdict(agenda(request.user, workspace_id, timezone_name=params.get('timezone'),
                                      horizon_days=bounded_int(params.get('days', '7')),
                                      limit=bounded_int(params.get('limit', '50')))))


class Spaces(FixtureView):
    def get(self, request):
        query_values(request)
        return Response({'spaces':[asdict(space) for space in spaces(request.user)]})
