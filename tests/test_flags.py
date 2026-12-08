"""Per-tender flags on crafted cases: each fires, stays clear, and reports na on missing data."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from tenderwatch.flags.facts import TenderFacts
from tenderwatch.flags.legal import ceiling_pyg, jornal_on
from tenderwatch.flags.rules import (
    CLEAR,
    FIRED,
    NA,
    Context,
    FlagResult,
    build_context,
    evaluate,
    percentile,
    t01_single_bidder,
    t02_short_window,
    t03_non_open,
    t04_threshold_hugging,
    t05_split_purchase,
    t06_round_award,
    t07_award_above_estimate,
    t08_large_amendment,
    t09_repeat_winner,
)

PUB = datetime(2024, 3, 1, 10, tzinfo=UTC)
DIRECTA_CEILING_2024H1 = 2_000 * 103_091  # 206,182,000 PYG
BASE = TenderFacts(
    ocid="ocds-test-1",
    buyer_id="B1",
    method="Contratación Directa",
    procurement_method="open",
    status="complete",
    category="goods",
    title="Adquisición de insumos de oficina",
    currency="PYG",
    estimate=Decimal(100_000_000),
    date_published=PUB,
    tender_end=PUB + timedelta(days=10),
    n_tenderers=3,
    award_sum=Decimal(95_000_000),
    n_active_awards=1,
    round_award=False,
    winner_entities=frozenset({1}),
    amendment_ratio=0.0,
)
EMPTY = Context()


def status(result: FlagResult) -> str:
    return result.status


# ------------------------------------------------------------------ legal thresholds


def test_jornal_table_matches_sources() -> None:
    assert jornal_on(date(2023, 6, 30)) is None  # before the sourced range
    assert jornal_on(date(2023, 7, 1)) == 103_091
    assert jornal_on(date(2024, 6, 30)) == 103_091
    assert jornal_on(date(2024, 7, 1)) == 107_627
    assert jornal_on(date(2025, 7, 1)) is None  # after the sourced range


def test_ceilings_in_pyg() -> None:
    assert ceiling_pyg("Contratación Directa", date(2024, 3, 1)) == DIRECTA_CEILING_2024H1
    assert ceiling_pyg("Menor cuantía nacional", date(2024, 7, 1)) == 5_000 * 107_627
    assert ceiling_pyg("Concurso de Ofertas", date(2024, 1, 2)) == 10_000 * 103_091
    assert ceiling_pyg("Licitación Pública Nacional", date(2024, 3, 1)) is None
    assert ceiling_pyg(None, date(2024, 3, 1)) is None


# ------------------------------------------------------------------ T01 single bidder


def test_t01() -> None:
    assert status(t01_single_bidder(replace(BASE, n_tenderers=1), EMPTY)) == FIRED
    assert status(t01_single_bidder(BASE, EMPTY)) == CLEAR
    assert status(t01_single_bidder(replace(BASE, n_tenderers=None), EMPTY)) == NA
    assert status(t01_single_bidder(replace(BASE, status="cancelled"), EMPTY)) == NA


def test_t01_does_not_apply_to_non_competitive_procedures() -> None:
    f = replace(BASE, method="Contratación por Excepción", n_tenderers=1)
    assert status(t01_single_bidder(f, EMPTY)) == NA


# ------------------------------------------------------------------ T02 short window


def test_t02_against_method_percentile() -> None:
    ctx = Context(window_p5={"Contratación Directa": 5.0})
    short = replace(BASE, tender_end=PUB + timedelta(days=2))
    assert status(t02_short_window(short, ctx)) == FIRED
    assert status(t02_short_window(BASE, ctx)) == CLEAR
    assert status(t02_short_window(replace(BASE, date_published=None), ctx)) == NA
    assert status(t02_short_window(BASE, EMPTY)) == NA  # group too small to calibrate


def test_t02_notes_the_legal_minimum_for_public_tenders() -> None:
    ctx = Context(window_p5={"Licitación Pública Nacional": 3.0})
    f = replace(BASE, method="Licitación Pública Nacional", tender_end=PUB + timedelta(days=15))
    result = t02_short_window(f, ctx)
    assert result.status == CLEAR
    assert "under 20 days" in (result.evidence or "")


def test_t02_percentiles_are_computed_per_method_from_enough_tenders() -> None:
    facts = [replace(BASE, ocid=f"o{i}", tender_end=PUB + timedelta(days=i + 1)) for i in range(40)]
    ctx = build_context(facts)
    assert ctx.window_p5["Contratación Directa"] == pytest.approx(percentile(range(1, 41), 0.05))
    assert build_context(facts[:10]).window_p5 == {}


# ------------------------------------------------------------------ T03 non-open


def test_t03() -> None:
    assert status(t03_non_open(replace(BASE, method="CVE con difusión previa"), EMPTY)) == FIRED
    assert status(t03_non_open(replace(BASE, procurement_method="direct"), EMPTY)) == FIRED
    assert status(t03_non_open(replace(BASE, method=None, procurement_method=None), EMPTY)) == NA


def test_t03_contratacion_directa_is_competitive_not_non_open() -> None:
    assert status(t03_non_open(BASE, EMPTY)) == CLEAR


# ------------------------------------------------------------------ T04 threshold hugging


def test_t04() -> None:
    hug = replace(BASE, estimate=Decimal(200_000_000))  # 97% of 206,182,000
    assert status(t04_threshold_hugging(hug, EMPTY)) == FIRED
    assert status(t04_threshold_hugging(BASE, EMPTY)) == CLEAR
    at = replace(BASE, estimate=Decimal(DIRECTA_CEILING_2024H1))
    assert status(t04_threshold_hugging(at, EMPTY)) == CLEAR  # at the ceiling is not below it
    assert status(t04_threshold_hugging(replace(hug, currency="USD"), EMPTY)) == NA
    old = replace(hug, date_published=datetime(2021, 5, 1, tzinfo=UTC))
    assert status(t04_threshold_hugging(old, EMPTY)) == NA  # no sourced jornal for 2021


def test_t04_uses_the_jornal_in_force_on_the_publication_date() -> None:
    # 210M is above the H1-2024 ceiling (206.2M) but 97.6% of the H2-2024 one (215.3M).
    f = replace(BASE, estimate=Decimal(210_000_000))
    assert status(t04_threshold_hugging(f, EMPTY)) == CLEAR
    july = replace(f, date_published=datetime(2024, 7, 1, 12, tzinfo=UTC))
    assert status(t04_threshold_hugging(july, EMPTY)) == FIRED


# ------------------------------------------------------------------ T05 split purchase


def test_t05_similar_purchases_by_one_buyer_that_together_exceed_the_ceiling() -> None:
    a = replace(BASE, ocid="a", estimate=Decimal(150_000_000))
    b = replace(BASE, ocid="b", estimate=Decimal(120_000_000), date_published=PUB + timedelta(10))
    other_buyer = replace(b, ocid="c", buyer_id="B2")
    ctx = build_context([a, b, other_buyer])
    assert status(t05_split_purchase(a, ctx)) == FIRED
    assert status(t05_split_purchase(other_buyer, ctx)) == CLEAR


def test_t05_needs_a_similar_object_and_a_short_window() -> None:
    a = replace(BASE, ocid="a", estimate=Decimal(150_000_000))
    unrelated = replace(a, ocid="b", title="Construcción de puente vehicular")
    later = replace(a, ocid="c", date_published=PUB + timedelta(days=60))
    ctx = build_context([a, unrelated, later])
    assert status(t05_split_purchase(a, ctx)) == CLEAR
    assert status(t05_split_purchase(replace(a, ocid="z", currency="USD"), ctx)) == NA


# ------------------------------------------------------------------ T06 round award


def test_t06() -> None:
    assert status(t06_round_award(replace(BASE, round_award=True), EMPTY)) == FIRED
    assert status(t06_round_award(BASE, EMPTY)) == CLEAR
    assert status(t06_round_award(replace(BASE, round_award=None), EMPTY)) == NA
    rental = replace(BASE, method="Locación de Inmuebles", round_award=True)
    assert status(t06_round_award(rental, EMPTY)) == NA


# ------------------------------------------------------------------ T07 award above estimate


def test_t07() -> None:
    over = replace(BASE, award_sum=Decimal(115_000_000))
    assert status(t07_award_above_estimate(over, EMPTY)) == FIRED
    assert status(t07_award_above_estimate(BASE, EMPTY)) == CLEAR
    assert status(t07_award_above_estimate(replace(BASE, award_sum=None), EMPTY)) == NA
    assert status(t07_award_above_estimate(replace(BASE, estimate=None), EMPTY)) == NA


def test_t07_sums_lots_before_comparing() -> None:
    # Two lot awards of 60M each against a 100M estimate: 120% overall, though each lot is 60%.
    f = replace(BASE, award_sum=Decimal(120_000_000), n_active_awards=2)
    assert t07_award_above_estimate(f, EMPTY).value == pytest.approx(1.2)


# ------------------------------------------------------------------ T08 large amendment


def test_t08() -> None:
    assert status(t08_large_amendment(replace(BASE, amendment_ratio=0.35), EMPTY)) == FIRED
    assert status(t08_large_amendment(replace(BASE, amendment_ratio=0.20), EMPTY)) == CLEAR
    assert status(t08_large_amendment(replace(BASE, amendment_ratio=None), EMPTY)) == NA


# ------------------------------------------------------------------ T09 repeat winner


def _buyer_history(n: int, wins_by_entity_7: int) -> list[TenderFacts]:
    return [
        replace(BASE, ocid=f"h{i}", winner_entities=frozenset({7 if i < wins_by_entity_7 else i}))
        for i in range(n)
    ]


def test_t09() -> None:
    facts = _buyer_history(12, 7)
    ctx = build_context(facts)
    assert status(t09_repeat_winner(facts[0], ctx)) == FIRED  # 7 of 12
    assert status(t09_repeat_winner(facts[11], ctx)) == CLEAR
    small = _buyer_history(5, 5)
    assert status(t09_repeat_winner(small[0], build_context(small))) == NA
    assert status(t09_repeat_winner(replace(BASE, winner_entities=frozenset()), ctx)) == NA


def test_t09_counts_a_resolved_entity_once_per_tender() -> None:
    # A consortium merged by entity resolution wins as one entity, not twice.
    facts = _buyer_history(12, 0)
    facts[0] = replace(facts[0], winner_entities=frozenset({99}))
    facts[1] = replace(facts[1], winner_entities=frozenset({99}))
    ctx = build_context(facts)
    assert ctx.buyer_wins[("B1", 99)] == 2
    assert status(t09_repeat_winner(facts[0], ctx)) == CLEAR


# ------------------------------------------------------------------ whole run


def test_evaluate_returns_every_flag_for_every_tender() -> None:
    out = evaluate([BASE, replace(BASE, ocid="ocds-test-2")])
    assert set(out) == {"ocds-test-1", "ocds-test-2"}
    assert all(len(flags) == 9 for flags in out.values())
    assert {r.status for flags in out.values() for r in flags.values()} <= {FIRED, CLEAR, NA}
