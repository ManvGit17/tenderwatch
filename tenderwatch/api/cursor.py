"""Opaque keyset cursors: base64url of {"s": sort value, "k": tiebreak key} (ADR 0011).

A page asks for rows strictly after the cursor in (sort desc, key asc) order, never with OFFSET,
so a page is as fast deep in the list as at the top and rows are never skipped or repeated.
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

DEFAULT_LIMIT = 25
MAX_LIMIT = 100


class BadCursor(ValueError):
    pass


def encode(sort: float | int, key: str | int) -> str:
    raw = json.dumps({"s": sort, "k": key}, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode(cursor: str) -> tuple[float, Any]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        d = json.loads(raw)
        s, k = d["s"], d["k"]
    except (binascii.Error, ValueError, KeyError, TypeError) as exc:
        raise BadCursor("malformed cursor") from exc
    if not isinstance(s, int | float) or isinstance(s, bool) or not isinstance(k, str | int):
        raise BadCursor("malformed cursor")
    return float(s), k
