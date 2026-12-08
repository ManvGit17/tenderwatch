"""The adapter seam: anything that yields OCDS compiled releases for one named source."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Protocol


class SourceAdapter(Protocol):
    key: str

    def verify(self) -> None:
        """Raise if the source is unavailable or does not match what was recorded."""

    def iter_releases(self) -> Iterator[dict[str, Any]]:
        """Yield compiled releases, one contracting process each."""
        ...
