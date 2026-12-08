"""Compare live flag, graph and score fingerprints with the recorded values (make fingerprints).

Exits 1 on any mismatch. The explainer must leave every one of these unchanged (ADR 0010).
"""

from __future__ import annotations

import sys

from sqlalchemy import Engine

from tenderwatch.db import get_engine
from tenderwatch.flags.run import fingerprint as flags_fp
from tenderwatch.graph.run import fingerprint as graph_fp
from tenderwatch.score.run import _read_weights
from tenderwatch.score.run import fingerprint as score_fp
from tenderwatch.score.weights import weights_hash

EXPECTED = {
    "flags": "e2d7d8af649246d5",
    "graph_buyers": "5d666fdee4925f24",
    "graph_pairs": "6663ca3d27925b86",
    "graph_entities": "fb24b761d8a03be6",
    "graph_clusters": "1641bbef9d433e43",
    "graph_cluster_members": "6c62452543bdde11",
    "tender_graph_flags": "1313e7ef92d037b9",
    "score_weights": "8dc039a1f3aa7243",
    "tender_scores": "70eb9181c13793d2",
    "entity_scores": "696a512ada5c3ec6",
    "weights_hash": "28658b6f5bf02394",
}


def live(engine: Engine) -> dict[str, str]:
    out = {"flags": flags_fp(engine)}
    out |= graph_fp(engine)
    out |= score_fp(engine)
    with engine.connect() as conn:
        out["weights_hash"] = weights_hash(_read_weights(conn))
    return out


def main() -> int:
    got = live(get_engine())
    bad = 0
    for k, want in EXPECTED.items():
        ok = got.get(k) == want
        bad += not ok
        print(f"{'ok  ' if ok else 'DIFF'} {k:22} {got.get(k)}" + ("" if ok else f" (want {want})"))
    print("all match" if not bad else f"{bad} mismatch(es)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
