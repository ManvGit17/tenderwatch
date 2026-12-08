"""Run provenance stamped into generated reports: code version, dataset hash, tool versions.

The code version is a hash of the source tree: every
file that can change a result (`tenderwatch/`, `eval/`, `migrations/`, `scripts/`, the dependency
files). Generated docs and tests are excluded, so regenerating a report does not change the hash.
"""

from __future__ import annotations

import hashlib
import json
import platform
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIRS = ("tenderwatch", "eval", "migrations", "scripts")
SOURCE_FILES = ("pyproject.toml", "uv.lock")
SOURCE_SUFFIXES = {".py", ".toml", ".lock", ".csv", ".json", ".ini"}
TOOLS = ("scikit-learn", "numpy", "scipy", "networkx", "sqlalchemy", "rapidfuzz")


def source_tree_hash(root: Path = ROOT) -> str:
    """sha256 (first 16 hex) over relative path + bytes of every source file, in sorted order."""
    files = [root / f for f in SOURCE_FILES if (root / f).exists()]
    for d in SOURCE_DIRS:
        files += [
            p
            for p in (root / d).rglob("*")
            if p.is_file()
            and p.suffix in SOURCE_SUFFIXES
            and "__pycache__" not in p.parts
            and "reports" not in p.relative_to(root).parts
        ]
    digest = hashlib.sha256()
    for p in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
        digest.update(p.relative_to(root).as_posix().encode())
        digest.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:16]


def tool_versions() -> dict[str, str]:
    out = {"python": platform.python_version()}
    for name in TOOLS:
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            out[name] = "not installed"
    return out


def dataset_hash(key: str = "dncp-ocds-2024", root: Path = ROOT) -> str:
    manifest = json.loads((root / "eval" / "data" / "manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["entries"]:
        if entry["key"] == key:
            return str(entry["sha256"])
    raise KeyError(f"{key} not in eval/data/manifest.json")


def stamp(dataset_key: str = "dncp-ocds-2024") -> str:
    """One markdown line recording what produced a report."""
    tools = ", ".join(f"{k} {v}" for k, v in tool_versions().items())
    return (
        f"Provenance: source-tree `{source_tree_hash()}`; dataset `{dataset_key}` sha256 "
        f"`{dataset_hash(dataset_key)[:16]}`; {tools}."
    )
