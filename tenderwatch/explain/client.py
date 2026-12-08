"""Model clients. The only module that imports litellm; the API never imports this (ADR 0010).

litellm is imported lazily, after LITELLM_LOCAL_MODEL_COST_MAP and LITELLM_OFFLINE_MODE are set,
so importing it makes no network call (it would otherwise fetch a model price list). Small Ollama
admin helpers (version, model digest, unload) use httpx against the local server.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from importlib import metadata
from typing import Any, Protocol

import httpx

from tenderwatch.settings import Settings


@dataclass(frozen=True)
class Completion:
    text: str
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: int


class ChatClient(Protocol):
    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> Completion: ...


def _litellm() -> Any:
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    os.environ.setdefault("LITELLM_OFFLINE_MODE", "true")
    import litellm

    litellm.telemetry = False
    litellm.suppress_debug_info = True
    return litellm


class LiteLLMClient:
    """`litellm.completion` with temperature 0, a seed, and schema-constrained output."""

    def __init__(self, settings: Settings) -> None:
        self.s = settings
        self._ll = _litellm()

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> Completion:
        s = self.s
        kwargs: dict[str, Any] = {
            "model": s.explain_model,
            "messages": messages,
            "temperature": 0,
            "seed": s.explain_seed,
            "max_tokens": s.explain_max_tokens,
            "timeout": s.explain_timeout_s,
            "num_retries": 1,  # transport only; validation retries are generate.py's
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "explanation", "schema": schema, "strict": True},
            },
        }
        if s.explain_model.startswith(("ollama_chat/", "ollama/")):
            kwargs |= {
                "api_base": s.explain_api_base,
                "keep_alive": s.explain_keep_alive,
                "num_ctx": s.explain_num_ctx,
            }
            if s.explain_think is not None:
                kwargs["think"] = s.explain_think
        start = time.monotonic()
        resp = self._ll.completion(**kwargs)
        latency = int((time.monotonic() - start) * 1000)
        usage = getattr(resp, "usage", None)
        return Completion(
            text=str(resp.choices[0].message.content or ""),
            prompt_tokens=getattr(usage, "prompt_tokens", None),
            completion_tokens=getattr(usage, "completion_tokens", None),
            latency_ms=latency,
        )


# ---------------------------------------------------------------- Ollama admin (local server)


def ollama_tag(model: str) -> str | None:
    for prefix in ("ollama_chat/", "ollama/"):
        if model.startswith(prefix):
            return model[len(prefix) :]
    return None


def ollama_get(base: str, path: str) -> dict[str, Any]:
    r = httpx.get(base.rstrip("/") + path, timeout=10)
    r.raise_for_status()
    out: dict[str, Any] = r.json()
    return out


def ollama_show(base: str, tag: str) -> dict[str, Any]:
    r = httpx.post(base.rstrip("/") + "/api/show", json={"model": tag}, timeout=30)
    r.raise_for_status()
    out: dict[str, Any] = r.json()
    return out


def ollama_model_info(base: str, tag: str) -> dict[str, Any] | None:
    """The /api/tags entry for `tag` (name, digest, size), or None if it is not pulled."""
    names = {tag, tag if ":" in tag else f"{tag}:latest"}  # Ollama lists a bare tag as :latest
    for m in ollama_get(base, "/api/tags").get("models", []):
        if names & {m.get("name"), m.get("model")}:
            return dict(m)
    return None


def ollama_unload(base: str, tag: str) -> None:
    httpx.post(
        base.rstrip("/") + "/api/generate", json={"model": tag, "keep_alive": 0}, timeout=60
    ).raise_for_status()


def litellm_version() -> str:
    try:
        return metadata.version("litellm")
    except metadata.PackageNotFoundError:
        return "not installed"


def litellm_licence() -> str:
    try:
        md = metadata.metadata("litellm")
    except metadata.PackageNotFoundError:
        return "unknown"
    return str(md.get("License-Expression") or md.get("License") or "unknown")
