from pathlib import Path

from scripts.backup import should_include


def test_backup_excludes_env_venv_and_raw_data() -> None:
    assert should_include(Path("tenderwatch/datasets.py"))
    assert should_include(Path("data/README.md"))
    assert not should_include(Path(".env"))
    assert not should_include(Path(".venv/lib/x.py"))
    assert not should_include(Path("data/raw/dncp-2024.jsonl.gz"))
    assert not should_include(Path("console/node_modules/x.js"))
