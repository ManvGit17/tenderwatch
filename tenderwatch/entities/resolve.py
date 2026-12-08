"""Resolve supplier keys into legal entities, conservatively (ADR 0005).

In Paraguay the RUC is the legal identity, so suppliers are already keyed by it (rule R1). The
only merge made on top of that is R2: a consortium registered first under a DNCP provisional id
(`DNCP-00xxxx`) and later under a RUC, when the two have the same normalised name AND the same,
non-empty set of member RUCs (from DNCP's consortium pages). Everything weaker is recorded as a
*relation* between two distinct entities, never as a merge:

- `same_name_different_id` (R3): equal normalised names, different keys;
- `possible_same_foreign_firm` (R4): as R3, where one side has no tax ID (a foreign party id);
- `similar_name` (R5): companies whose names are close (rapidfuzz token_set_ratio ≥ 92).

Natural persons are never merged or related by name. A wrong merge would invent co-bidding
that never happened; a relation only asks an analyst to look.

`python -m tenderwatch.entities.resolve` rebuilds entities, entity_suppliers, supplier_relations
and consortium_members in one transaction; the result depends only on the suppliers table and
the consortium-members file, so re-running it yields the same rows.
"""

from __future__ import annotations

import argparse
import hashlib
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import combinations

from rapidfuzz import fuzz
from sqlalchemy import Connection, Engine, insert, select, text

from tenderwatch.datasets import load_manifest, sha256_file
from tenderwatch.db import get_engine
from tenderwatch.entities import consortia
from tenderwatch.entities.names import block_key, normalise_name
from tenderwatch.model.tables import (
    ConsortiumMember,
    Entity,
    EntitySupplier,
    Supplier,
    SupplierName,
    SupplierRelation,
)

PERSON, CONSORTIUM, COMPANY, FOREIGN = "person", "consortium", "company", "foreign"
PROVISIONAL_PREFIX = "DNCP-"
FUZZY_THRESHOLD = 92.0
MIN_FUZZY_TOKENS = 2

R1, R2 = "R1_tax_id", "R2_consortium_members"
SAME_NAME = "same_name_different_id"
FOREIGN_NAME = "possible_same_foreign_firm"
SIMILAR = "similar_name"


@dataclass(frozen=True)
class SupplierRec:
    id: int
    scheme: str
    identifier: str
    kind: str
    names: tuple[str, ...]  # every name the key appeared under; latest first

    @property
    def provisional(self) -> bool:
        return self.identifier.startswith(PROVISIONAL_PREFIX)


@dataclass(frozen=True)
class Assignment:
    entity_id: int
    rule: str
    confidence: float
    evidence: str | None = None


@dataclass(frozen=True, order=True)
class Relation:
    a: int
    b: int
    relation: str
    score: float | None = None
    evidence: str | None = None


@dataclass
class Resolution:
    assignments: dict[int, Assignment] = field(default_factory=dict)
    relations: list[Relation] = field(default_factory=list)
    entity_kinds: dict[int, str] = field(default_factory=dict)

    def entity_of(self, supplier_id: int) -> int:
        return self.assignments[supplier_id].entity_id

    def merged(self, a: int, b: int) -> bool:
        return self.entity_of(a) == self.entity_of(b)


# Joint groupings of several firms: consortia, and co-insurance groupings ("Coaseguro").
GROUPING_TYPES = frozenset({"consorcio", "coaseguro"})


def kind_of(
    *,
    scheme: str,
    is_natural_person: bool,
    is_consortium: bool,
    legal_entity_type: str | None = None,
) -> str:
    if is_natural_person:
        return PERSON
    if is_consortium or (legal_entity_type or "").strip().lower() in GROUPING_TYPES:
        return CONSORTIUM
    if scheme != "PY-RUC":
        return FOREIGN
    return COMPANY


def _members_note(a: frozenset[str] | None, b: frozenset[str] | None) -> str:
    if not a or not b:
        return "members unknown for at least one side"
    if a == b:
        return f"identical member sets ({len(a)} members)"
    return f"member sets differ ({len(a & b)} shared of {len(a | b)})"


def _r2_merges(
    recs: Sequence[SupplierRec], members: Mapping[str, frozenset[str]]
) -> dict[int, tuple[int, str]]:
    """provisional supplier id -> (RUC supplier id it merges into, evidence)."""
    by_name: dict[str, list[SupplierRec]] = defaultdict(list)
    for r in recs:
        if r.kind == CONSORTIUM:
            for n in {normalise_name(x) for x in r.names}:
                by_name[n].append(r)
    candidates: dict[int, set[int]] = defaultdict(set)
    for group in by_name.values():
        for p in group:
            if not p.provisional or not members.get(p.identifier):
                continue
            for q in group:
                if not q.provisional and members.get(q.identifier) == members[p.identifier]:
                    candidates[p.id].add(q.id)
    merges: dict[int, tuple[int, str]] = {}
    ident = {r.id: r.identifier for r in recs}
    for pid, targets in candidates.items():
        if len(targets) != 1:  # several RUC consortia match: ambiguous, so no merge
            continue
        size = len(members[ident[pid]])
        merges[pid] = (next(iter(targets)), f"same name; identical member sets ({size} members)")
    return merges


def _pairs_same_name(recs: Sequence[SupplierRec]) -> Iterable[tuple[SupplierRec, SupplierRec]]:
    by_name: dict[str, list[SupplierRec]] = defaultdict(list)
    for r in recs:
        for n in {normalise_name(x) for x in r.names}:
            if n:
                by_name[n].append(r)
    seen: set[tuple[int, int]] = set()
    for name in sorted(by_name):
        group = sorted({r.id: r for r in by_name[name]}.values(), key=lambda r: r.id)
        for a, b in combinations(group, 2):
            if (a.id, b.id) not in seen:
                seen.add((a.id, b.id))
                yield a, b


def _pairs_similar(
    recs: Sequence[SupplierRec], threshold: float = FUZZY_THRESHOLD
) -> Iterable[tuple[SupplierRec, SupplierRec, float]]:
    blocks: dict[str, list[tuple[SupplierRec, str]]] = defaultdict(list)
    for r in recs:
        if r.kind != COMPANY or not r.names:
            continue
        key = block_key(r.names[0])
        if key:
            blocks[key].append((r, normalise_name(r.names[0])))
    for key in sorted(blocks):
        for (a, na), (b, nb) in combinations(sorted(blocks[key], key=lambda x: x[0].id), 2):
            if na == nb or min(len(na.split()), len(nb.split())) < MIN_FUZZY_TOKENS:
                continue
            score = fuzz.token_set_ratio(na, nb)
            if score >= threshold:
                yield a, b, round(float(score), 1)


def resolve(recs: Sequence[SupplierRec], members: Mapping[str, frozenset[str]]) -> Resolution:
    """Pure resolution: no database. `members` maps a consortium identifier to member RUCs."""
    recs = sorted(recs, key=lambda r: r.id)
    res = Resolution()
    merges = _r2_merges(recs, members)
    for r in recs:
        if r.id in merges:
            target, evidence = merges[r.id]
            res.assignments[r.id] = Assignment(target, R2, 0.95, evidence)
        else:
            res.assignments[r.id] = Assignment(r.id, R1, 1.0)
            res.entity_kinds[r.id] = r.kind

    named = [r for r in recs if r.kind != PERSON and r.names]
    rels: dict[tuple[int, int, str], Relation] = {}
    for a, b in _pairs_same_name(named):
        if res.merged(a.id, b.id):
            continue
        if FOREIGN in (a.kind, b.kind):
            rel = Relation(a.id, b.id, FOREIGN_NAME, None, "same normalised name; no tax ID")
        else:
            note = "different identifiers"
            if a.kind == CONSORTIUM and b.kind == CONSORTIUM:
                note += "; " + _members_note(members.get(a.identifier), members.get(b.identifier))
            rel = Relation(a.id, b.id, SAME_NAME, None, note)
        rels[(rel.a, rel.b, rel.relation)] = rel
    for a, b, score in _pairs_similar(named):
        rel = Relation(a.id, b.id, SIMILAR, score, "rapidfuzz token_set_ratio")
        rels[(rel.a, rel.b, rel.relation)] = rel
    res.relations = sorted(rels.values())
    return res


def near_misses(
    recs: Sequence[SupplierRec], floor: float
) -> list[tuple[SupplierRec, SupplierRec, float]]:
    """Company pairs scoring in [floor, FUZZY_THRESHOLD): used to test the threshold from below."""
    return [(a, b, score) for a, b, score in _pairs_similar(recs, floor) if score < FUZZY_THRESHOLD]


# ---------------------------------------------------------------- database side


def load_records(conn: Connection) -> list[SupplierRec]:
    names: dict[int, list[str]] = defaultdict(list)
    for sid, name in conn.execute(
        select(SupplierName.supplier_id, SupplierName.name).order_by(
            SupplierName.supplier_id, SupplierName.name
        )
    ):
        names[int(sid)].append(str(name))
    recs = []
    for s in conn.execute(select(Supplier).order_by(Supplier.id)).mappings():
        latest = s["latest_name"]
        variants = [n for n in names.get(int(s["id"]), []) if n != latest]
        recs.append(
            SupplierRec(
                id=int(s["id"]),
                scheme=str(s["scheme"]),
                identifier=str(s["identifier"]),
                kind=kind_of(
                    scheme=str(s["scheme"]),
                    is_natural_person=bool(s["is_natural_person"]),
                    is_consortium=bool(s["is_consortium"]),
                    legal_entity_type=s["legal_entity_type"],
                ),
                names=tuple(([latest] if latest else []) + variants),
            )
        )
    return recs


def load_members() -> dict[str, frozenset[str]]:
    """Consortium → member RUCs from the fetched file, verified against the manifest."""
    entry = load_manifest(consortia.MANIFEST).get(consortia.MANIFEST_KEY)
    if entry is None or not consortia.OUT.exists():
        return {}
    if sha256_file(consortia.OUT) != entry.sha256:
        raise SystemExit(f"{consortia.OUT} does not match its manifest hash; re-run make consortia")
    out: dict[str, set[str]] = defaultdict(set)
    for row in consortia.read_csv(consortia.OUT):
        if row.status == consortia.FOUND and row.member_identifier != row.consortium_identifier:
            out[row.consortium_identifier].add(row.member_identifier)
    return {k: frozenset(v) for k, v in out.items()}


OWNED_TABLES = ("supplier_relations", "entity_suppliers", "entities", "consortium_members")


def rebuild(engine: Engine, members: Mapping[str, frozenset[str]] | None = None) -> Resolution:
    """Rebuild the entity tables. `members` defaults to the fetched consortium-members file."""
    members = load_members() if members is None else members
    with engine.begin() as conn:
        recs = load_records(conn)
        res = resolve(recs, members)
        for t in OWNED_TABLES:
            conn.execute(text(f"delete from {t}"))  # noqa: S608 - fixed names
        sizes: dict[int, int] = defaultdict(int)
        for a in res.assignments.values():
            sizes[a.entity_id] += 1
        conn.execute(
            insert(Entity),
            [{"id": e, "kind": k, "n_suppliers": sizes[e]} for e, k in res.entity_kinds.items()],
        )
        conn.execute(
            insert(EntitySupplier),
            [
                {
                    "supplier_id": sid,
                    "entity_id": a.entity_id,
                    "rule": a.rule,
                    "confidence": a.confidence,
                    "evidence": a.evidence,
                }
                for sid, a in res.assignments.items()
            ],
        )
        if res.relations:
            conn.execute(
                insert(SupplierRelation),
                [
                    {
                        "a_supplier_id": r.a,
                        "b_supplier_id": r.b,
                        "relation": r.relation,
                        "score": r.score,
                        "evidence": r.evidence,
                    }
                    for r in res.relations
                ],
            )
        ids = {(r.scheme, r.identifier): r.id for r in recs}
        rows = [
            {
                "consortium_supplier_id": ids[("PY-RUC", c)],
                "member_identifier": m,
                "member_supplier_id": ids.get(("PY-RUC", m)),
            }
            for c, ms in sorted(members.items())
            if ("PY-RUC", c) in ids
            for m in sorted(ms)
        ]
        if rows:
            conn.execute(insert(ConsortiumMember), rows)
    return res


TABLE_ORDER: dict[str, str] = {
    "entities": "id",
    "entity_suppliers": "supplier_id",
    "supplier_relations": "a_supplier_id, b_supplier_id, relation",
    "consortium_members": "consortium_supplier_id, member_identifier",
}


def table_fingerprint(engine: Engine) -> dict[str, str]:
    """sha256 of each owned table's rows in key order (used to prove re-runs are identical)."""
    out = {}
    with engine.connect() as conn:
        for t, order in TABLE_ORDER.items():
            digest = hashlib.sha256()
            for row in conn.execute(text(f"select * from {t} order by {order}")):  # noqa: S608
                digest.update(repr(tuple(row)).encode())
            out[t] = digest.hexdigest()[:16]
    return out


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    engine = get_engine()
    res = rebuild(engine)
    by_rule: dict[str, int] = defaultdict(int)
    for a in res.assignments.values():
        by_rule[a.rule] += 1
    by_rel: dict[str, int] = defaultdict(int)
    for r in res.relations:
        by_rel[r.relation] += 1
    print(f"suppliers {len(res.assignments):,} -> entities {len(res.entity_kinds):,}")
    for k, v in sorted(by_rule.items()):
        print(f"  {k:24} {v:,}")
    for k, v in sorted(by_rel.items()):
        print(f"  relation {k:26} {v:,}")
    for t, h in table_fingerprint(engine).items():
        print(f"  fingerprint {t:20} {h}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
