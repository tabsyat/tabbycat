import logging

from django.conf import settings
from django.db.models import ProtectedError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler, set_rollback

from utils.sentry import get_sentry_trace_id

logger = logging.getLogger(__name__)


def api_exception_handler(exc, context):
    """Return JSON for unhandled errors instead of letting Django serve the HTML 500 page."""
    response = drf_exception_handler(exc, context)
    if response is not None:
        return response

    if isinstance(exc, ProtectedError):
        set_rollback()
        models = sorted({str(obj._meta.verbose_name_plural) for obj in exc.protected_objects})
        return Response({'detail': "This would delete objects that are still in use. Delete these first: %s." % ", ".join(models)},
            status=status.HTTP_409_CONFLICT)

    if settings.DEBUG:
        return

    # Match DRF’s rollback behavior when converting unexpected exceptions to JSON.
    set_rollback()
    logger.exception("Unhandled exception in API request")

    data = {'detail': 'A server error occurred.'}
    trace_id = get_sentry_trace_id()
    if trace_id:
        data['sentry_trace_id'] = trace_id

    return Response(data, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
