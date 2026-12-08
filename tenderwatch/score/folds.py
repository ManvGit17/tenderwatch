"""Development / holdout split of entities, fixed before any label is read (ADR 0008).

The unit is the resolved entity: a supplier's label is shared by all of its tenders, so splitting
by tender would leak. Calibration may use `dev` only; `holdout` is for the evaluation.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable

SPLIT_SEED = "TW-P5-SPLIT"
N_FOLDS = 10
DEV_FOLDS = frozenset({0, 1, 2, 3})  # 40% of entities

DEV, HOLDOUT, PURGED, UNLABELLED = "dev", "holdout", "purged", "unlabelled"


def entity_fold(entity_id: int) -> int:
    digest = hashlib.sha256(f"{SPLIT_SEED}:{entity_id}".encode()).hexdigest()
    return int(digest[:8], 16) % N_FOLDS


def entity_split(entity_id: int) -> str:
    return DEV if entity_fold(entity_id) in DEV_FOLDS else HOLDOUT


def tender_split(winner_entities: Iterable[int]) -> str:
    """A tender takes its winners' split; winners in both splits purge it from both."""
    splits = {entity_split(e) for e in winner_entities}
    if not splits:
        return UNLABELLED
    return splits.pop() if len(splits) == 1 else PURGED
