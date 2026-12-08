"""Supplier-name normalisation for blocking and comparison (never for display).

Accents are stripped with the standard library (`unicodedata`, NFKD) rather than `unidecode`,
which is GPL-licensed. Dots are removed before tokenising, so "S.A." and "SA" agree, and runs of
single letters are joined ("S A E C A" → "SAECA"). Trailing legal forms are then stripped; the
word CONSORCIO is kept, because a consortium and a company with otherwise equal names are
different things.
"""

from __future__ import annotations

import re
import unicodedata

LEGAL_FORMS = frozenset(
    {
        "AG",
        "CIA",
        "CISA",
        "CO",
        "CORP",
        "CORPORATION",
        "EIRL",
        "GMBH",
        "INC",
        "LLC",
        "LTD",
        "LTDA",
        "LIMITED",
        "PTE",
        "SA",
        "SAC",
        "SACI",
        "SACIA",
        "SAE",
        "SAECA",
        "SAIC",
        "SAS",
        "SL",
        "SRL",
    }
)
_PHRASES = (
    ("SOCIEDAD ANONIMA EMISORA DE CAPITAL ABIERTO", "SAECA"),
    ("SOCIEDAD ANONIMA", "SA"),
    ("SOCIEDAD DE RESPONSABILIDAD LIMITADA", "SRL"),
)
STOPWORDS = frozenset({"DE", "DEL", "LA", "LAS", "EL", "LOS", "Y", "E", "THE", "AND", "OF"})
_NON_ALNUM = re.compile(r"[^A-Z0-9]+")


def _ascii_upper(name: str) -> str:
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.upper()


def _join_initials(tokens: list[str]) -> list[str]:
    out: list[str] = []
    run: list[str] = []
    for tok in tokens:
        if len(tok) == 1 and tok.isalpha():
            run.append(tok)
            continue
        if run:
            out.append("".join(run))
            run = []
        out.append(tok)
    if run:
        out.append("".join(run))
    return out


def tokens(name: str) -> list[str]:
    """Normalised tokens of `name`, with trailing legal forms removed."""
    text = _ascii_upper(name).replace(".", "").replace("&", " Y ")
    text = " ".join(_NON_ALNUM.sub(" ", text).split())
    for phrase, abbrev in _PHRASES:
        text = re.sub(rf"\b{phrase}\b", abbrev, text)
    toks = _join_initials(text.split())
    while len(toks) > 1 and toks[-1] in LEGAL_FORMS:
        toks.pop()
    return toks


def normalise_name(name: str) -> str:
    return " ".join(tokens(name))


def block_key(name: str) -> str:
    """First significant token (not a stopword, not CONSORCIO); "" if none."""
    for tok in tokens(name):
        if tok not in STOPWORDS and tok != "CONSORCIO":
            return tok
    return ""
