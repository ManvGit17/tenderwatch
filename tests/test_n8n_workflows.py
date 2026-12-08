"""The exported n8n workflows hold no secret, no chat id and no outside URL (ADR 0012)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FILES = sorted((ROOT / "n8n").glob("*.json"))
BOT_TOKEN = re.compile(r"\d{6,12}:[A-Za-z0-9_-]{30,}")
CHAT_ID = re.compile(r"(?<![\w.])-?100\d{8,}|\"chatId\":\s*\"-?\d")
ALLOWED_URL = re.compile(r"^=?http://api-live:8000/")


def _nodes(f: Path) -> list[dict[str, Any]]:
    return list(json.loads(f.read_text(encoding="utf-8"))["nodes"])


def test_three_workflows_are_exported() -> None:
    assert [f.name for f in FILES] == ["ingest.json", "review.json", "watch.json"]


@pytest.mark.parametrize("f", FILES, ids=lambda f: f.name)
def test_no_credential_data_token_or_chat_id(f: Path) -> None:
    raw = f.read_text(encoding="utf-8")
    assert not BOT_TOKEN.search(raw)
    assert not CHAT_ID.search(raw)
    for n in _nodes(f):
        for cred in n.get("credentials", {}).values():
            assert set(cred) == {"id", "name"}
            assert cred == {"id": "__TW_TELEGRAM_CREDENTIAL_ID__", "name": "TenderWatch Telegram"}


@pytest.mark.parametrize("f", FILES, ids=lambda f: f.name)
def test_only_the_live_api_is_called(f: Path) -> None:
    raw = f.read_text(encoding="utf-8")
    urls = re.findall(r"https?://[^\s\"'}]+", raw)
    assert urls and all(ALLOWED_URL.match(u) or u.startswith("http://api-live:8000/") for u in urls)
    for n in _nodes(f):
        if n["type"] == "n8n-nodes-base.httpRequest":
            assert ALLOWED_URL.match(n["parameters"]["url"])


@pytest.mark.parametrize("f", FILES, ids=lambda f: f.name)
def test_telegram_nodes_take_text_and_chat_from_the_api_without_previews(f: Path) -> None:
    for n in _nodes(f):
        if n["type"] == "n8n-nodes-base.telegram":
            p = n["parameters"]
            assert p["chatId"] == "={{ $json.chat_id }}"
            assert p["additionalFields"]["disable_web_page_preview"] is True
            assert p["additionalFields"]["parse_mode"] == "HTML"
            assert p["additionalFields"]["appendAttribution"] is False


def test_crons_are_the_defaults_and_the_review_cap_is_five() -> None:
    raw = {f.name: f.read_text(encoding="utf-8") for f in FILES}
    assert '"expression": "0 6 * * *"' in raw["ingest.json"]
    assert '"expression": "0 8 * * *"' in raw["watch.json"]
    assert "/live/cards/batch?limit=5" in raw["review.json"]


def test_every_connection_names_a_node() -> None:
    for f in FILES:
        wf = json.loads(f.read_text(encoding="utf-8"))
        names = {n["name"] for n in wf["nodes"]}
        for src, outs in wf["connections"].items():
            assert src in names
            for branch in outs["main"]:
                for c in branch:
                    assert c["node"] in names
