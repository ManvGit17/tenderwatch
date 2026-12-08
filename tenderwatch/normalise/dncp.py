"""Map one OCDS compiled release (DNCP flavour) to TenderWatch's relational shape.

Pure functions, no database access: `normalise(release)` returns a `ProcessBundle` whose parts
mirror the tables in tenderwatch/model/tables.py. Suppliers are referenced by `SupplierKey`
(scheme, identifier) rather than by database id; the loader resolves keys to ids.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, NamedTuple

from pydantic import BaseModel, Field

# Bump when normalisation output changes: it is part of the content hash, so every process is
# rewritten on the next ingest instead of being skipped as unchanged.
NORMALISER_VERSION = "2"
NATURAL_PERSON_PREFIX = "Persona F"  # legalEntityTypeDetail "Persona Física - …"
CONSORTIUM = "Consorcio"
SUPPLIER_ROLES = frozenset({"tenderer", "supplier"})


class SupplierKey(NamedTuple):
    scheme: str
    identifier: str


class SupplierIn(BaseModel):
    key: SupplierKey
    name: str | None = None
    legal_entity_type: str | None = None
    is_natural_person: bool = False
    is_consortium: bool = False


class TenderIn(BaseModel):
    tender_id: str | None = None
    buyer_id: str | None = None
    title: str | None = None
    status: str | None = None
    status_details: str | None = None
    procurement_method: str | None = None
    method_details: str | None = None
    main_category: str | None = None
    value_amount: Decimal | None = None
    currency: str | None = None
    date_published: datetime | None = None
    tender_start: datetime | None = None
    tender_end: datetime | None = None
    number_of_tenderers: int | None = None


class LotIn(BaseModel):
    lot_id: str
    title: str | None = None
    value_amount: Decimal | None = None
    currency: str | None = None
    status: str | None = None


class BidIn(BaseModel):
    bid_id: str
    status: str | None = None
    value_amount: Decimal | None = None
    currency: str | None = None
    tenderers: list[SupplierKey] = Field(default_factory=list)


class AwardIn(BaseModel):
    award_id: str
    status: str | None = None
    status_details: str | None = None
    date: datetime | None = None
    value_amount: Decimal | None = None
    currency: str | None = None
    suppliers: list[SupplierKey] = Field(default_factory=list)


class ContractIn(BaseModel):
    contract_id: str
    award_id: str | None = None
    status: str | None = None
    value_amount: Decimal | None = None
    currency: str | None = None
    date_signed: datetime | None = None
    amendments_count: int = 0
    amendments_amount: Decimal | None = None


class ComplaintIn(BaseModel):
    complaint_id: str
    events_count: int = 0
    last_event_type: str | None = None
    status: str | None = None


class ProcessBundle(BaseModel):
    ocid: str
    release_id: str | None = None
    release_date: datetime | None = None
    content_sha256: str
    buyer_id: str | None = None
    buyer_name: str | None = None
    suppliers: dict[SupplierKey, SupplierIn] = Field(default_factory=dict)
    tender: TenderIn | None = None
    lots: list[LotIn] = Field(default_factory=list)
    tenderers: list[SupplierKey] = Field(default_factory=list)
    bids: list[BidIn] = Field(default_factory=list)
    awards: list[AwardIn] = Field(default_factory=list)
    contracts: list[ContractIn] = Field(default_factory=list)
    complaints: list[ComplaintIn] = Field(default_factory=list)


def content_hash(release: dict[str, Any]) -> str:
    """sha256 of the release's canonical JSON (key order and whitespace do not matter)."""
    canonical = json.dumps(release, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload = f"normaliser-v{NORMALISER_VERSION}|{canonical}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _money(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _get(obj: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def supplier_key(party: dict[str, Any]) -> SupplierKey:
    """Stable identity for a party: its tax ID when it has one, else its OCDS party id."""
    ident = party.get("identifier") or {}
    scheme, number = _str(ident.get("scheme")), _str(ident.get("id"))
    if scheme and number:
        return SupplierKey(scheme, number.upper())
    return key_from_party_id(str(party.get("id")))


# DNCP party ids embed the tax ID: "PY-RUC-<ruc>". References sometimes point at such an id that
# is missing from the process's parties[]; parsing it keeps one firm as one supplier.
_ID_SCHEMES = ("PY-RUC",)


def key_from_party_id(pid: str) -> SupplierKey:
    for scheme in _ID_SCHEMES:
        prefix = f"{scheme}-"
        if pid.startswith(prefix) and len(pid) > len(prefix):
            return SupplierKey(scheme, pid[len(prefix) :].upper())
    return SupplierKey("party-id", pid)


def _ref_keys(refs: Any, by_party_id: dict[str, SupplierKey]) -> list[SupplierKey]:
    """Map organisation references ({"id": party id}) to supplier keys, de-duplicated, in order."""
    keys: list[SupplierKey] = []
    for ref in refs or []:
        pid = str((ref or {}).get("id"))
        key = by_party_id.get(pid) or key_from_party_id(pid)
        if key not in keys:
            keys.append(key)
    return keys


def normalise(release: dict[str, Any]) -> ProcessBundle:
    """Normalise one compiled release (with or without a `compiledRelease` wrapper)."""
    release = release.get("compiledRelease", release)
    ocid = _str(release.get("ocid"))
    if not ocid:
        raise ValueError("release has no ocid")

    suppliers: dict[SupplierKey, SupplierIn] = {}
    by_party_id: dict[str, SupplierKey] = {}
    for party in release.get("parties") or []:
        roles = set(party.get("roles") or [])
        key = supplier_key(party)
        by_party_id[str(party.get("id"))] = key
        if not roles & SUPPLIER_ROLES:
            continue
        detail = _str(_get(party, "details", "legalEntityTypeDetail"))
        suppliers[key] = SupplierIn(
            key=key,
            name=_str(_get(party, "identifier", "legalName")) or _str(party.get("name")),
            legal_entity_type=detail,
            is_natural_person=bool(detail and detail.startswith(NATURAL_PERSON_PREFIX)),
            is_consortium=detail == CONSORTIUM,
        )

    def ensure(keys: list[SupplierKey]) -> list[SupplierKey]:
        # A referenced organisation missing from parties[] still needs a supplier row.
        for key in keys:
            suppliers.setdefault(key, SupplierIn(key=key))
        return keys

    t = release.get("tender") or {}
    buyer_id = _str(_get(release, "buyer", "id"))
    tender = TenderIn(
        tender_id=_str(t.get("id")),
        buyer_id=buyer_id,
        title=_str(t.get("title")),
        status=_str(t.get("status")),
        status_details=_str(t.get("statusDetails")),
        procurement_method=_str(t.get("procurementMethod")),
        method_details=_str(t.get("procurementMethodDetails")),
        main_category=_str(t.get("mainProcurementCategory")),
        value_amount=_money(_get(t, "value", "amount")),
        currency=_str(_get(t, "value", "currency")),
        date_published=_dt(t.get("datePublished")),
        tender_start=_dt(_get(t, "tenderPeriod", "startDate")),
        tender_end=_dt(_get(t, "tenderPeriod", "endDate")),
        number_of_tenderers=_int(t.get("numberOfTenderers")),
    )

    lots = []
    seen_lots: set[str] = set()
    for lot in t.get("lots") or []:
        lot_id = _str(lot.get("id"))
        if lot_id and lot_id not in seen_lots:
            seen_lots.add(lot_id)
            lots.append(
                LotIn(
                    lot_id=lot_id,
                    title=_str(lot.get("title")),
                    value_amount=_money(_get(lot, "value", "amount")),
                    currency=_str(_get(lot, "value", "currency")),
                    status=_str(lot.get("status")),
                )
            )

    bids = []
    seen_bids: set[str] = set()
    for bid in _get(release, "bids", "details") or []:
        bid_id = _str(bid.get("id"))
        if bid_id and bid_id not in seen_bids:
            seen_bids.add(bid_id)
            bids.append(
                BidIn(
                    bid_id=bid_id,
                    status=_str(bid.get("status")),
                    value_amount=_money(_get(bid, "value", "amount")),
                    currency=_str(_get(bid, "value", "currency")),
                    tenderers=ensure(_ref_keys(bid.get("tenderers"), by_party_id)),
                )
            )

    awards = []
    seen_awards: set[str] = set()
    for award in release.get("awards") or []:
        award_id = _str(award.get("id"))
        if award_id and award_id not in seen_awards:
            seen_awards.add(award_id)
            awards.append(
                AwardIn(
                    award_id=award_id,
                    status=_str(award.get("status")),
                    status_details=_str(award.get("statusDetails")),
                    date=_dt(award.get("date")),
                    value_amount=_money(_get(award, "value", "amount")),
                    currency=_str(_get(award, "value", "currency")),
                    suppliers=ensure(_ref_keys(award.get("suppliers"), by_party_id)),
                )
            )

    contracts = []
    seen_contracts: set[str] = set()
    for contract in release.get("contracts") or []:
        contract_id = _str(contract.get("id"))
        if not contract_id or contract_id in seen_contracts:
            continue
        seen_contracts.add(contract_id)
        amendments = contract.get("amendments") or []
        amounts = [_money(_get(a, "amendsAmount", "amount")) for a in amendments]
        present = [a for a in amounts if a is not None]
        contracts.append(
            ContractIn(
                contract_id=contract_id,
                award_id=_str(contract.get("awardID")),
                status=_str(contract.get("status")),
                value_amount=_money(_get(contract, "value", "amount")),
                currency=_str(_get(contract, "value", "currency")),
                date_signed=_dt(contract.get("dateSigned")),
                amendments_count=len(amendments),
                amendments_amount=sum(present, Decimal(0)) if present else None,
            )
        )

    complaints = []
    seen_complaints: set[str] = set()
    for complaint in release.get("complaints") or []:
        complaint_id = _str(complaint.get("id"))
        if not complaint_id or complaint_id in seen_complaints:
            continue
        seen_complaints.add(complaint_id)
        events = complaint.get("events") or []
        last = events[-1] if events else {}
        complaints.append(
            ComplaintIn(
                complaint_id=complaint_id,
                events_count=len(events),
                last_event_type=_str(last.get("type")),
                status=_str(last.get("status")),
            )
        )

    return ProcessBundle(
        ocid=ocid,
        release_id=_str(release.get("id")),
        release_date=_dt(release.get("date")),
        content_sha256=content_hash(release),
        buyer_id=buyer_id,
        buyer_name=_str(_get(release, "buyer", "name")),
        suppliers=suppliers,
        tender=tender if t else None,
        lots=lots,
        tenderers=ensure(_ref_keys(t.get("tenderers"), by_party_id)),
        bids=bids,
        awards=awards,
        contracts=contracts,
        complaints=complaints,
    )
