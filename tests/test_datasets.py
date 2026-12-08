import gzip
import hashlib
import json
from pathlib import Path

from tenderwatch.datasets import (
    ManifestEntry,
    RateLimiter,
    iter_jsonl_gz,
    load_manifest,
    save_manifest_entry,
    sha256_file,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0
        self.slept: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_rate_limiter_spaces_calls() -> None:
    fake = FakeClock()
    limiter = RateLimiter(1.0, clock=fake.clock, sleep=fake.sleep)
    limiter.wait()  # first call never sleeps
    fake.now += 0.25
    limiter.wait()
    fake.now += 5
    limiter.wait()  # enough time passed
    assert fake.slept == [0.75]


def _entry(key: str, sha: str = "x") -> ManifestEntry:
    return ManifestEntry(
        key=key,
        url="u",
        local_path="p",
        sha256=sha,
        bytes=1,
        retrieved_at="t",
        publisher="pub",
        licence="CC-BY-4.0",
    )


def test_manifest_upserts_and_sorts(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    save_manifest_entry(path, _entry("b"))
    save_manifest_entry(path, _entry("a"))
    save_manifest_entry(path, _entry("b", sha="y"))
    keys = [e["key"] for e in json.loads(path.read_text(encoding="utf-8"))["entries"]]
    assert keys == ["a", "b"]
    assert load_manifest(path)["b"].sha256 == "y"


def test_sha256_and_jsonl(tmp_path: Path) -> None:
    path = tmp_path / "x.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write('{"a": 1}\n\n{"a": 2}\n')
    assert [r["a"] for r in iter_jsonl_gz(path)] == [1, 2]
    assert sha256_file(path) == hashlib.sha256(path.read_bytes()).hexdigest()
