"""OCDS JSON Lines (gzip) files recorded in eval/data/manifest.json, e.g. DNCP yearly files."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from tenderwatch.datasets import iter_jsonl_gz, load_manifest, sha256_file


class ManifestMismatchError(RuntimeError):
    pass


class OcdsFileAdapter:
    """Reads a manifest-recorded `.jsonl.gz` file; refuses a file whose hash has changed."""

    def __init__(self, key: str, root: Path) -> None:
        self.key = key
        self.root = root
        manifest = load_manifest(root / "eval" / "data" / "manifest.json")
        if key not in manifest:
            raise KeyError(f"unknown source {key!r}; known: {sorted(manifest)}")
        self.entry = manifest[key]
        self.path = root / self.entry.local_path

    def verify(self) -> None:
        if not self.path.exists():
            raise FileNotFoundError(f"{self.path} missing — run `make sample`")
        actual = sha256_file(self.path)
        if actual != self.entry.sha256:
            raise ManifestMismatchError(
                f"{self.path.name}: sha256 {actual} does not match manifest {self.entry.sha256}"
            )

    def iter_releases(self) -> Iterator[dict[str, Any]]:
        return iter_jsonl_gz(self.path)


class OcdsPathAdapter:
    """A `.jsonl.gz` file outside the eval manifest (the live pipeline's downloads), pinned by
    the sha256 recorded when it was fetched."""

    def __init__(self, key: str, path: Path, sha256: str) -> None:
        self.key = key
        self.path = path
        self.sha256 = sha256

    def verify(self) -> None:
        if not self.path.exists():
            raise FileNotFoundError(f"{self.path} missing")
        actual = sha256_file(self.path)
        if actual != self.sha256:
            raise ManifestMismatchError(
                f"{self.path.name}: sha256 {actual} does not match the recorded {self.sha256}"
            )

    def iter_releases(self) -> Iterator[dict[str, Any]]:
        return iter_jsonl_gz(self.path)


INGESTIBLE_PREFIXES = ("dncp-ocds-",)


def adapter_for(key: str, root: Path) -> OcdsFileAdapter:
    """Resolve a source key to its adapter. Only OCDS JSON Lines files exist so far."""
    if not key.startswith(INGESTIBLE_PREFIXES):
        raise KeyError(f"{key!r} is not an ingestible OCDS source")
    return OcdsFileAdapter(key, root)
