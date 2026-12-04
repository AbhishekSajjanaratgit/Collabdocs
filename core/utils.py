import uuid
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.exceptions import APIException, NotFound, ValidationError

class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "this resource conflicts with an existing one."
    default_code = "conflict"

def parse_uuid(value, field):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise ValidationError({field: f"'{value}' is not a valid UUID."})

def get_or_404(model, pk ,label):
    """Explicit DoesNotExist handlin with a meaningful 404 message."""
    pk = parse_uuid(pk, "id")
    try:
        return model.objects.get(pk=pk)
    except model.DoesNotExist:
        raise NotFound(f"{label} with id '{pk}' does not exists.")

def parse_date_param(value, field):
    try:
        parsed = parse_date(value)
    except ValueError:
        parsed = None
    if parsed is None:
        raise ValidationError({field: f"'{value}' is not valid date. Use YYYY-MM-DD."})
    return parsed