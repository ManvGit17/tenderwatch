"""One real call to the configured model. Skipped unless EXPLAIN_LIVE=1 and the model answers."""

from __future__ import annotations

import os

import pytest

from tenderwatch.explain.client import LiteLLMClient, ollama_model_info, ollama_tag
from tenderwatch.explain.generate import FAILED, generate
from tenderwatch.explain.prompt import FEWSHOT_PACKET
from tenderwatch.explain.validate import validate
from tenderwatch.settings import get_settings

pytestmark = pytest.mark.live


def test_live_model_answer_is_stored_only_if_valid() -> None:
    if os.environ.get("EXPLAIN_LIVE") != "1":
        pytest.skip("set EXPLAIN_LIVE=1 to call the model")
    s = get_settings()
    tag = ollama_tag(s.explain_model)
    try:
        if tag is not None and ollama_model_info(s.explain_api_base, tag) is None:
            pytest.skip(f"{tag} is not pulled")
    except Exception as exc:
        pytest.skip(f"no model server: {type(exc).__name__}")
    res = generate(FEWSHOT_PACKET, LiteLLMClient(s))
    assert res.status != FAILED, res.errors
    assert validate(res.output.model_dump(), FEWSHOT_PACKET)[1] == []
