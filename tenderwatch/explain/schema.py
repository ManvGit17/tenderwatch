"""Output schema of an explanation (ADR 0010).

The Pydantic model is deliberately loose on lengths and counts: those are checked by the validator,
which reports them with their own error codes. `schema_for(packet)` is the JSON schema sent to the
model for constrained decoding; it narrows every evidence field to an enum of that packet's ids, so
the decoder cannot invent one. It stays simple (no regex, no anyOf) for small local models.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    from tenderwatch.explain.evidence import Packet

Framing = Literal["risk indicators for review, not a finding of wrongdoing"]
FRAMING: Framing = "risk indicators for review, not a finding of wrongdoing"
MAX_SUMMARY = 300
MAX_SUMMARY_SENTENCES = 2
MAX_POINT = 220
MAX_INNOCENT = 160
MAX_ITEMS = 6
MAX_TOTAL = 1400


class Point(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    evidence: list[str]


class Innocent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence: str
    text: str


class Explanation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    framing: Framing
    summary: str
    summary_evidence: list[str]
    points: list[Point]
    innocent_explanations: list[Innocent]


def _ids(ids: list[str]) -> dict[str, Any]:
    return {"type": "string", "enum": ids} if ids else {"type": "string"}


def schema_for(packet: Packet) -> dict[str, Any]:
    ids = packet.ids
    flag_ids = [i.id for i in packet.flag_items]
    cite = {"type": "array", "items": _ids(ids), "minItems": 1, "maxItems": len(ids)}
    innocent: dict[str, Any] = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"evidence": _ids(flag_ids), "text": {"type": "string"}},
            "required": ["evidence", "text"],
            "additionalProperties": False,
        },
        "minItems": 1 if flag_ids else 0,
        "maxItems": min(MAX_ITEMS, len(flag_ids)),
    }
    return {
        "type": "object",
        "properties": {
            "framing": {"type": "string", "enum": [FRAMING]},
            "summary": {"type": "string"},
            "summary_evidence": cite,
            "points": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}, "evidence": cite},
                    "required": ["text", "evidence"],
                    "additionalProperties": False,
                },
                "minItems": 1,
                "maxItems": MAX_ITEMS,
            },
            "innocent_explanations": innocent,
        },
        "required": ["framing", "summary", "summary_evidence", "points", "innocent_explanations"],
        "additionalProperties": False,
    }
