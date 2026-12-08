"""Shared helpers for fetching public datasets politely and recording what was fetched.

Every download is streamed to disk, hashed (sha256) and recorded in a JSON manifest so that
any number computed later can be traced back to the exact bytes it came from.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

USER_AGENT = "TenderWatch/0.0.1 (open-data research; polite fetcher)"
DEFAULT_MIN_INTERVAL_S = 1.0


class RateLimiter:
    """Ensures at least `min_interval` seconds between consecutive calls to `wait()`."""

    def __init__(
        self,
        min_interval: float = DEFAULT_MIN_INTERVAL_S,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None

    def wait(self) -> None:
        now = self._clock()
        if self._last is not None:
            remaining = self.min_interval - (now - self._last)
            if remaining > 0:
                self._sleep(remaining)
                now = self._clock()
        self._last = now


class PoliteClient:
    """An httpx client with a generic User-Agent, a rate limit and simple retries."""

    def __init__(
        self,
        min_interval: float = DEFAULT_MIN_INTERVAL_S,
        retries: int = 3,
        timeout: float = 60.0,
    ) -> None:
        self._client = httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
            follow_redirects=True,
        )
        self._limiter = RateLimiter(min_interval)
        self._retries = retries

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self._client.close()

    def get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        return self._request("GET", url, params)

    def head(self, url: str) -> httpx.Response:
        """HEAD after redirects: enough to read a file's ETag and Last-Modified."""
        return self._request("HEAD", url, None)

    def _request(self, method: str, url: str, params: dict[str, Any] | None) -> httpx.Response:
        last_error: Exception | None = None
        for attempt in range(self._retries):
            self._limiter.wait()
            try:
                response = self._client.request(method, url, params=params)
                if response.status_code < 500 and response.status_code != 429:
                    response.raise_for_status()
                    return response
                last_error = httpx.HTTPStatusError(
                    f"HTTP {response.status_code}", request=response.request, response=response
                )
            except httpx.TransportError as exc:
                last_error = exc
            time.sleep(2**attempt)
        assert last_error is not None
        raise last_error

    def stream_to_file(self, url: str, dest: Path) -> tuple[str, int]:
        """Download `url` to `dest`, returning (sha256 hex, bytes). Writes via a temp file."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        self._limiter.wait()
        digest = hashlib.sha256()
        size = 0
        with self._client.stream("GET", url) as response:
            response.raise_for_status()
            with tmp.open("wb") as fh:
                for chunk in response.iter_bytes(chunk_size=1 << 20):
                    fh.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
        tmp.replace(dest)
        return digest.hexdigest(), size


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ManifestEntry(BaseModel):
    """One downloaded artefact: where it came from, what it hashed to, and its licence."""

    key: str
    url: str
    local_path: str
    sha256: str
    bytes: int
    retrieved_at: str
    publisher: str
    licence: str
    notes: str = ""


def now_utc() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def load_manifest(path: Path) -> dict[str, ManifestEntry]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {e["key"]: ManifestEntry.model_validate(e) for e in raw.get("entries", [])}


def save_manifest_entry(path: Path, entry: ManifestEntry) -> None:
    """Insert or replace `entry` (by key) and write the manifest sorted by key."""
    entries = load_manifest(path)
    entries[entry.key] = entry
    payload = {"entries": [entries[k].model_dump() for k in sorted(entries)]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def iter_jsonl_gz(path: Path) -> Iterator[dict[str, Any]]:
    """Yield one JSON object per line from a gzip-compressed JSON Lines file."""
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)
