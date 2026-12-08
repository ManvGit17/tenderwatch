"""The evidence packet: what the explainer may say, as identifier-free items E1, E2, ... (ADR 0010).

Never included: ocid, entity id, RUC, `PF-` masks, names, titles (free text: possible personal
names and the main injection surface), buyer ids, the split, any anomaly output, any label.
Numbers are formatted here, in code. Evidence strings come from code-built flag notes; the only raw
text in them is the procurement-method label. They are cleaned, and an evidence string that fails
the validator's per-string checks is withheld rather than passed on.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from tenderwatch.explain.catalogue import CATALOGUE, name
from tenderwatch.explain.validate import check_text, normalise
from tenderwatch.score.weights import FLAG_IDS

MAX_EVIDENCE = 200
WITHHELD = "detail withheld by the text check"
NO_DETAIL = "no detail recorded"


@dataclass(frozen=True)
class Item:
    id: str
    kind: str  # score | flag | graph
    facts: str
    flag: str | None = None
    name: str | None = None
    meaning: str | None = None
    weight: str | None = None
    innocent: tuple[str, ...] = field(default_factory=tuple)

    def strings(self) -> list[str]:
        out = [self.facts, self.name or "", self.meaning or "", self.weight or ""]
        return out + list(self.innocent)

    def to_json(self) -> dict[str, Any]:
        d = {k: v for k, v in asdict(self).items() if v not in (None, ())}
        if self.innocent:
            d["innocent"] = list(self.innocent)
        return d


@dataclass(frozen=True)
class Packet:
    unit_kind: str  # tender | supplier
    items: tuple[Item, ...]

    @property
    def ids(self) -> list[str]:
        return [i.id for i in self.items]

    @property
    def flag_items(self) -> list[Item]:
        return [i for i in self.items if i.flag is not None]

    @property
    def fired_flags(self) -> set[str]:
        return {i.flag for i in self.items if i.flag is not None}

    def item(self, item_id: str) -> Item | None:
        return next((i for i in self.items if i.id == item_id), None)

    def to_json(self) -> dict[str, Any]:
        return {"unit": self.unit_kind, "items": [i.to_json() for i in self.items]}

    def canonical(self) -> str:
        return json.dumps(self.to_json(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @property
    def evidence_hash(self) -> str:
        return hashlib.sha256(self.canonical().encode()).hexdigest()[:16]

    def text(self) -> str:
        """All packet text, normalised: words found here are not 'invented' by the model."""
        return normalise(" ".join(s for i in self.items for s in i.strings()))


_CONTROL = re.compile(r"[`<>]")


def clean(raw: str | None) -> str:
    """Control characters, backticks and angle brackets removed; whitespace collapsed; capped."""
    if not raw:
        return NO_DETAIL
    s = "".join(" " if unicodedata.category(c).startswith("C") else c for c in raw)
    s = " ".join(_CONTROL.sub("", s).split())
    if len(s) > MAX_EVIDENCE:
        s = s[: MAX_EVIDENCE - 1].rsplit(" ", 1)[0] + "…"
    if not s:
        return NO_DETAIL
    return WITHHELD if check_text(s, packet_text=None) else s


def _flag_item(item_id: str, flag: str, facts: str, weight: float) -> Item:
    info = CATALOGUE[flag]
    return Item(
        id=item_id,
        kind="flag",
        flag=flag,
        name=name(flag),
        meaning=info.meaning,
        facts=facts,
        weight=f"{weight:.1f}",
        innocent=info.innocent,
    )


def _graph_item(item_id: str, flag: str, facts: str) -> Item:
    info = CATALOGUE[flag]
    return Item(item_id, "graph", facts, flag, name(flag), info.meaning, None, info.innocent)


@dataclass(frozen=True)
class FiredFlag:
    flag_id: str
    evidence: str | None


def tender_packet(
    rule_score: float,
    coverage: float,
    tier: str,
    fired: Sequence[FiredFlag],
    weights: Mapping[str, float],
) -> Packet:
    """E1 = the score; then one item per fired flag (T and G), by weight then flag id."""
    order = sorted(fired, key=lambda f: (-weights[f.flag_id], f.flag_id))
    score = Item(
        "E1",
        "score",
        f"rule score {rule_score:.1f} of 100; {len(order)} of {len(FLAG_IDS)} risk indicators "
        f"fired; coverage {coverage:.0%}; tier {tier}",
    )
    items = [score] + [
        _flag_item(f"E{k}", f.flag_id, clean(f.evidence), weights[f.flag_id])
        for k, f in enumerate(order, start=2)
    ]
    return Packet("tender", tuple(items))


@dataclass(frozen=True)
class Reason:
    flag: str
    n_fired: int
    n_tenders: int


@dataclass(frozen=True)
class GraphFacts:
    """Per-entity graph context, present only when it applies (no ids, no entity kind)."""

    exclusive_wins: int | None = None  # G04: all wins from one buyer
    exclusive_share: float | None = None
    consortium_overlap: int = 0  # G05
    loser_pairs: int = 0  # G03, as the side that never won
    loser_best: float | None = None
    rotation_groups: int = 0  # G02


def supplier_packet(
    rule_score: float,
    n_tenders: int,
    share_fired: float,
    tier: str,
    reasons: Sequence[Reason],
    graph: GraphFacts,
    weights: Mapping[str, float],
) -> Packet:
    score = Item(
        "E1",
        "score",
        f"supplier rule score {rule_score:.1f} of 100 (shrunk mean over won tenders); won "
        f"{n_tenders} tenders; at least one risk indicator fired on {share_fired:.0%} of them; "
        f"tier {tier}",
    )
    items: list[Item] = [score]
    for r in sorted(reasons, key=lambda r: (-weights[r.flag], r.flag)):
        facts = f"fired on {r.n_fired} of {r.n_tenders} won tenders"
        items.append(_flag_item(f"E{len(items) + 1}", r.flag, facts, weights[r.flag]))
    g = graph
    extra: list[tuple[str, str]] = []
    if g.rotation_groups:
        extra.append(("G02", f"member of {g.rotation_groups} rotation-flagged bidding group(s)"))
    if g.loser_pairs:
        best = f"; strongest chance score {g.loser_best:.1f}" if g.loser_best is not None else ""
        extra.append(
            ("G03", f"{g.loser_pairs} consistent-loser pair(s) as the side that never won{best}")
        )
    if g.exclusive_wins:
        share = (
            f"; {g.exclusive_share:.0%} of that buyer's awarded tenders"
            if (g.exclusive_share is not None)
            else ""
        )
        extra.append(("G04", f"all {g.exclusive_wins} wins came from one buyer{share}"))
    if g.consortium_overlap:
        extra.append(
            (
                "G05",
                f"{g.consortium_overlap} process(es) where this consortium and one of its own "
                "members both bid",
            )
        )
    for flag, facts in extra:
        items.append(_graph_item(f"E{len(items) + 1}", flag, facts))
    return Packet("supplier", tuple(items))
