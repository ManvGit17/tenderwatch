"""Flag weights for the rule score: documented tier x capped surprisal (ADR 0008).

I found no published source that gives per-flag weights. The Composite Corruption Risk Index is,
in its
published IMF form, a simple average of normalised flags; its earliest version weighted by
predictive strength, which needs labels and is therefore not used here (ADR 0003). The tiers below
are TenderWatch's documented prior judgement, fixed before any label was looked at. The equal-weight
average is computed alongside as the literature-anchored baseline.

Weight = tier x surprisal, surprisal = -log2(fired rate among evaluable tenders), capped at
SURPRISAL_CAP bits. The rate comes from the flag tables only, never from labels.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass

SURPRISAL_CAP = 6.0

# Flag id -> (tier 1-3, name, why that tier). Tier 3 = a core outcome indicator in the literature
# (CRI single bidding) or a pattern the OECD guidelines name for bid rigging; 1 = weak heuristic
# that innocent practice produces often; 2 = no published weight, so the middle tier.
FLAGS: dict[str, tuple[int, str, str]] = {
    "T01": (3, "Single bidder", "core outcome indicator of the CRI; OCP R018"),
    "T02": (2, "Short submission window", "no published weight"),
    "T03": (2, "Non-open procedure", "no published weight"),
    "T04": (2, "Estimate just below a legal ceiling", "no published weight"),
    "T05": (2, "Possible split purchase", "no published weight"),
    "T06": (1, "Round-number award", "forensic heuristic; common in lump-sum contracts"),
    "T07": (2, "Awards above estimate", "no published weight"),
    "T08": (2, "Large contract amendment", "no published weight"),
    "T09": (2, "Repeat winner for a buyer", "no published weight"),
    "G02": (3, "Bid-rotation group", "OECD bid-rigging guidelines; tested against a null model"),
    "G03": (2, "Consistent-loser pair", "OECD cover bidding; chance-corrected, false positives"),
    "G04": (1, "Exclusive to one buyer", "weak: a local supplier of a local buyer"),
    "G05": (2, "Consortium bids against own member", "OECD related bidders"),
}
FLAG_IDS = tuple(FLAGS)


@dataclass(frozen=True)
class Weight:
    flag_id: str
    tier: int
    rate: float | None  # fired / evaluable
    surprisal: float
    weight: float  # scaled so that every flag firing would sum to 100


def surprisal(rate: float | None) -> float:
    if rate is None:
        return 0.0
    floor = 2.0**-SURPRISAL_CAP
    return min(SURPRISAL_CAP, -math.log2(max(rate, floor)))


def compute_weights(counts: dict[str, tuple[int, int]]) -> dict[str, Weight]:
    """`counts[flag] = (fired, evaluable)` -> weights summing to 100."""
    raw: dict[str, tuple[float | None, float]] = {}
    for fid, (tier, _name, _why) in FLAGS.items():
        fired, evaluable = counts.get(fid, (0, 0))
        rate = fired / evaluable if evaluable else None
        raw[fid] = (rate, tier * surprisal(rate))
    total = sum(w for _, w in raw.values())
    return {
        fid: Weight(fid, FLAGS[fid][0], rate, surprisal(rate), round(100.0 * w / total, 6))
        for fid, (rate, w) in raw.items()
    }


def weights_hash(weights: dict[str, Weight]) -> str:
    """Pre-registration hash: printed before calibration is ever run."""
    payload = json.dumps(
        {f: [w.tier, w.weight] for f, w in sorted(weights.items())}, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]
