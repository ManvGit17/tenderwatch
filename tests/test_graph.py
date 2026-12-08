"""Graph indicators on small hand-built markets (synthetic entity ids, no real identifiers)."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from tenderwatch.graph.build import EntityInfo, Proc, assemble
from tenderwatch.graph.indicators import (
    buyer_concentration,
    clusters,
    entity_stats,
    hhi,
    lose_probability_log10,
    pair_stats,
    rotation_test,
)
from tenderwatch.graph.query import co_bidders
from tenderwatch.privacy import display_identifier, mask_identifier

T0 = datetime(2024, 1, 1, tzinfo=UTC)


def proc(i: int, bidders: set[int], winners: set[int], buyer: str = "B1") -> Proc:
    return Proc(f"p{i:03d}", buyer, T0 + timedelta(days=i), frozenset(bidders), frozenset(winners))


def graph(procs: list[Proc], **kw: object):  # type: ignore[no-untyped-def]
    ids = {e for p in procs for e in p.bidders}
    ents = {e: EntityInfo("company", f"8000{e:04d}-1", False) for e in ids}
    return assemble({p.ocid: p for p in procs}, ents, **kw)  # type: ignore[arg-type]


# ------------------------------------------------------------------ G01 HHI


def test_hhi_known_values() -> None:
    assert hhi([5.0]) == pytest.approx(10_000)
    assert hhi([1.0, 1.0, 1.0, 1.0]) == pytest.approx(2_500)
    assert hhi([0.0]) is None


def test_buyer_concentration_needs_enough_awards() -> None:
    procs = [proc(i, {1, 2}, {1}) for i in range(10)]
    awarded = {(p.ocid, 1): Decimal(100) for p in procs}
    out = buyer_concentration(graph(procs, awarded_pyg=awarded))
    assert out[0].hhi == pytest.approx(10_000) and out[0].top_entity_id == 1
    small = buyer_concentration(graph(procs[:9], awarded_pyg=awarded))
    assert small[0].hhi is None


# ------------------------------------------------------------------ G03 consistent loser


def test_lose_probability_matches_hand_computation() -> None:
    # 3 bidders / 1 winner, then 4 bidders / 2 winners: P(lose both) = 2/3 * 1/2 = 1/3.
    ps = [proc(1, {1, 2, 3}, {1}), proc(2, {1, 2, 3, 4}, {1, 3})]
    assert lose_probability_log10(ps) == pytest.approx(math.log10(1 / 3))


def test_consistent_loser_pair() -> None:
    procs = [proc(i, {1, 2, 3}, {1 if i % 2 else 3}) for i in range(8)]
    stats = pair_stats(graph(procs))
    s = stats[(1, 2)]
    assert (s.n_cobid, s.a_wins, s.b_wins, s.loser) == (8, 4, 0, 2)
    assert s.loser_score == pytest.approx(-8 * math.log10(2 / 3), abs=1e-3)
    assert stats[(1, 3)].loser is None  # both win


# ------------------------------------------------------------------ G04, G05


def test_exclusivity_and_consortium_overlap() -> None:
    procs = [proc(i, {1, 2}, {1}) for i in range(3)] + [proc(9, {2, 1}, {2}, buyer="B2")]
    procs.append(proc(10, {50, 51}, {50}, buyer="B3"))
    ents = {
        e.entity_id: e for e in entity_stats(graph(procs, consortium_members={50: frozenset({51})}))
    }
    assert ents[1].exclusive_buyer_id == "B1" and ents[1].exclusive_share == pytest.approx(1.0)
    assert ents[2].exclusive_buyer_id is None  # one win only
    assert ents[50].consortium_overlap == 1 and ents[1].consortium_overlap == 0


# ------------------------------------------------------------------ G02 rotation


def _ring_market(n: int, rotate: bool, seed: int = 7) -> list[Proc]:
    """Ring 1-4 and cover firm 5 bid on every process with 2 outsiders from a pool of 30."""
    rng = random.Random(seed)
    procs = []
    for i in range(n):
        outsiders = set(rng.sample(range(100, 130), 2))
        bidders = {1, 2, 3, 4, 5} | outsiders
        winner = (i % 4) + 1 if rotate else rng.choice(sorted(bidders))
        procs.append(proc(i, bidders, {winner}))
    return procs


def test_planted_rotation_ring_is_flagged() -> None:
    g = graph(_ring_market(40, rotate=True))
    # The ring lands in one bounded group; outsiders who only ever bid beside it may join it.
    (group,) = [c for c in clusters(g) if 1 in c]
    assert {1, 2, 3, 4, 5} <= set(group) and len(group) <= 12
    assert rotation_test(g, group, seed=1).flagged
    r = rotation_test(g, [1, 2, 3, 4, 5], seed=1)
    assert r.flagged and r.group_win_share == 1.0 and r.repeat_wins == 0
    assert (r.null_p_share or 1) < 0.01 and (r.null_p_alternation or 1) < 0.05


def test_random_market_is_not_flagged() -> None:
    g = graph(_ring_market(40, rotate=False))
    assert not rotation_test(g, [1, 2, 3, 4, 5], seed=1).flagged


def test_null_model_needs_enough_shared_processes() -> None:
    g = graph(_ring_market(9, rotate=True))
    r = rotation_test(g, [1, 2, 3, 4, 5], seed=1)
    assert r.n_shared == 9 and r.null_p_share is None and not r.flagged


def test_clusters_are_reproducible_and_bounded() -> None:
    g = graph(_ring_market(40, rotate=True))
    assert clusters(g) == clusters(g)
    assert all(2 <= len(c) <= 12 for c in clusters(g))


# ------------------------------------------------------------------ query and masking


def test_co_bidders_counts() -> None:
    procs = [proc(1, {1, 2, 3}, {2}), proc(2, {1, 2}, {1}), proc(3, {2, 3}, {3})]
    rows = {(c.entity_id, c.shared, c.their_wins, c.my_wins) for c in co_bidders(graph(procs), 1)}
    assert rows == {(2, 2, 1, 1), (3, 1, 0, 0)}
    assert co_bidders(graph(procs), 999) == []


def test_mask_is_stable_keyed_and_hides_the_identifier() -> None:
    a = mask_identifier("1234567-8", salt="k1")
    assert a == mask_identifier(" 1234567-8 ", salt="k1")
    assert a != mask_identifier("1234567-8", salt="k2")
    assert a.startswith("PF-") and len(a) == 11 and "1234567" not in a
    assert display_identifier("80000001-1", is_natural_person=False, salt="k1") == "80000001-1"
    assert display_identifier("1234567-8", is_natural_person=True, salt="k1") == a


def test_mask_refuses_an_empty_key() -> None:
    with pytest.raises(RuntimeError):
        mask_identifier("1234567-8", salt="")
