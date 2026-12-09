"""Write the README's numbers block from eval/reports/results.json (make readme-numbers).

Nothing in the block is typed by hand: it is rendered here, between the markers
`<!-- numbers:start -->` and `<!-- numbers:end -->`, and tests/test_readme_numbers.py fails if the
README differs from this output. Aggregate only; reading results.json is not a holdout read.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from eval.report import SCORE_LABELS, ci, headline

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
RESULTS = ROOT / "eval" / "reports" / "results.json"
START, END = "<!-- numbers:start -->", "<!-- numbers:end -->"
ROWS = ("rules", "anomaly", "exposure", "equal_weight", "single_bidder")


def render(r: dict[str, Any]) -> str:
    ent, ten = r["entity"], r["tender"]
    prov = r["provenance"]
    out = [
        START,
        f"**Headline.** {headline(ent)}",
        "",
        f"Suppliers with wins on the sealed holdout ({ent['n']:,} units, {ent['positives']} "
        f"later debarred, base rate {ent['base_rate']:.3f}); 95% cluster-bootstrap intervals:",
        "",
        "| Score | AUC | PR-AUC | Lift, top 10% | Recall, top 10% |",
        "|---|---|---|---|---|",
    ]
    for key in ROWS:
        m = ent["scores"].get(key)
        if m:
            out.append(
                f"| {SCORE_LABELS[key]} | {ci(m['auc'])} | {ci(m['pr_auc'], 3)} | "
                f"{ci(m['lift_at_10'])} | {ci(m['recall_at_10'])} |"
            )
    out.append(f"| Random | 0.50 | {ent['base_rate']:.3f} | 1.00 | 0.10 |")
    ax = ent["paired"]["anomaly - exposure"]["lift_at_10"]
    tr = ten["scores"]["rules"]["lift_at_10"]
    out += [
        "",
        "What this says:",
        "",
        "- The pre-registered weighted-rule score did **not** beat chance against later "
        "debarment, and neither did the single-bidder and equal-weight baselines.",
        "- The isolation-forest anomaly score did rank debarred suppliers higher, but so does "
        "simply counting how many tenders a supplier won; the paired difference between the two "
        f"is {ci(ax)} in top-10% lift, an interval that includes 0, so the anomaly score's lift "
        "cannot be told apart from exposure.",
        f"- On tenders ({ten['n']:,} on the holdout, {ten['positives']:,} positive), the rule "
        f"score's top-10% lift was {ci(tr)}.",
        "- Debarment is a lagging, incomplete label that mostly records non-performance or false "
        "documents, not collusion, so these numbers bound what the label can show; they do not "
        "measure whether flagged tenders deserved review.",
        "",
        f"Source: [eval/reports/report.md](eval/reports/report.md) (`make eval`, protocol "
        f"[ADR 0009](docs/adr/0009-evaluation-protocol.md)); weights `{prov['weights_hash']}`, "
        f"source tree `{prov['source_tree']}`, {prov['bootstrap']['draws']:,} bootstrap draws.",
        END,
    ]
    return "\n".join(out)


def current_block(readme: str) -> str:
    if START not in readme or END not in readme:
        raise SystemExit(f"README.md has no {START} ... {END} block")
    a = readme.index(START)
    b = readme.index(END) + len(END)
    return readme[a:b]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="exit 1 if the README block is stale")
    args = ap.parse_args()
    block = render(json.loads(RESULTS.read_text(encoding="utf-8")))
    readme = README.read_text(encoding="utf-8")
    old = current_block(readme)
    if args.check:
        ok = old == block
        print("README numbers match results.json" if ok else "README numbers are stale")
        return 0 if ok else 1
    README.write_text(readme.replace(old, block), encoding="utf-8", newline="\n")
    print("README numbers block written" if old != block else "README numbers unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
