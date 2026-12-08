"""What each flag means, its innocent explanations, and the words that name it (ADR 0010).

Innocent explanations are quoted from docs/redflags.md (a test checks every one appears there).
Keywords are used by the validator: text that names a flag which did not fire is rejected, unless
the same words appear in the evidence packet. All strings are written in code, never from data.
"""

from __future__ import annotations

from dataclasses import dataclass

from tenderwatch.score.weights import FLAG_IDS, FLAGS


@dataclass(frozen=True)
class FlagInfo:
    meaning: str
    innocent: tuple[str, ...]
    keywords: tuple[str, ...]  # lower case, accents dropped, hyphens as spaces


CATALOGUE: dict[str, FlagInfo] = {
    "T01": FlagInfo(
        "a competitive procedure that ended with one tenderer",
        ("Niche market", "small contract nobody else wanted", "remote location"),
        (
            "single bidder",
            "single tenderer",
            "one bidder",
            "only bidder",
            "sole bidder",
            "lone bidder",
            "single bid",
            "single offer",
        ),
    ),
    "T02": FlagInfo(
        "the time from publication to the offer deadline was short for this procedure type",
        ("Legal urgency procedures", "repeat purchase with known suppliers"),
        (
            "short submission",
            "submission window",
            "submission period",
            "short window",
            "short deadline",
            "tender period",
        ),
    ),
    "T03": FlagInfo(
        "an exception or other non-open procedure was used",
        ("Legitimate emergencies", "sole-source goods", "legally exempt categories"),
        ("non open", "direct contracting", "direct award", "exception procedure", "excepcion"),
    ),
    "T04": FlagInfo(
        "the estimated value sits just below the legal ceiling for its procedure",
        ("Budgets set in round amounts that happen to sit near thresholds",),
        ("ceiling", "threshold hugging", "just below", "legal threshold", "below the threshold"),
    ),
    "T05": FlagInfo(
        "similar purchases by the same buyer within 30 days together exceed the ceiling",
        ("Genuinely separate needs", "budget released in tranches"),
        ("split", "splitting"),
    ),
    "T06": FlagInfo(
        "an active award is a multiple of 10,000,000 PYG",
        ("Lump-sum services", "rental contracts"),
        ("round number", "round amount", "round award", "round figure"),
    ),
    "T07": FlagInfo(
        "active awards total more than 110% of the estimate",
        ("Poor estimates", "market price changes", "lot restructuring"),
        (
            "above estimate",
            "above the estimate",
            "exceed the estimate",
            "exceeds the estimate",
            "over the estimate",
            "overrun",
        ),
    ),
    "T08": FlagInfo(
        "contract amendments added more than 20% to the contract value",
        ("Legitimate scope change", "inflation adjustment clauses"),
        ("amendment", "amended"),
    ),
    "T09": FlagInfo(
        "a winner holds at least half of this buyer's awarded tenders",
        ("Incumbent with the only qualifying product", "framework continuity"),
        ("repeat winner", "repeat supplier", "dominant supplier", "share of the buyer"),
    ),
    "G02": FlagInfo(
        "bidders belong to a group whose winners alternate more regularly than chance",
        ("Small regional markets with few qualified firms",),
        ("rotation", "rotate", "rotating"),
    ),
    "G03": FlagInfo(
        "a pair of bidders where one side keeps losing to the other more often than chance",
        ("A weaker firm that keeps trying", "related firms bidding openly"),
        (
            "consistent loser",
            "cover bid",
            "losing bidder",
            "always loses",
            "never wins",
            "never won",
        ),
    ),
    "G04": FlagInfo(
        "a winner has only ever won from this buyer",
        ("Local supplier for a local authority",),
        ("exclusive", "exclusivity", "only one buyer", "single buyer"),
    ),
    "G05": FlagInfo(
        "a consortium and one of its own member firms both bid",
        ("Consortium formed for one lot, member bidding alone on another lot",),
        ("consortium", "consortia", "own member"),
    ),
}

assert tuple(CATALOGUE) == FLAG_IDS, "catalogue must cover weights.FLAGS in order"


def name(flag_id: str) -> str:
    return FLAGS[flag_id][1]


# Capitalised words of procurement-method labels and legal references, the only raw text an
# evidence string can carry (tenderwatch/flags/rules.py). Accents dropped.
METHOD_WORDS = frozenset(
    [
        "Contratacion",
        "Contrataciones",
        "Directa",
        "Excepcion",
        "Licitacion",
        "Publica",
        "Nacional",
        "Internacional",
        "Concurso",
        "Ofertas",
        "Menor",
        "Locacion",
        "Inmuebles",
        "Subasta",
        "Seleccion",
        "Acuerdo",
        "Comparacion",
        "Precios",
        "Especiales",
        "Excluidas",
        "Ley",
        "Art",
        "Decreto",
        "Oferta",
    ]
)
