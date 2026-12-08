"""One explanation for one packet: call, validate, retry once, or fall back (ADR 0010).

- Transport error: status `failed`, the template is stored, and the next run retries the unit.
- Validation failure: one retry with the error list. Still failing: status `fallback`, template.
- Whatever is stored as displayable output is re-validated here first; the template must pass too.
  Unvalidated model text is kept only in `raw_output`, for audit, never for display.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from tenderwatch.explain.client import ChatClient
from tenderwatch.explain.evidence import Packet
from tenderwatch.explain.prompt import build_messages, retry_message
from tenderwatch.explain.schema import Explanation, schema_for
from tenderwatch.explain.template import build_template
from tenderwatch.explain.validate import Issue, validate

VALIDATED, FALLBACK, FAILED, TEMPLATE = "validated", "fallback", "failed", "template"
MAX_RAW = 4000


@dataclass
class Result:
    status: str
    output: Explanation
    attempts: int = 0
    raw_output: str | None = None
    errors: list[list[dict[str, str]]] = field(default_factory=list)  # one list per attempt
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


def checked_template(packet: Packet) -> Explanation:
    tpl = build_template(packet)
    _, issues = validate(tpl.model_dump(), packet)
    if issues:  # a bug, never data-dependent: tests cover every flag combination
        raise AssertionError(f"template failed validation: {[i.to_json() for i in issues]}")
    return tpl


def template_result(packet: Packet) -> Result:
    return Result(TEMPLATE, checked_template(packet))


def generate(packet: Packet, client: ChatClient, max_attempts: int = 2) -> Result:
    messages: list[dict[str, Any]] = build_messages(packet)
    schema = schema_for(packet)
    res = Result(FAILED, checked_template(packet))
    raws: list[str] = []
    for attempt in range(1, max_attempts + 1):
        res.attempts = attempt
        try:
            out = client.complete(messages, schema)
        except Exception as exc:  # transport, timeout, out of memory: retried on the next run
            res.status = FAILED
            res.errors.append(
                [{"code": "transport", "where": "client", "detail": type(exc).__name__}]
            )
            break
        res.latency_ms += out.latency_ms
        res.prompt_tokens += out.prompt_tokens or 0
        res.completion_tokens += out.completion_tokens or 0
        raws.append(out.text)
        exp, issues = validate(out.text, packet)
        if exp is not None:
            res.status, res.output = VALIDATED, exp
            break
        res.status = FALLBACK
        res.errors.append([i.to_json() for i in issues])
        messages = [
            *messages,
            {"role": "assistant", "content": out.text[:MAX_RAW]},
            {"role": "user", "content": retry_message(issues)},
        ]
    res.raw_output = ("\n---\n".join(raws))[:MAX_RAW] if raws else None
    _, final = validate(res.output.model_dump(), packet)
    if final:
        raise AssertionError(f"refusing to store unvalidated output: {final}")
    return res


__all__ = ["FAILED", "FALLBACK", "TEMPLATE", "VALIDATED", "Issue", "Result", "generate"]
