# SPDX-License-Identifier: AGPL-3.0-only
"""Internal HTTP contract for synthetic fixture tests only."""
from dataclasses import asdict
from datetime import datetime
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView
from .service import capture, read, edit, inbox_page, CaptureConflict, EditConflict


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


class FixtureView(APIView):
    authentication_classes = (SessionAuthentication,)
    permission_classes = (IsAuthenticated,)
    parser_classes = (JSONParser,)
    renderer_classes = (JSONRenderer,)

    def handle_exception(self, exc):
        if isinstance(exc, (CaptureConflict, EditConflict)):
            return Response({'error':'conflict'}, status=status.HTTP_409_CONFLICT)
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
        # Only the first bounded page is admitted to HTTP until cursor encoding is qualified.
        if set(request.query_params) - {'limit'} or len(request.query_params.getlist('limit')) > 1:
            raise ValidationError('Invalid query')
        raw = request.query_params.get('limit','50')
        if len(raw)>3 or not raw.isascii() or not raw.isdecimal():
            raise ValidationError('Invalid limit')
        items, cursor = inbox_page(request.user, workspace_id, project_id, limit=int(raw))
        return Response({'items':[asdict(item) for item in items], 'has_more':cursor is not None})


class ItemDetail(FixtureView):
    def get(self, request, workspace_id, project_id, item_id):
        return Response(asdict(read(request.user, workspace_id, project_id, item_id)))

    def patch(self, request, workspace_id, project_id, item_id):
        data=EditInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(asdict(edit(request.user, workspace_id, project_id, item_id, **data.validated_data)))
