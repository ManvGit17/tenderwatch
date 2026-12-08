"""Write a dated zip of the project to BACKUP_DIR (outside the project folder).

Off-machine backup of the working tree, including git-ignored files.
Excludes the virtualenv, raw data, node_modules and tool caches.
"""

from __future__ import annotations

import os
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXCLUDED_DIRS = {
    ".venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".git",
}
EXCLUDED_FILES = {".env"}
DEFAULT_BACKUP_DIR = ROOT.parent / f"{ROOT.name}-backups"


def read_env_value(key: str) -> str | None:
    """Read `key` from the environment, falling back to the project's .env file."""
    if key in os.environ:
        return os.environ[key]
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() == key:
                return value.strip()
    return None


def should_include(rel: Path) -> bool:
    parts = rel.parts
    if any(p in EXCLUDED_DIRS for p in parts):
        return False
    if parts and parts[0] == "data" and rel.name != "README.md":
        return False
    return rel.name not in EXCLUDED_FILES


def iter_files(root: Path) -> list[Path]:
    files = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.is_file() and should_include(rel):
            files.append(rel)
    return files


def main() -> int:
    backup_dir = Path(read_env_value("BACKUP_DIR") or DEFAULT_BACKUP_DIR).resolve()
    if backup_dir == ROOT or ROOT in backup_dir.parents:
        print(f"BACKUP_DIR must be outside the project: {backup_dir}", file=sys.stderr)
        return 1
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = backup_dir / f"tenderwatch-{stamp}.zip"
    files = iter_files(ROOT)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in files:
            zf.write(ROOT / rel, arcname=Path("tenderwatch") / rel)
    size_kb = target.stat().st_size // 1024
    print(f"Backed up {len(files)} files to {target} ({size_kb} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
