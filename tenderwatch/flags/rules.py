"""The per-tender red flags T01 to T09, one pure function each (definitions: docs/redflags.md).

Each returns a FlagResult with status `fired`, `clear` or `na`. `na` means the flag could not be
evaluated (missing data, or the flag does not apply to this procedure) and must never be read as
clear. A fired flag is a risk indicator for analyst review, not a finding of wrongdoing.

Cross-tender inputs (percentiles per procedure, a buyer's award history, nearby purchases) are
computed once by `build_context` from the full list of facts, so every rule stays pure.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from rapidfuzz import fuzz

from tenderwatch.entities.names import normalise_name
from tenderwatch.flags.facts import TenderFacts
from tenderwatch.flags.legal import MIN_WINDOW_DAYS, ceiling_pyg

FIRED, CLEAR, NA = "fired", "clear", "na"

NON_OPEN_METHODS = frozenset({"Contratación por Excepción", "CVE con difusión previa"})
RENTAL_METHOD = "Locación de Inmuebles"

T02_PERCENTILE = 0.05
T02_MIN_GROUP = 30
T04_LOWER = 0.95  # estimate within [95%, 100%) of the ceiling (bunching measured in 2024 data)
T05_WINDOW = timedelta(days=30)
T05_TITLE_SIMILARITY = 80.0  # rapidfuzz token_sort_ratio of normalised titles: same object
T07_RATIO = 1.10
T08_RATIO = 0.20
T09_SHARE = 0.5
T09_MIN_BUYER_AWARDS = 10
T09_MIN_WINS = 3


@dataclass(frozen=True)
class FlagResult:
    status: str
    value: float | None = None
    threshold: float | None = None
    evidence: str | None = None


def _na(reason: str) -> FlagResult:
    return FlagResult(NA, evidence=reason)


@dataclass
class Context:
    window_p5: dict[str, float] = field(default_factory=dict)  # method -> days
    buyer_awarded: dict[str, int] = field(default_factory=dict)  # buyer -> awarded tenders
    buyer_wins: dict[tuple[str, int], int] = field(default_factory=dict)  # (buyer, entity) -> n
    split: dict[str, tuple[int, float]] = field(default_factory=dict)  # ocid -> (n, sum/ceiling)


def window_days(f: TenderFacts) -> float | None:
    """Days from publication of the call to the offer deadline (None if unknown or negative)."""
    if f.date_published is None or f.tender_end is None:
        return None
    days = (f.tender_end - f.date_published).total_seconds() / 86400
    return days if days >= 0 else None


def percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile (same convention as Postgres percentile_cont)."""
    xs = sorted(values)
    pos = (len(xs) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def _ceiling(f: TenderFacts) -> int | None:
    if f.currency != "PYG" or f.date_published is None:
        return None
    return ceiling_pyg(f.method, f.date_published.date())


def build_context(facts: Sequence[TenderFacts]) -> Context:
    ctx = Context()
    windows: dict[str, list[float]] = defaultdict(list)
    for f in facts:
        w = window_days(f)
        if f.method and w is not None:
            windows[f.method].append(w)
    ctx.window_p5 = {
        m: percentile(ws, T02_PERCENTILE) for m, ws in windows.items() if len(ws) >= T02_MIN_GROUP
    }

    awarded: Counter[str] = Counter()
    wins: Counter[tuple[str, int]] = Counter()
    for f in facts:
        if f.buyer_id and f.winner_entities:
            awarded[f.buyer_id] += 1
            for e in f.winner_entities:
                wins[(f.buyer_id, e)] += 1
    ctx.buyer_awarded, ctx.buyer_wins = dict(awarded), dict(wins)

    groups: dict[tuple[str, str], list[TenderFacts]] = defaultdict(list)
    for f in facts:
        ceiling = _ceiling(f)
        eligible = ceiling and f.buyer_id and f.method and f.title and f.estimate is not None
        if eligible and f.estimate is not None and ceiling and 0 < f.estimate < ceiling:
            groups[(str(f.buyer_id), str(f.method))].append(f)
    for group in groups.values():
        group.sort(key=lambda g: (g.date_published, g.ocid))
        titles = {g.ocid: normalise_name(g.title or "") for g in group}
        for f in group:
            assert f.date_published is not None and f.estimate is not None
            near = [
                g
                for g in group
                if g.date_published is not None
                and abs(g.date_published - f.date_published) <= T05_WINDOW
                and fuzz.token_sort_ratio(titles[f.ocid], titles[g.ocid]) >= T05_TITLE_SIMILARITY
            ]
            ceiling = _ceiling(f)
            assert ceiling is not None
            total = sum((g.estimate or Decimal(0) for g in near), Decimal(0))
            ctx.split[f.ocid] = (len(near), float(total) / ceiling)
    return ctx


def t01_single_bidder(f: TenderFacts, ctx: Context) -> FlagResult:
    if f.method is None or f.status is None:
        return _na("procedure or status unknown")
    if f.method in NON_OPEN_METHODS or f.procurement_method == "direct":
        return _na("non-competitive procedure (see T03)")
    if f.status != "complete":
        return _na(f"tender status {f.status}")
    if f.n_tenderers is None or f.n_tenderers == 0:
        return _na("no tenderers listed")
    status = FIRED if f.n_tenderers == 1 else CLEAR
    return FlagResult(status, f.n_tenderers, 1, f"{f.n_tenderers} tenderer(s); {f.method}")


def t02_short_window(f: TenderFacts, ctx: Context) -> FlagResult:
    days = window_days(f)
    if days is None or f.method is None:
        return _na("publication date or offer deadline missing")
    p5 = ctx.window_p5.get(f.method)
    if p5 is None:
        return _na(f"fewer than {T02_MIN_GROUP} tenders of type {f.method} to calibrate")
    note = f"{days:.1f} days from publication to deadline; 5th percentile for {f.method} {p5:.1f}"
    legal = MIN_WINDOW_DAYS.get(f.method)
    if legal is not None and days < legal:
        note += f"; under {legal} days (Ley 2051 Art. 21 minimum, if the call falls under that law)"
    return FlagResult(FIRED if days < p5 else CLEAR, round(days, 2), round(p5, 2), note)


def t03_non_open(f: TenderFacts, ctx: Context) -> FlagResult:
    if f.method is None and f.procurement_method is None:
        return _na("procedure unknown")
    fired = (f.method in NON_OPEN_METHODS) or f.procurement_method == "direct"
    return FlagResult(FIRED if fired else CLEAR, evidence=f"{f.method} ({f.procurement_method})")


def t04_threshold_hugging(f: TenderFacts, ctx: Context) -> FlagResult:
    ceiling = _ceiling(f)
    if ceiling is None:
        return _na("no sourced ceiling for this procedure, currency or publication date")
    if f.estimate is None or f.estimate <= 0:
        return _na("no estimated value")
    ratio = float(f.estimate) / ceiling
    fired = T04_LOWER <= ratio < 1.0
    note = f"estimate is {ratio:.1%} of the {f.method} ceiling ({ceiling:,} PYG)"
    return FlagResult(FIRED if fired else CLEAR, round(ratio, 4), T04_LOWER, note)


def t05_split_purchase(f: TenderFacts, ctx: Context) -> FlagResult:
    if f.ocid not in ctx.split:
        return _na("not a below-ceiling PYG tender with buyer, title and sourced ceiling")
    n, ratio = ctx.split[f.ocid]
    fired = n >= 2 and ratio > 1.0
    note = (
        f"{n} {f.method} tender(s) by this buyer for a similar object within "
        f"{T05_WINDOW.days} days sum to {ratio:.0%} of the ceiling"
    )
    return FlagResult(FIRED if fired else CLEAR, round(ratio, 4), 1.0, note)


def t06_round_award(f: TenderFacts, ctx: Context) -> FlagResult:
    if f.method == RENTAL_METHOD:
        return _na("rental contracts are usually round amounts")
    if f.round_award is None:
        return _na("no active PYG award")
    return FlagResult(
        FIRED if f.round_award else CLEAR,
        evidence="an active award is a multiple of 10,000,000 PYG"
        if f.round_award
        else "no award is a multiple of 10,000,000 PYG",
    )


def t07_award_above_estimate(f: TenderFacts, ctx: Context) -> FlagResult:
    if f.estimate is None or f.estimate <= 0:
        return _na("no estimated value")
    if f.award_sum is None or f.award_sum <= 0:
        return _na("no active award in the tender's currency")
    ratio = float(f.award_sum) / float(f.estimate)
    note = f"active awards total {ratio:.0%} of the estimate"
    return FlagResult(FIRED if ratio > T07_RATIO else CLEAR, round(ratio, 4), T07_RATIO, note)


def t08_large_amendment(f: TenderFacts, ctx: Context) -> FlagResult:
    if f.amendment_ratio is None:
        return _na("no contract with a value")
    r = f.amendment_ratio
    note = f"amendments add {r:.0%} to the largest-ratio contract"
    return FlagResult(FIRED if r > T08_RATIO else CLEAR, round(r, 4), T08_RATIO, note)


def t09_repeat_winner(f: TenderFacts, ctx: Context) -> FlagResult:
    if f.buyer_id is None or not f.winner_entities:
        return _na("no buyer or no active award")
    awarded = ctx.buyer_awarded.get(f.buyer_id, 0)
    if awarded < T09_MIN_BUYER_AWARDS:
        return _na(f"buyer has fewer than {T09_MIN_BUYER_AWARDS} awarded tenders")
    best = max(ctx.buyer_wins.get((f.buyer_id, e), 0) for e in f.winner_entities)
    share = best / awarded
    fired = share >= T09_SHARE and best >= T09_MIN_WINS
    note = f"a winner of this tender won {best} of the buyer's {awarded} awarded tenders"
    return FlagResult(FIRED if fired else CLEAR, round(share, 4), T09_SHARE, note)


Rule = Callable[[TenderFacts, Context], FlagResult]
RULES: dict[str, Rule] = {
    "T01": t01_single_bidder,
    "T02": t02_short_window,
    "T03": t03_non_open,
    "T04": t04_threshold_hugging,
    "T05": t05_split_purchase,
    "T06": t06_round_award,
    "T07": t07_award_above_estimate,
    "T08": t08_large_amendment,
    "T09": t09_repeat_winner,
}


def evaluate(facts: Sequence[TenderFacts]) -> dict[str, dict[str, FlagResult]]:
    """ocid -> flag id -> result, for every process and every flag."""
    ctx = build_context(facts)
    return {f.ocid: {fid: rule(f, ctx) for fid, rule in RULES.items()} for f in facts}
