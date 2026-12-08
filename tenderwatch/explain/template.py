"""The deterministic template explanation, the fixed caveat, and markdown rendering (ADR 0010).

The template is stored whenever the model's output fails validation or the model is unreachable;
it is built only from packet text, so it validates for every combination of fired flags (tested).
The caveat is fixed text here and is never written by the model.
"""

from __future__ import annotations

import re

from tenderwatch.explain.evidence import Item, Packet
from tenderwatch.explain.schema import (
    FRAMING,
    MAX_INNOCENT,
    MAX_ITEMS,
    MAX_POINT,
    MAX_TOTAL,
    Explanation,
    Innocent,
    Point,
)

TEMPLATE_VERSION = "1"

CAVEAT = (
    "These are risk indicators for analyst review, not a finding of wrongdoing by anyone. In "
    "TenderWatch's evaluation on a sealed holdout, the rule score did not rank suppliers that DNCP "
    "later debarred above chance (eval/reports/report.md), so a high tier is a prompt to look at "
    "the record, not evidence. Each indicator also has innocent explanations, listed with it."
)


def _cut(s: str, limit: int) -> str:
    """Shorten at a word boundary (so no number is cut in half), marking the cut."""
    if len(s) <= limit:
        return s
    return s[: limit - 1].rsplit(" ", 1)[0].rstrip(";,:") + "…"


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _innocent_text(item: Item) -> str:
    return _cut("; ".join(item.innocent), MAX_INNOCENT)


def innocent_by_flag(packet: Packet) -> dict[str, tuple[Item, str]]:
    """First item per fired flag, with its innocent explanations as one string."""
    out: dict[str, tuple[Item, str]] = {}
    for it in packet.flag_items:
        if it.flag is not None and it.flag not in out:
            out[it.flag] = (it, _innocent_text(it))
    return out


def build_template(packet: Packet) -> Explanation:
    score = packet.items[0]
    flags = packet.flag_items
    lead = flags[:3]
    unit = packet.unit_kind
    m = re.search(r"[\d.]+ of 100", score.facts)
    score_txt = m.group(0) if m else "see the score item"
    if unit == "tender":
        n = len(flags)
        fired = f"{n} risk indicator{'s' if n != 1 else ''} fired"
    else:
        fired = "risk indicators fired on its won tenders"
    led = f", led by {_join([str(i.name) for i in lead])}" if lead else ""
    summary = (
        f"This {unit} is in the high tier of TenderWatch's rule score ({score_txt}) because "
        f"{fired}{led}. These are risk indicators for review."
    )
    summary_evidence = [score.id] + [i.id for i in lead]

    shown = flags[: MAX_ITEMS - 1] if len(flags) > MAX_ITEMS else flags
    rest = flags[len(shown) :]
    innocent = list(innocent_by_flag(packet).values())[:MAX_ITEMS]
    inn = [Innocent(evidence=it.id, text=text) for it, text in innocent]
    budget = MAX_TOTAL - len(summary) - sum(len(i.text) for i in inn) - 80
    per_point = min(MAX_POINT, budget // max(1, len(shown)))
    points = [
        Point(text=_cut(f"{it.name}: {it.facts}", per_point), evidence=[it.id]) for it in shown
    ]
    if rest:
        points.append(
            Point(
                text="Further indicators also fired; see the cited evidence.",
                evidence=[i.id for i in rest],
            )
        )
    if not points:
        points = [Point(text=_cut(f"Score: {score.facts}", MAX_POINT), evidence=[score.id])]
    return Explanation(
        framing=FRAMING,
        summary=summary,
        summary_evidence=summary_evidence,
        points=points,
        innocent_explanations=inn,
    )


def _ref(packet: Packet, cid: str) -> str:
    it = packet.item(cid)
    if it is None or it.flag is None:
        return f"[{cid}]"
    return f"[{cid}: {it.flag} {it.name}]"


def render_markdown(exp: Explanation, packet: Packet) -> str:
    """Citations resolved; innocent explanations for every fired flag; then the caveat."""

    def refs(ids: list[str]) -> str:
        return " ".join(_ref(packet, c) for c in ids)

    lines = [f"*{exp.framing}*", "", f"{exp.summary} {refs(exp.summary_evidence)}", ""]
    lines += [f"- {p.text} {refs(p.evidence)}" for p in exp.points]
    covered = set()
    lines += ["", "Possible innocent explanations:"]
    for i in exp.innocent_explanations:
        it = packet.item(i.evidence)
        covered.add(it.flag if it else None)
        lines.append(f"- {_ref(packet, i.evidence)} {i.text}")
    for flag, (it, text) in innocent_by_flag(packet).items():
        if flag not in covered:
            lines.append(f"- {_ref(packet, it.id)} {text}")
    lines += ["", f"> {CAVEAT}"]
    return "\n".join(lines)
