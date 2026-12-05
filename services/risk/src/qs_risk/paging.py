"""Cursor paging for the lists (the market and simulation envelope: ``items`` and ``next_cursor``).

A cursor names the last row of the page it ended, so a page never repeats or skips a row when new
ones arrive. Analyses are listed newest first and their cursor holds ``(created_at, id)``; windows
are listed by ``seq`` and their cursor holds the last ``seq``. Cursors are opaque to callers.
"""

import base64
import binascii
import uuid
from datetime import datetime

from qs_template.errors import ServiceError

BAD_CURSOR = "urn:quantsim:problem:invalid-cursor"


def _encode(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _decode(cursor: str) -> str:
    padded = cursor + "=" * (-len(cursor) % 4)
    return base64.urlsafe_b64decode(padded.encode()).decode()


def _bad_cursor(error: Exception) -> ServiceError:
    return ServiceError(
        422,
        "Bad cursor",
        "The cursor is not one this API gave out; start again without it.",
        type_=BAD_CURSOR,
    )


def encode_analysis_cursor(created_at: datetime, analysis_id: uuid.UUID) -> str:
    return _encode(f"{created_at.isoformat()}|{analysis_id}")


def decode_analysis_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        stamp, _, ident = _decode(cursor).partition("|")
        return datetime.fromisoformat(stamp), uuid.UUID(ident)
    except (ValueError, binascii.Error, UnicodeDecodeError) as error:
        raise _bad_cursor(error) from error


def encode_window_cursor(seq: int) -> str:
    return _encode(f"seq:{seq}")


def decode_window_cursor(cursor: str) -> int:
    try:
        prefix, _, value = _decode(cursor).partition(":")
        if prefix != "seq":
            raise ValueError("not a window cursor")
        return int(value)
    except (ValueError, binascii.Error, UnicodeDecodeError) as error:
        raise _bad_cursor(error) from error
