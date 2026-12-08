"""Live-only routes (ADR 0012), mounted only when TW_ENV=live on the live database.

- `/live/*` is for n8n on the compose network: start and poll pipeline jobs, fetch pending card
  texts (capped), mark a card sent, and the daily digest. Hidden from the OpenAPI schema and
  refused unless the caller is on a loopback or private address.
- `/v1/review/{token}`: the analyst's review page reads the card (GET changes nothing) and records
  a decision (POST). The token is the only credential; a bad one is a 404.
- `/v1/watch/debarments`: debarments seen by the watch that match a supplier in the live graph.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import Engine, text

from tenderwatch.api.console import LABEL
from tenderwatch.api.display import entity_label
from tenderwatch.api.schemas import (
    DECISION_TEXT,
    Debarment,
    DebarmentPage,
    Reason,
    ReviewIn,
    ReviewOut,
)
from tenderwatch.live import cards as cd
from tenderwatch.live import pipeline as pl
from tenderwatch.live.watch import digest
from tenderwatch.settings import get_settings

log = logging.getLogger(__name__)
QUESTION = (
    "Do these indicators deserve a closer look by an analyst? This is a judgement about the "
    "indicators, not about whether anyone did anything wrong."
)

WATCH_CAVEAT = (
    "A debarment is a public administrative record about a supplier, published by DNCP. A match "
    "says that supplier appears in the live data; it is not evidence about any tender."
)


def _local_only(request: Request) -> None:
    host = request.client.host if request.client else ""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if host != "testclient" and (ip is None or not (ip.is_loopback or ip.is_private)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "local callers only")


class JobIn(BaseModel):
    kind: str = Field("check", pattern="^(check|backfill|watch)$")
    year: int | None = None


class CardOut(BaseModel):
    id: int
    ocid: str
    text: str
    variant: str


class PendingOut(BaseModel):
    items: list[CardOut]
    waiting: int = Field(description="Pending cards not in this batch")
    chat_id: str = Field(description="Telegram chat (from .env), so no workflow JSON holds it")


def _iso(x: datetime | None) -> str | None:
    return None if x is None else x.isoformat()


def live_router(db: Engine) -> APIRouter:
    r = APIRouter()
    internal = APIRouter(
        prefix="/live", include_in_schema=False, dependencies=[Depends(_local_only)]
    )
    lock = threading.Lock()

    @internal.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
    def start(body: JobIn) -> dict[str, Any]:
        params = {} if body.year is None else {"year": body.year}
        if body.kind == "backfill" and body.year is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "backfill needs a year")
        with lock:
            try:
                jid = pl.create_job(db, body.kind, params)
            except pl.JobRunning as exc:
                raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
            except (KeyError, ValueError) as exc:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
            threading.Thread(
                target=pl.run_job, args=(db, jid), name=f"live-job-{jid}", daemon=True
            ).start()
        return pl.job(db, jid) or {"id": jid}

    @internal.get("/jobs/{job_id}")
    def get_job(job_id: int) -> dict[str, Any]:
        pl.mark_stale(db)
        info = pl.job(db, job_id)
        if info is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found")
        return {**info, "chat_id": get_settings().tw_telegram_chat_id}

    @internal.get("/cards/pending")
    def pending(limit: int = 5) -> PendingOut:
        s = get_settings()
        n = max(0, min(limit, s.review_cards_per_run))
        with db.connect() as conn:
            ids = cd.pending_ids(conn, n)
            data = cd.load(conn, ids)
            names = cd.supplier_names(conn) if data else []
            waiting = cd.counts(conn).get("pending", 0) - len(ids)
        items = []
        for d in data:
            token = cd.make_token(d.id, s.review_secret, s.review_token_days)
            link = f"{s.live_console_url.rstrip('/')}/review/{token}"
            text_, variant = cd.build(d, link, names)
            items.append(CardOut(id=d.id, ocid=d.ocid, text=text_, variant=variant))
        return PendingOut(items=items, waiting=max(0, waiting), chat_id=s.tw_telegram_chat_id)

    @internal.get("/cards/batch")
    def batch(limit: int = 5) -> list[dict[str, Any]]:
        """The same capped batch as a flat list, one n8n item per card (empty: nothing to send)."""
        p = pending(limit)
        return [{**c.model_dump(), "chat_id": p.chat_id, "waiting": p.waiting} for c in p.items]

    @internal.post("/cards/{card_id}/sent")
    def sent(card_id: int) -> dict[str, Any]:
        days = get_settings().review_token_days
        now = datetime.now(UTC)
        with db.begin() as conn:
            n = conn.execute(
                text(
                    "update review_cards set status = 'sent', sent_at = :now, expires_at = :exp "
                    "where id = :id and status = 'pending'"
                ),
                {"id": card_id, "now": now, "exp": now + timedelta(days=days)},
            ).rowcount
        if not n:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no pending card with that id")
        return {"id": card_id, "status": "sent"}

    def card_for(token: str) -> int:
        card_id = cd.read_token(token, get_settings().review_secret)
        if card_id is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "review link not found or expired")
        return card_id

    def review_out(card_id: int) -> ReviewOut:
        with db.connect() as conn:
            data = cd.load(conn, [card_id])
            row = conn.execute(
                text(
                    "select c.status, c.expires_at, c.reasons, r.decision, r.note, r.decided_at "
                    "from review_cards c left join reviews r on r.card_id = c.id where c.id = :id"
                ),
                {"id": card_id},
            ).first()
        if not data or row is None or row.status == "baseline":
            raise HTTPException(status.HTTP_404_NOT_FOUND, "review link not found or expired")
        d = data[0]
        reasons = json.loads(row.reasons or "[]")
        return ReviewOut(
            label=LABEL,
            question=QUESTION,
            ocid=d.ocid,
            title=d.title,
            buyer_name=d.buyer,
            method=d.method,
            value=d.value,
            currency=d.currency,
            rule_score=d.rule_score,
            tier=d.tier,
            indicators=[Reason(flag=str(x["flag"]), name=str(x["name"])) for x in reasons],
            choices=DECISION_TEXT,
            decision=row.decision,
            note=row.note,
            decided_at=_iso(row.decided_at),
            expires_at=_iso(row.expires_at),
        )

    @r.get("/v1/review/{token}", tags=["review"])
    def review(token: str) -> ReviewOut:
        return review_out(card_for(token))

    @r.post("/v1/review/{token}", tags=["review"])
    def decide(token: str, body: ReviewIn) -> ReviewOut:
        card_id = card_for(token)
        review_out(card_id)  # 404 for baseline or vanished cards
        with db.begin() as conn:
            conn.execute(
                text(
                    "insert into reviews (card_id, decision, note, decided_at) "
                    "values (:id, :d, :n, now()) on conflict (card_id) do update set "
                    "decision = excluded.decision, note = excluded.note, decided_at = now()"
                ),
                {"id": card_id, "d": body.decision, "n": (body.note or "").strip() or None},
            )
        return review_out(card_id)

    @internal.post("/digest")
    def make_digest() -> dict[str, Any]:
        """Build, record and return the digest text (n8n sends it); counts the matches once."""
        s = get_settings()
        return {**digest(db, s.live_console_url), "chat_id": s.tw_telegram_chat_id}

    @r.get("/v1/watch/debarments", tags=["watch"])
    def debarments(limit: int = 100) -> DebarmentPage:
        with db.connect() as conn:
            rows = conn.execute(
                text(
                    "select w.matched_entity_id, w.sanction_type, w.start_date, w.status, "
                    "w.first_seen, e.kind, s.identifier, s.is_natural_person "
                    "from sanction_watch w join entities e on e.id = w.matched_entity_id "
                    "join suppliers s on s.id = e.id "
                    "order by w.start_date desc nulls last, w.key limit :n"
                ),
                {"n": max(1, min(limit, 500))},
            ).all()
        return DebarmentPage(
            label=LABEL,
            caveat=WATCH_CAVEAT,
            items=[
                Debarment(
                    label=entity_label(
                        str(x.kind), str(x.identifier), is_natural_person=bool(x.is_natural_person)
                    ),
                    entity_id=x.matched_entity_id,
                    sanction_type=x.sanction_type,
                    start_date=x.start_date,
                    status=x.status,
                    first_seen=x.first_seen.isoformat(),
                )
                for x in rows
            ],
        )

    r.include_router(internal)
    return r
