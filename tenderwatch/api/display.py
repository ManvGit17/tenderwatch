"""How a supplier or a title may appear in the console API (ADR 0011, docs/ethics.md §8).

Every supplier label the API returns is built here and nowhere else:

- companies and consortia: `kind:` plus the tax ID, never the name;
- natural persons: `person:PF-…`, the keyed mask from `tenderwatch.privacy`;
- foreign suppliers: `foreign:FX-…`, the same keyed mask with another prefix, because DNCP's
  `party-id` for some foreign suppliers is a slug of the firm's or person's name.

Titles are free text that can contain a person's name. `TitleRedactor` replaces each known
natural-person supplier name (whole words, accents and case ignored) and any honorific followed by
capitalised words with `[name withheld]`. It is a heuristic: it cannot catch a name the database
does not know as a natural-person supplier and that carries no honorific.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from tenderwatch.privacy import PREFIX as PERSON_PREFIX
from tenderwatch.privacy import mask_identifier

WITHHELD = "[name withheld]"
FOREIGN_PREFIX = "FX-"
MIN_NAME_CHARS = 6  # a natural-person name shorter than this is too ambiguous to match on


def entity_label(kind: str, identifier: str, *, is_natural_person: bool) -> str:
    """`kind:` plus what may be shown of the identifier (ADR 0011)."""
    if is_natural_person or kind == "person":
        return f"person:{mask_identifier(identifier)}"
    if kind == "foreign" or not re.fullmatch(r"\d{3,9}-\d", identifier):
        return f"{kind}:{FOREIGN_PREFIX}{mask_identifier(identifier)[len(PERSON_PREFIX) :]}"
    return f"{kind}:{identifier}"


def fold(s: str) -> str:
    """Lower case without accents, one output character per input character (positions kept)."""
    return "".join((unicodedata.normalize("NFD", c)[:1] or c).lower() for c in s)


_WORD = r"[A-ZÀ-ÖØ-Þ][\wÀ-ÿ'-]*"
# Mirrors explain.validate.HONORIFIC, but also matches upper-case titles ("SR. JUAN ...") when the
# abbreviation ends in a dot, and takes the capitalised words that follow as the name.
_TITLES = r"Sr|Sra|Srta|Dr|Dra|Ing|Lic|Abg|Mr|Mrs|Ms"
HONORIFIC_NAME = re.compile(
    rf"\b(?:(?i:{_TITLES})\.|(?:{_TITLES}|Don|Doña|Dona)\b)\s*({_WORD}(?:\s+{_WORD}){{0,3}})"
)


class TitleRedactor:
    def __init__(self, person_names: Iterable[str]) -> None:
        names = set()
        for n in person_names:
            words = fold(n).split()
            if len(words) >= 2 and len(" ".join(words)) >= MIN_NAME_CHARS:
                names.add(tuple(words))
        self.n_names = len(names)
        # longest first, so a full name wins over a shorter one it contains
        alts = sorted((r"\s+".join(map(re.escape, w)) for w in names), key=len, reverse=True)
        self._names = re.compile(r"(?<!\w)(?:" + "|".join(alts) + r")(?!\w)") if alts else None

    def __call__(self, title: str | None) -> str | None:
        if not title:
            return title
        out = title
        if self._names is not None:
            spans = [m.span() for m in self._names.finditer(fold(out))]
            for a, b in reversed(spans):
                out = out[:a] + WITHHELD + out[b:]
        return HONORIFIC_NAME.sub(lambda m: m.group(0)[: m.start(1) - m.start(0)] + WITHHELD, out)
