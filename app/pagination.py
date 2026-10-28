import base64
import binascii
import json
from datetime import datetime
from uuid import UUID

from app.errors import ServiceError


def encode_cursor(created_at: datetime, order_id: UUID) -> str:
    body = json.dumps({"created_at": created_at.isoformat(), "id": str(order_id)})
    return base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        body = base64.b64decode(
            cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True
        )
        data = json.loads(body)
        created_at = datetime.fromisoformat(data["created_at"])
        order_id = UUID(data["id"])
        if created_at.tzinfo is None:
            raise ValueError("cursor needs a timezone")
    except (ValueError, TypeError, KeyError, binascii.Error):
        raise ServiceError(
            422, "invalid_cursor", "Некорректный курсор страницы"
        ) from None
    return created_at, order_id
