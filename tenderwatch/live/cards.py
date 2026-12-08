"""Review cards: tender-only text for Telegram, its validator, and signed review links (ADR 0012).

A card names the process (ocid), its redacted title, the buyer (a public body), the method, value,
rule score and tier, and the indicators that fired, by flag name. It carries **no supplier tax ID
and no supplier name**; supplier detail stays behind the console link on 127.0.0.1.

Every card is checked before it is handed to n8n. If the title (raw data) is what trips the check,
the card is rebuilt without it; if it still fails, a minimal card (ocid, score, tier, link) is
sent. The validator refuses: anything shaped like a RUC, DNCP code or person mask (outside the
ocid), any supplier name of at least `MIN_NAME` characters (other than the buyer's own name), and
any verdict word (`explain.validate.VERDICT`).

Links: `/review/<card id>.<expiry>.<signature>`, HMAC-SHA256 keyed by `REVIEW_SECRET`, valid for
`REVIEW_TOKEN_DAYS`. A tampered, expired or unknown token is a 404.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text

from tenderwatch.api.console import LABEL, _person_names
from tenderwatch.api.display import TitleRedactor, fold
from tenderwatch.explain.validate import VERDICT, normalise
from tenderwatch.privacy import IDENTIFIER_PATTERN

MIN_NAME = 10
NOTE = "Innocent explanations exist for each indicator; open the console to review."
TITLE_WITHHELD = "[title withheld from the card; see the console]"
MAX_TITLE = 160


@dataclass(frozen=True)
class CardData:
    id: int
    ocid: str
    title: str | None
    buyer: str | None
    method: str | None
    value: float | None
    currency: str | None
    rule_score: float | None
    tier: str | None
    indicators: tuple[str, ...]


# ---------------------------------------------------------------- tokens


def _secret(secret: str) -> bytes:
    if len(secret) < 16:
        raise RuntimeError("REVIEW_SECRET must be set (at least 16 characters; see .env.example)")
    return secret.encode()


def _sig(card_id: int, exp: int, secret: str) -> str:
    mac = hmac.new(_secret(secret), f"{card_id}.{exp}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")[:32]


def make_token(card_id: int, secret: str, days: int, now: float | None = None) -> str:
    exp = int((now if now is not None else time.time()) + days * 86400)
    return f"{card_id}.{exp}.{_sig(card_id, exp, secret)}"


def read_token(token: str, secret: str, now: float | None = None) -> int | None:
    """The card id, or None if the token is malformed, tampered with or expired."""
    m = re.fullmatch(r"(\d{1,18})\.(\d{1,12})\.([A-Za-z0-9_-]{32})", token)
    if not m:
        return None
    card_id, exp = int(m.group(1)), int(m.group(2))
    if not hmac.compare_digest(m.group(3), _sig(card_id, exp, secret)):
        return None
    if exp < (now if now is not None else time.time()):
        return None
    return card_id


# ---------------------------------------------------------------- data


CARD_SQL = (
    "select c.id, c.ocid, t.title, b.name buyer, t.method_details, t.procurement_method, "
    "t.value_amount, t.currency, s.rule_score, s.tier, s.reasons_rule "
    "from review_cards c join tenders t using (ocid) left join buyers b on b.id = t.buyer_id "
    "left join tender_scores s using (ocid) where c.id = any(:ids)"
)


def _num(x: Decimal | float | None) -> float | None:
    return None if x is None else float(x)


def load(conn: Connection, ids: list[int]) -> list[CardData]:
    """Cards in the order of `ids`; the title is redacted here, before anything else sees it."""
    if not ids:
        return []
    redact = TitleRedactor(_person_names(conn))
    out = {}
    for r in conn.execute(text(CARD_SQL), {"ids": ids}):
        reasons = json.loads(r.reasons_rule or "[]")
        out[int(r.id)] = CardData(
            id=int(r.id),
            ocid=str(r.ocid),
            title=redact(r.title),
            buyer=r.buyer,
            method=r.method_details or r.procurement_method,
            value=_num(r.value_amount),
            currency=r.currency,
            rule_score=_num(r.rule_score),
            tier=r.tier,
            indicators=tuple(str(x["name"]) for x in reasons),
        )
    return [out[i] for i in ids if i in out]


def supplier_names(conn: Connection) -> list[str]:
    """Folded supplier names of at least MIN_NAME characters, read only to check card text."""
    rows = conn.execute(
        text(
            "select name from supplier_names union "
            "select latest_name from suppliers where latest_name is not null"
        )
    )
    return sorted({fold(str(n)).strip() for (n,) in rows if n and len(str(n).strip()) >= MIN_NAME})


# ---------------------------------------------------------------- text


def _money(value: float | None, currency: str | None) -> str:
    if value is None:
        return "not stated"
    return f"{value:,.0f} {currency or ''}".strip()


def render(d: CardData, link: str, *, with_title: bool = True, minimal: bool = False) -> str:
    """Telegram HTML (parse_mode=HTML). Every value from the data is escaped."""
    e = html.escape
    score = "n/a" if d.rule_score is None else f"{d.rule_score:.2f}"
    head = [f"<b>{e(LABEL)}</b>", f"Process <code>{e(d.ocid)}</code>"]
    tail = [f"Rule score {score}, tier {e(d.tier or 'n/a')}", f'<a href="{e(link)}">Review</a>']
    if minimal:
        return "\n".join([*head, *tail])
    title = d.title if with_title and d.title else TITLE_WITHHELD
    if len(title) > MAX_TITLE:
        title = title[: MAX_TITLE - 1].rstrip() + "…"
    body = [
        f"Title: {e(title)}",
        f"Buyer: {e(d.buyer or 'not stated')}",
        f"Method: {e(d.method or 'not stated')}; value {e(_money(d.value, d.currency))}",
        "Indicators: " + (e("; ".join(d.indicators)) if d.indicators else "none listed"),
        e(NOTE),
    ]
    return "\n".join([*head, *body, *tail])


def problems(card_text: str, d: CardData, names: Iterable[str]) -> list[str]:
    """Why this text must not be sent (empty if it may)."""
    out = []
    plain = card_text.replace(d.ocid, " ")
    if IDENTIFIER_PATTERN.search(plain):
        out.append("identifier")
    if VERDICT.search(normalise(plain)):
        out.append("verdict_word")
    folded = fold(html.unescape(plain))
    buyer = fold(d.buyer or "").strip()
    for n in names:
        if n != buyer and re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", folded):
            out.append("supplier_name")
            break
    return out


def build(d: CardData, link: str, names: Iterable[str]) -> tuple[str, str]:
    """(text, variant): full, without the title, or minimal; the first that passes."""
    names = list(names)
    for variant, kw in (
        ("full", {}),
        ("no_title", {"with_title": False}),
        ("minimal", {"minimal": True}),
    ):
        t = render(d, link, **kw)
        if not problems(t, d, names):
            return t, variant
    raise RuntimeError(f"card {d.id} fails validation even in its minimal form")


def pending_ids(conn: Connection, limit: int) -> list[int]:
    return [
        int(i)
        for (i,) in conn.execute(
            text(
                "select id from review_cards where status = 'pending' "
                "order by rule_score desc nulls last, ocid limit :n"
            ),
            {"n": limit},
        )
    ]


def counts(conn: Connection) -> dict[str, Any]:
    return {
        str(s): int(n)
        for s, n in conn.execute(text("select status, count(*) from review_cards group by status"))
    }
