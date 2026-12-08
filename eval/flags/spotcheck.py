"""Spot-check the flag engine against the raw JSON, independently of tenderwatch.flags.facts.

For T01, T02, T04, T07 and T08, sample up to 10 fired and 10 clear tenders per flag (fixed seed),
recompute the per-tender quantity directly from the raw compiled release, apply the stored
threshold, and compare with the stored status. Writes docs/flags-spotcheck.md; exits non-zero on
any disagreement. (Thresholds that come from the whole dataset, like T02's percentile, are taken
from the stored row: the check is about the per-tender measurement.)
"""

from __future__ import annotations

import argparse
import random
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text

from tenderwatch.adapters.ocds_file import adapter_for
from tenderwatch.db import get_engine
from tenderwatch.flags.legal import ceiling_pyg
from tenderwatch.settings import get_settings

OUT = Path("docs") / "flags-spotcheck.md"
SEED = 20261206
PER_STATUS = 10
NON_OPEN = {"Contratación por Excepción", "CVE con difusión previa"}


def _dt(value: Any) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value else None


def _num(value: Any) -> Decimal | None:
    return None if value in (None, "") else Decimal(str(value))


def raw_t01(r: dict[str, Any], threshold: float | None) -> bool | None:
    t = r.get("tender") or {}
    if t.get("status") != "complete":
        return None
    if t.get("procurementMethodDetails") in NON_OPEN or t.get("procurementMethod") == "direct":
        return None
    ids = {str(x.get("id")) for x in t.get("tenderers") or []}
    n = len(ids) or t.get("numberOfTenderers")
    return None if not n else n == 1


def raw_t02(r: dict[str, Any], threshold: float | None) -> bool | None:
    t = r.get("tender") or {}
    pub, end = _dt(t.get("datePublished")), _dt((t.get("tenderPeriod") or {}).get("endDate"))
    if pub is None or end is None or threshold is None:
        return None
    return (end - pub).total_seconds() / 86400 < threshold


def raw_t04(r: dict[str, Any], threshold: float | None) -> bool | None:
    t = r.get("tender") or {}
    value, pub = t.get("value") or {}, _dt(t.get("datePublished"))
    amount = _num(value.get("amount"))
    if value.get("currency") != "PYG" or pub is None or not amount:
        return None
    ceiling = ceiling_pyg(t.get("procurementMethodDetails"), pub.date())
    if ceiling is None:
        return None
    return 0.95 <= float(amount) / ceiling < 1.0


def raw_t07(r: dict[str, Any], threshold: float | None) -> bool | None:
    t = r.get("tender") or {}
    est, ccy = _num((t.get("value") or {}).get("amount")), (t.get("value") or {}).get("currency")
    awarded = [
        _num((a.get("value") or {}).get("amount"))
        for a in r.get("awards") or []
        if a.get("status") == "active" and (a.get("value") or {}).get("currency") == ccy
    ]
    total = sum((x for x in awarded if x is not None), Decimal(0))
    if not est or est <= 0 or total <= 0 or threshold is None:
        return None
    return float(total) / float(est) > threshold


def raw_t08(r: dict[str, Any], threshold: float | None) -> bool | None:
    ratios = []
    for c in r.get("contracts") or []:
        value = _num((c.get("value") or {}).get("amount"))
        if not value or value <= 0:
            continue
        amends = [
            _num((a.get("amendsAmount") or {}).get("amount")) for a in c.get("amendments") or []
        ]
        ratios.append(float(sum((x for x in amends if x), Decimal(0))) / float(value))
    if not ratios or threshold is None:
        return None
    return max(ratios) > threshold


CHECKS: dict[str, Callable[[dict[str, Any], float | None], bool | None]] = {
    "T01": raw_t01,
    "T02": raw_t02,
    "T04": raw_t04,
    "T07": raw_t07,
    "T08": raw_t08,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="dncp-ocds-2024")
    args = parser.parse_args()
    rng = random.Random(SEED)  # noqa: S311 - reproducible sampling, not security
    sample: dict[str, list[tuple[str, str, float | None]]] = {}
    with get_engine().connect() as conn:
        for fid in CHECKS:
            picked = []
            for status in ("fired", "clear"):
                rows = conn.execute(
                    text(
                        "select ocid, status, threshold from tender_flags "
                        "where flag_id = :f and status = :s order by ocid"
                    ),
                    {"f": fid, "s": status},
                ).all()
                picked += rng.sample([tuple(r) for r in rows], min(PER_STATUS, len(rows)))
            sample[fid] = [(str(o), str(s), t) for o, s, t in picked]
    wanted = {ocid for rows in sample.values() for ocid, _, _ in rows}

    settings = get_settings()
    adapter = adapter_for(args.source, settings.data_root)
    adapter.verify()
    raw: dict[str, dict[str, Any]] = {}
    for release in adapter.iter_releases():
        r = release.get("compiledRelease", release)
        if r.get("ocid") in wanted:
            raw[str(r["ocid"])] = r

    lines = [
        "# Flag spot-check against raw JSON",
        "",
        "Generated by `make flags-spotcheck` (`eval/flags/spotcheck.py`). Do not edit by hand.",
        f"Up to {PER_STATUS} fired and {PER_STATUS} clear tenders per flag (seed {SEED}), "
        "recomputed from the raw compiled release without the engine's fact loader.",
        "",
        "| Flag | Checked | Agree | Disagree |",
        "|---|---:|---:|---:|",
    ]
    problems: list[str] = []
    for fid, checked in sample.items():
        agree = 0
        for ocid, status, threshold in checked:
            got = CHECKS[fid](raw[ocid], threshold)
            expected = status == "fired"
            if got is expected:
                agree += 1
            else:
                problems.append(f"{fid} {ocid}: stored {status}, raw gives {got}")
        lines.append(f"| {fid} | {len(checked)} | {agree} | {len(checked) - agree} |")
    lines += ["", *(["Disagreements:", "", *[f"- {p}" for p in problems], ""] if problems else [])]
    out = settings.data_root / OUT
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
