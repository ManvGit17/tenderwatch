"""Masking of natural-person identifiers in every output (docs/ethics.md §2).

A natural person's RUC is derived from their national ID number, so it identifies them as surely as
a name. Outside the database, natural persons appear only as `PF-` plus 8 hex characters of an
HMAC-SHA256 of the identifier, keyed by the secret MASK_SALT (.env). The mask is stable, so an
analyst can follow one person across reports, but it cannot be reversed or recomputed without the
key. Companies and consortia are shown by tax ID (never by name in generated reports).
"""

from __future__ import annotations

import hashlib
import hmac
import re
from pathlib import Path

from tenderwatch.settings import get_settings

PREFIX = "PF-"


def mask_identifier(identifier: str, salt: str | None = None) -> str:
    key = salt if salt is not None else get_settings().mask_salt
    if not key:
        raise RuntimeError("MASK_SALT is not set; add it to .env (see .env.example)")
    digest = hmac.new(key.encode(), identifier.strip().upper().encode(), hashlib.sha256)
    return PREFIX + digest.hexdigest()[:8]


def display_identifier(identifier: str, *, is_natural_person: bool, salt: str | None = None) -> str:
    """How a supplier key may appear in a report: masked if a natural person, else as is."""
    return mask_identifier(identifier, salt) if is_natural_person else identifier


# ---------------------------------------------------------------- public vs private reports

PUBLIC_DIR = Path("docs")
PRIVATE_DIR = Path("data") / "reports"  # git-ignored with the rest of data/

# Patterns that must never appear in a public report: PY RUCs, DNCP provisional ids, person masks.
IDENTIFIER_PATTERN = re.compile(r"\b\d{6,8}-\d\b|\bDNCP-\d{6}\b|\bPF-[0-9a-f]{8}\b")


def write_reports(name: str, public: str, private: str) -> tuple[Path, Path]:
    """Write `name` twice: an aggregate version to docs/ and a detailed one to data/reports/.

    Entity-level risk indicators are for analyst review, not publication (docs/ethics.md §1), so
    the public version must carry no supplier identifier; this refuses to write one that does.
    """
    leak = IDENTIFIER_PATTERN.search(public)
    if leak:
        raise ValueError(f"public report {name} contains an identifier at offset {leak.start()}")
    root = get_settings().data_root
    out = []
    for folder, body in ((PUBLIC_DIR, public), (PRIVATE_DIR, private)):
        path = root / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\n")
        out.append(path)
    return out[0], out[1]
