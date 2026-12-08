"""Check entity resolution against a hand-labelled set of supplier pairs.

`eval/entities/labelled_pairs.csv` holds candidate pairs (companies and consortia only, never
natural persons), identified by scheme + identifier, with the evidence used to label them and a
label: `same` (one legal entity) or `different`. Names are not stored in the file; look them up
on contrataciones.gov.py by identifier.

    --sample   (re)draw 30 candidate pairs from the current resolution, keeping existing labels
    (default)  score the resolver's merge decisions against the labels and write
               docs/entity-resolution.md

A pair counts as merged when both suppliers belong to the same entity.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
from collections import Counter
from pathlib import Path

from sqlalchemy import Connection, text

from tenderwatch.db import get_engine
from tenderwatch.entities import consortia
from tenderwatch.entities.resolve import FUZZY_THRESHOLD, load_records, near_misses

ROOT = Path(__file__).resolve().parents[2]
PAIRS = ROOT / "eval" / "entities" / "labelled_pairs.csv"
REPORT = ROOT / "docs" / "entity-resolution.md"
FIELDS = (
    "a_scheme",
    "a_identifier",
    "b_scheme",
    "b_identifier",
    "candidate",
    "evidence",
    "label",
    "label_basis",
)
SAMPLE_SIZE = 30
# Quotas per candidate kind (filled in order; leftovers go to the next kind).
QUOTAS = (
    ("R2_consortium_members", 10),
    ("same_name_different_id", 10),
    ("possible_same_foreign_firm", 4),
    ("similar_name", 6),
    ("near_miss", 30),  # fills the rest: company pairs just below the fuzzy threshold
)
NEAR_MISS_FLOOR = 85.0


def _key(a: str, b: str) -> str:
    return hashlib.sha256(f"{a}|{b}".encode()).hexdigest()


def candidates(conn: Connection) -> list[dict[str, str]]:
    """Merged pairs (R2) and related-but-separate pairs, never involving natural persons."""
    merged = conn.execute(
        text(
            "select sa.scheme, sa.identifier, sb.scheme, sb.identifier, es.rule, es.evidence "
            "from entity_suppliers es join suppliers sa on sa.id = es.supplier_id "
            "join suppliers sb on sb.id = es.entity_id where es.supplier_id <> es.entity_id"
        )
    ).all()
    related = conn.execute(
        text(
            "select sa.scheme, sa.identifier, sb.scheme, sb.identifier, r.relation, "
            "coalesce(r.evidence, '') || coalesce(' ' || r.score::text, '') "
            "from supplier_relations r join suppliers sa on sa.id = r.a_supplier_id "
            "join suppliers sb on sb.id = r.b_supplier_id "
            "where not sa.is_natural_person and not sb.is_natural_person"
        )
    ).all()
    out = []
    for row in [*merged, *related]:
        out.append(dict(zip(FIELDS[:6], (str(x) for x in row), strict=True)))
    for a, b, score in near_misses(load_records(conn), NEAR_MISS_FLOOR):
        out.append(
            {
                "a_scheme": a.scheme,
                "a_identifier": a.identifier,
                "b_scheme": b.scheme,
                "b_identifier": b.identifier,
                "candidate": "near_miss",
                "evidence": f"rapidfuzz token_set_ratio {score} (below threshold)",
            }
        )
    return out


def read_pairs(path: Path = PAIRS) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def write_pairs(rows: list[dict[str, str]], path: Path = PAIRS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def sample(conn: Connection) -> list[dict[str, str]]:
    existing = {(r["a_identifier"], r["b_identifier"]): r for r in read_pairs()}
    pool: dict[str, list[dict[str, str]]] = {}
    for c in candidates(conn):
        pool.setdefault(c["candidate"], []).append(c)
    for rows in pool.values():
        rows.sort(key=lambda r: _key(r["a_identifier"], r["b_identifier"]))
    chosen: list[dict[str, str]] = []
    carry = 0
    for kind, quota in QUOTAS:
        take = pool.get(kind, [])[: quota + carry]
        carry = quota + carry - len(take)
        chosen.extend(take)
    for row in chosen:
        old = existing.get((row["a_identifier"], row["b_identifier"]), {})
        row["label"] = old.get("label", "")
        row["label_basis"] = old.get("label_basis", "")
    return chosen[:SAMPLE_SIZE]


def _merged(conn: Connection, a: tuple[str, str], b: tuple[str, str]) -> bool:
    q = text(
        "select es.entity_id from entity_suppliers es join suppliers s on s.id = es.supplier_id "
        "where s.scheme = :scheme and s.identifier = :identifier"
    )
    ea = conn.execute(q, {"scheme": a[0], "identifier": a[1]}).scalar_one()
    eb = conn.execute(q, {"scheme": b[0], "identifier": b[1]}).scalar_one()
    return bool(ea == eb)


def _scalar(conn: Connection, sql: str) -> int:
    return int(conn.execute(text(sql)).scalar_one())


def fetch_status() -> Counter[str]:
    """Per-consortium outcome of `make consortia`, counting self-only pages separately."""
    if not consortia.OUT.exists():
        return Counter()
    status: dict[str, str] = {}
    others: dict[str, int] = Counter()
    for r in consortia.read_csv(consortia.OUT):
        status[r.consortium_identifier] = r.status
        if r.status == consortia.FOUND and r.member_identifier != r.consortium_identifier:
            others[r.consortium_identifier] += 1
    out = Counter(status.values())
    out["only_self"] = sum(1 for k, v in status.items() if v == consortia.FOUND and not others[k])
    return out


def report(conn: Connection, pairs: list[dict[str, str]]) -> tuple[str, int]:
    tally: Counter[str] = Counter()
    wrong: list[str] = []
    for p in pairs:
        merged = _merged(
            conn, (p["a_scheme"], p["a_identifier"]), (p["b_scheme"], p["b_identifier"])
        )
        same = p["label"] == "same"
        cell = {(True, True): "tp", (True, False): "fp", (False, True): "fn", (False, False): "tn"}
        tally[cell[(merged, same)]] += 1
        if merged != same:
            wrong.append(f"{p['a_identifier']} / {p['b_identifier']} ({p['candidate']})")
    unlabelled = sum(1 for p in pairs if p["label"] not in ("same", "different"))
    tp, fp, fn = tally["tp"], tally["fp"], tally["fn"]
    precision = f"{tp / (tp + fp):.2f}" if tp + fp else "n/a"
    recall = f"{tp / (tp + fn):.2f}" if tp + fn else "n/a"

    rules = conn.execute(
        text("select rule, count(*) from entity_suppliers group by rule order by rule")
    ).all()
    kinds = conn.execute(
        text("select kind, count(*), sum(n_suppliers) from entities group by kind order by kind")
    ).all()
    rels = conn.execute(
        text("select relation, count(*) from supplier_relations group by relation order by 1")
    ).all()
    n_cons = _scalar(conn, "select count(*) from suppliers where is_consortium")
    with_members = _scalar(
        conn, "select count(distinct consortium_supplier_id) from consortium_members"
    )
    member_rows = _scalar(conn, "select count(*) from consortium_members")
    linked = _scalar(conn, "select count(member_supplier_id) from consortium_members")
    status = fetch_status()

    lines = [
        "# Entity resolution",
        "",
        "Generated by `make entities-check` (`eval/entities/check.py`) after `make resolve`. "
        "Do not edit by hand. Rules: [ADR 0005](adr/0005-entity-resolution.md).",
        "",
        "## Entities",
        "",
        "| Kind | Entities | Supplier keys |",
        "|---|---:|---:|",
        *[f"| {k} | {n:,} | {s:,} |" for k, n, s in kinds],
        "",
        "| Rule | Supplier keys |",
        "|---|---:|",
        *[f"| {r} | {n:,} |" for r, n in rules],
        "",
        "## Relations (distinct entities, flagged for review, never merged)",
        "",
        "| Relation | Pairs |",
        "|---|---:|",
        *[f"| {r} | {n:,} |" for r, n in rels],
        "",
        f"`similar_name` uses rapidfuzz `token_set_ratio` ≥ {FUZZY_THRESHOLD:g} on companies "
        "with at least two name tokens, blocked by first significant token. Natural persons are "
        "excluded from every name rule.",
        "",
        "## Consortium membership (DNCP public consortium pages)",
        "",
        f"- Consortium suppliers in the data: {n_cons:,} (the `consortium` entity kind also "
        "counts co-insurance groupings, whose members are not fetched)",
        f"- Fetched: page lists members {status['found']:,} (of which "
        f"{status['only_self']:,} list only the consortium's own RUC, a portal artefact "
        f"treated as unknown); page without members {status['no_members']:,}; not found in "
        f"search {status['not_found']:,}",
        "- Rows repeating the consortium's own RUC are dropped; only other RUCs count as members.",
        f"- Consortia with members loaded: {with_members:,}; member rows {member_rows:,}, "
        f"of which {linked:,} are themselves suppliers in the data",
        "",
        "## Hand-labelled pairs",
        "",
        f"`eval/entities/labelled_pairs.csv`: {len(pairs)} pairs ({unlabelled} unlabelled). "
        "A pair is *merged* when both keys resolve to one entity.",
        "",
        "| | Labelled same | Labelled different |",
        "|---|---:|---:|",
        f"| Merged | {tp} | {fp} |",
        f"| Not merged | {fn} | {tally['tn']} |",
        "",
        f"Precision {precision}, recall {recall}; "
        f"{len(pairs) - len(wrong) - unlabelled} of {len(pairs)} decided as labelled.",
        "",
    ]
    if tp + fn == 0:
        lines += [
            "No labelled pair is `same`: in this snapshot no two keys share both a name and "
            "independent identity evidence, so the set only tests against over-merging. The merge "
            "rule (R2) is exercised by unit tests in `tests/test_resolve.py`.",
            "",
        ]
    if wrong:
        lines += ["Disagreements:", "", *[f"- {w}" for w in wrong], ""]
    return "\n".join(lines), len(wrong) + unlabelled


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", action="store_true", help="redraw the candidate pairs")
    args = parser.parse_args()
    with get_engine().connect() as conn:
        if args.sample:
            rows = sample(conn)
            write_pairs(rows)
            print(f"wrote {len(rows)} pairs to {PAIRS.relative_to(ROOT).as_posix()}")
            print(Counter(r["candidate"] for r in rows))
            return 0
        pairs = read_pairs()
        body, problems = report(conn, pairs)
    REPORT.write_text(body, encoding="utf-8", newline="\n")
    print(body)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
