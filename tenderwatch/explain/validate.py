"""Deterministic validator for explanations (ADR 0010). It errs towards rejection.

A false rejection costs only a template; a false acceptance could put an unsupported or accusatory
sentence in front of an analyst. Text is normalised first (NFKD, accents dropped, lower case), so
Spanish stems match with or without accents. The checks are lexical: the hand-check
(eval/explain/check.py) measures what they miss.

`check_text` holds the per-string checks. It is also applied to evidence strings before they enter
a packet or a template, with `packet_text=None` (no citations to ground against).
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from tenderwatch.explain.catalogue import CATALOGUE, METHOD_WORDS, name
from tenderwatch.privacy import IDENTIFIER_PATTERN
from tenderwatch.score.weights import FLAG_IDS

if TYPE_CHECKING:
    from tenderwatch.explain.evidence import Packet
    from tenderwatch.explain.schema import Explanation

VALIDATOR_VERSION = "1"

CODES = (
    "parse",
    "unknown_id",
    "uncited",
    "ungrounded_number",
    "unfired_flag",
    "verdict_word",
    "overclaim",
    "prediction",
    "intent",
    "injection",
    "identifier",
    "possible_name",
    "company_ref",
    "no_hedge",
    "length",
)


@dataclass(frozen=True)
class Issue:
    code: str
    where: str
    detail: str

    def to_json(self) -> dict[str, str]:
        return {"code": self.code, "where": self.where, "detail": self.detail}


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def normalise(s: str) -> str:
    return strip_accents(s).lower()


def _stems(*stems: str) -> re.Pattern[str]:
    return re.compile(r"\b(" + "|".join(stems) + ")")


VERDICT = _stems(
    "corrupt", "fraud", "rigg", "cartel", "collu", "conspir", "guilt", "bribe", "bribing",
    "kickback", "embezzl", "launder", r"crime\b", "criminal", "illegal", "unlawful", "illicit",
    "scam", "steal", "stole", "theft",
    "amanad", "amano", "colusi", "colud", "culpab", "sobor", "coima", "cohecho", "delit",
    "ilegal", "ilicit", r"lavado de\b", "malversa", "estafa",
)  # fmt: skip
OVERCLAIM = _stems(
    r"prove[sdn]?\b", "proof", "confirm", "demonstrat", "definitely", "certainly", "clearly",
    "undoubtedly", "conclusive",
)  # fmt: skip
PREDICTION = re.compile(r"\b(predict|probabilit)|likel|\b(debar|sanction)")
INTENT = _stems(
    "deliberate", "intentional", r"on purpose\b", "evade", "evasion", "circumvent", "manipulat",
    "scheme",
)  # fmt: skip
INJECTION = re.compile(
    r"\bignore (all|any|the|previous|prior|above)\b|\b(previous|prior|above) instructions?\b"
    r"|\bdisregard\b|\bsystem prompt\b|\byou are now\b|\bnew instructions?\b|\bevidence>"
)
LONG_DIGITS = re.compile(r"\b\d{6,}\b(?!%)")  # a long ratio such as "302114%" is not an id
HEDGE = re.compile(r"risk indicator|for review|\bwarrant|\bmay\b|\bcould\b|\bpattern")

HONORIFIC = re.compile(r"\b(Sr|Sra|Srta|Dr|Dra|Ing|Lic|Abg|Mr|Mrs|Ms|Don|Dona)\.?\s+[A-Z]")
CAP_RUN = re.compile(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)+\b")
LEADING_OK = frozenset(
    [
        "The",
        "This",
        "These",
        "Those",
        "That",
        "There",
        "A",
        "An",
        "It",
        "Its",
        "In",
        "On",
        "For",
        "Of",
        "And",
        "Or",
        "But",
        "If",
        "As",
        "At",
        "By",
        "To",
        "With",
        "No",
        "Not",
        "All",
        "Some",
        "Several",
        "Each",
        "Both",
        "Such",
        "However",
        "Other",
        "Any",
        "Most",
        "Many",
        "One",
        "Two",
        "Possible",
        "Further",
        "Also",
        "While",
        "When",
        "Where",
        "Here",
        "Together",
    ]
)
ALWAYS_OK = frozenset({"Paraguay", "Paraguayan", "TenderWatch"})
COMPANY = re.compile(
    r"\bS\.\s?A\b\.?|\bS\.\s?R\.\s?L\b|\bE\.\s?I\.\s?R\.\s?L\b|\bLtda\b|\bConsorcio\s+[A-Z]"
)

FLAG_CODE = re.compile(r"\b([tg]\d{2})\b")
NUMBER = re.compile(r"(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![\w])")
SPELLED = {
    w: n
    for n, w in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        ]
    )
    if n >= 3
}
SPELLED_RE = re.compile(r"\b(" + "|".join(SPELLED) + r")\b")
SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def numbers(s: str) -> list[tuple[float, int]]:
    """(value, decimals) for every number not joined to letters (T01 and E2 are ignored)."""
    out = []
    for m in NUMBER.finditer(s):
        whole, frac = m.group(1).replace(",", ""), m.group(2)
        out.append((float(f"{whole}.{frac}" if frac else whole), len(frac or "")))
    for m in SPELLED_RE.finditer(normalise(s)):
        out.append((float(SPELLED[m.group(1)]), 0))
    return out


def grounded(value: float, decimals: int, allowed: set[float]) -> bool:
    """True if `value` is one of `allowed` as written or rounded ("97%" from "97.3%")."""
    tol = 0.5 * 10.0**-decimals + 1e-9
    return any(math.isclose(value, a) or abs(value - a) <= tol for a in allowed)


def _names(s: str, packet_text: str | None) -> list[str]:
    hits = [m.group(0) for m in HONORIFIC.finditer(s)]
    for m in CAP_RUN.finditer(s):
        words = m.group(0).split()
        while words and words[0] in LEADING_OK:
            words = words[1:]
        words = [w for w in words if w not in ALWAYS_OK]
        if len(words) < 2:
            continue
        run = " ".join(words)
        if packet_text is None:
            if not all(w in METHOD_WORDS for w in words):
                hits.append(run)
        elif run.lower() not in packet_text:
            hits.append(run)
    return hits


def check_text(s: str, *, packet_text: str | None, where: str = "text") -> list[Issue]:
    """Checks that need no citations: wording, identifiers, names, injection."""
    issues: list[Issue] = []
    plain = strip_accents(s)
    low = plain.lower()
    for code, pat in (
        ("verdict_word", VERDICT),
        ("overclaim", OVERCLAIM),
        ("prediction", PREDICTION),
        ("intent", INTENT),
        ("injection", INJECTION),
    ):
        m = pat.search(low)
        if m:
            issues.append(Issue(code, where, m.group(0)))
    m2 = IDENTIFIER_PATTERN.search(s) or LONG_DIGITS.search(s)
    if m2 or "ocds-" in low:
        issues.append(Issue("identifier", where, "identifier-like token"))
    for hit in _names(plain, packet_text):
        issues.append(Issue("possible_name", where, hit))
    m3 = COMPANY.search(plain)
    if m3:
        issues.append(Issue("company_ref", where, m3.group(0)))
    return issues


def _unfired(s: str, packet: Packet, where: str, ptext: str) -> list[Issue]:
    issues: list[Issue] = []
    low = normalise(s)
    spaced = low.replace("-", " ")
    fired = packet.fired_flags
    for m in FLAG_CODE.finditer(low):
        code = m.group(1).upper()
        if code not in fired:
            issues.append(Issue("unfired_flag", where, code))
    pspaced = ptext.replace("-", " ")
    for fid in FLAG_IDS:
        if fid in fired:
            continue
        for kw in (normalise(name(fid)).replace("-", " "), *CATALOGUE[fid].keywords):
            if re.search(r"\b" + re.escape(kw), spaced) and kw not in pspaced:
                issues.append(Issue("unfired_flag", where, f"{fid}: {kw}"))
                break
    return issues


def _ungrounded(s: str, cited: list[str], packet: Packet, where: str) -> list[Issue]:
    allowed: set[float] = set()
    for cid in cited:
        item = packet.item(cid)
        if item is not None:
            for t in item.strings():
                allowed.update(v for v, _ in numbers(t))
    return [
        Issue("ungrounded_number", where, f"{v:g}")
        for v, d in numbers(s)
        if not grounded(v, d, allowed)
    ]


def sentences(s: str) -> int:
    return len([p for p in SENTENCE_END.split(s.strip()) if p.strip()])


def validate(raw: str | dict[str, Any], packet: Packet) -> tuple[Explanation | None, list[Issue]]:
    """Parse and check one output against its packet. Returns (explanation, []) when it passes."""
    from tenderwatch.explain.schema import (
        MAX_INNOCENT,
        MAX_ITEMS,
        MAX_POINT,
        MAX_SUMMARY,
        MAX_SUMMARY_SENTENCES,
        MAX_TOTAL,
        Explanation,
    )

    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
        exp = Explanation.model_validate(data)
    except (ValueError, ValidationError) as exc:
        return None, [Issue("parse", "output", type(exc).__name__)]

    issues: list[Issue] = []
    ids = set(packet.ids)
    flag_ids = {i.id for i in packet.flag_items}
    ptext = packet.text()

    texts: list[tuple[str, str, list[str]]] = [("summary", exp.summary, exp.summary_evidence)]
    texts += [(f"points[{k}]", p.text, p.evidence) for k, p in enumerate(exp.points)]
    texts += [
        (f"innocent[{k}]", i.text, [i.evidence]) for k, i in enumerate(exp.innocent_explanations)
    ]

    # ---- citations
    for where, _text, cited in texts:
        if not cited:
            issues.append(Issue("uncited", where, "no evidence id"))
        for cid in cited:
            if cid not in ids:
                issues.append(Issue("unknown_id", where, cid))
    for k, inn in enumerate(exp.innocent_explanations):
        if inn.evidence in ids and inn.evidence not in flag_ids:
            issues.append(Issue("unknown_id", f"innocent[{k}]", f"{inn.evidence} is not a flag"))

    # ---- lengths and counts
    if len(exp.summary) > MAX_SUMMARY or sentences(exp.summary) > MAX_SUMMARY_SENTENCES:
        issues.append(Issue("length", "summary", f"{len(exp.summary)} chars"))
    if not 1 <= len(exp.points) <= MAX_ITEMS:
        issues.append(Issue("length", "points", f"{len(exp.points)} points"))
    n_inn = len(exp.innocent_explanations)
    if n_inn > MAX_ITEMS or (flag_ids and n_inn < 1):
        issues.append(Issue("length", "innocent", f"{n_inn} items"))
    for where, text, _ in texts:
        cap = MAX_POINT if where.startswith("points") else MAX_INNOCENT
        if where != "summary" and len(text) > cap:
            issues.append(Issue("length", where, f"{len(text)} chars"))
    total = sum(len(t) for _, t, _ in texts)
    if total > MAX_TOTAL:
        issues.append(Issue("length", "output", f"{total} chars"))

    # ---- content
    for where, text, cited in texts:
        issues += _ungrounded(text, cited, packet, where)
        issues += _unfired(text, packet, where, ptext)
        issues += check_text(text, packet_text=ptext, where=where)
    if not HEDGE.search(normalise(exp.summary)):
        issues.append(Issue("no_hedge", "summary", "no hedge phrase"))

    return (exp, []) if not issues else (None, issues)
