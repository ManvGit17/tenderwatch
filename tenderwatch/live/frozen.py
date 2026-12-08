"""The frozen scoring model for the live database (make live-freeze; ADR 0012).

`make live-freeze` reads the evaluated database (read-only) and writes `frozen_model.json` next to
this file: the 13 weights (hash 28658b6f5bf02394), the tender and supplier tier cut-offs, and the
supplier shrinkage means, plus the source fingerprints. The live database is scored with exactly
this model, so a "high" tier in 2025 means the same score as in the evaluated 2024 snapshot. The
file has no identifiers.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from tenderwatch.db import get_engine
from tenderwatch.score.run import Frozen, fingerprint, freeze
from tenderwatch.score.weights import Weight, weights_hash

PATH = Path(__file__).resolve().parent / "frozen_model.json"
EXPECTED_WEIGHTS_HASH = "28658b6f5bf02394"


def to_json(f: Frozen, fingerprints: dict[str, str]) -> dict[str, Any]:
    return {
        "weights_hash": weights_hash(f.weights),
        "weights": {
            k: {"tier": w.tier, "rate": w.rate, "surprisal": w.surprisal, "weight": w.weight}
            for k, w in sorted(f.weights.items())
        },
        "tender_cuts": {"high": f.tender_cuts[0], "elevated": f.tender_cuts[1]},
        "entity_cuts": {"high": f.entity_cuts[0], "elevated": f.entity_cuts[1]},
        "mu_won": f.mu_won,
        "mu_bid": f.mu_bid,
        "source_fingerprints": fingerprints,
    }


def from_json(d: dict[str, Any]) -> Frozen:
    weights = {
        k: Weight(k, int(v["tier"]), v["rate"], float(v["surprisal"]), float(v["weight"]))
        for k, v in d["weights"].items()
    }
    if weights_hash(weights) != d["weights_hash"]:
        raise ValueError("frozen model: the weights do not match their recorded hash")
    return Frozen(
        weights=weights,
        tender_cuts=(float(d["tender_cuts"]["high"]), float(d["tender_cuts"]["elevated"])),
        entity_cuts=(float(d["entity_cuts"]["high"]), float(d["entity_cuts"]["elevated"])),
        mu_won=float(d["mu_won"]),
        mu_bid=float(d["mu_bid"]),
    )


def load(path: Path = PATH) -> Frozen:
    return from_json(json.loads(path.read_text(encoding="utf-8")))


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    engine = get_engine()
    with engine.connect() as conn:
        f = freeze(conn)
    h = weights_hash(f.weights)
    if h != EXPECTED_WEIGHTS_HASH:
        raise SystemExit(f"weights hash {h} is not the pre-registered {EXPECTED_WEIGHTS_HASH}")
    out = to_json(f, fingerprint(engine))
    PATH.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"wrote {PATH.name}: weights {h}; tender cuts {f.tender_cuts}; entity cuts {f.entity_cuts}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
