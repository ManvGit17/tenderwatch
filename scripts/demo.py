"""The 3-minute console demo (make demo) and its scriptable check (make demo-check).

Picks the demo buyer deterministically: among buyers with at least one tender that has a
model-validated explanation, the one with the most high-tier tenders (ties by buyer id), preferring
buyers where such a tender's winner has co-bidders, so the graph step has edges. Then it
follows the API: that buyer's riskiest tender with a model explanation (else its riskiest tender),
the tender's first winning bidder, and that supplier's graph. It prints a timed walkthrough with
deep links and opens the browser at step 1; `--check` requests every link instead and fails unless
each is HTTP 200 and carries the risk label (pages) or the expected fields (API).

Everything shown is a risk indicator for analyst review, not a finding of wrongdoing. Suppliers are
printed only by their console label (tax ID; persons and foreign suppliers masked).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import webbrowser
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import text

from tenderwatch.db import get_engine

PAGE_MARK = "risk indicators for analyst review"  # in index.html's <title>; the banner renders it
LABEL = "Risk indicators for analyst review"


@dataclass(frozen=True)
class Demo:
    buyer_id: str
    buyer_name: str
    ocid: str
    title: str
    source: str
    entity_id: int
    supplier_label: str


def base_url() -> str:
    return f"http://127.0.0.1:{os.environ.get('API_PORT', '8000')}"


def wait_healthy(client: httpx.Client, seconds: float = 60) -> None:
    end = time.monotonic() + seconds
    while True:
        try:
            if client.get("/health").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        if time.monotonic() > end:
            raise SystemExit(f"API not healthy at {client.base_url} (docker compose ps; make up)")
        time.sleep(2)


def pick_buyer() -> str:
    """The demo buyer: most high-tier tenders among buyers with a model-explained tender, preferring
    buyers where such a tender's winner has co-bidders (so the graph step has edges to show)."""
    with get_engine().connect() as conn:
        row = conn.execute(
            text(
                "with explained as (select distinct x.unit_id ocid from explanations x "
                " where x.unit_kind = 'tender' and x.status = 'validated' "
                " and x.model <> 'template'), "
                "linked as (select distinct e.ocid from explained e "
                " join award_suppliers a on a.ocid = e.ocid "
                " join awards aw on aw.ocid = a.ocid and aw.award_id = a.award_id "
                " and aw.status = 'active' "
                " join entity_suppliers es on es.supplier_id = a.supplier_id "
                " where exists (select 1 from graph_pairs p "
                "  where es.entity_id in (p.a_entity_id, p.b_entity_id))), "
                "b as (select t.buyer_id, count(*) filter (where s.tier = 'high') nh, "
                " count(e.ocid) ne, count(l.ocid) nl from tenders t "
                " join tender_scores s using (ocid) "
                " left join explained e on e.ocid = t.ocid left join linked l on l.ocid = t.ocid "
                " where t.buyer_id is not null group by 1) "
                "select buyer_id from b where ne > 0 "
                "order by (nl > 0) desc, nh desc, buyer_id limit 1"
            )
        ).first()
    if row is None:
        raise SystemExit("no tender has a model-validated explanation yet (make explain)")
    return str(row.buyer_id)


def build(client: httpx.Client) -> Demo:
    buyer_id = pick_buyer()
    page = client.get("/v1/tenders", params={"buyer_id": buyer_id, "limit": 25}).json()["items"]
    if not page:
        raise SystemExit(f"buyer {buyer_id} has no scored tenders")
    # Riskiest model-explained tender whose winner has co-bidders (so the graph has something to
    # show); else the riskiest model-explained tender; else the riskiest tender.
    explained = [t for t in page if t["explanation"] == "model"] or page[:1]
    chosen: tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None = None
    for t in explained:
        detail = client.get(f"/v1/tenders/{quote(t['ocid'], safe='')}").json()
        winners = [b for b in detail["bidders"] if b["won"]] or detail["bidders"]
        if not winners:
            continue
        graph = client.get(f"/v1/suppliers/{winners[0]['entity_id']}/graph").json()
        has_cobidders = any(n["type"] == "cobidder" for n in graph["nodes"])
        if chosen is None or has_cobidders:
            chosen = (t, detail, winners[0])
        if has_cobidders:
            break
    if chosen is None:
        raise SystemExit(f"buyer {buyer_id}: no explained tender with a bidder to follow")
    tender, detail, winner = chosen
    exp = detail.get("explanation") or {}
    return Demo(
        buyer_id=buyer_id,
        buyer_name=tender["buyer_name"] or buyer_id,
        ocid=tender["ocid"],
        title=tender["title"] or tender["ocid"],
        source=exp.get("source", "none"),
        entity_id=int(winner["entity_id"]),
        supplier_label=str(winner["label"]),
    )


def links(d: Demo) -> tuple[list[str], list[str]]:
    """(console pages, API calls) the demo uses."""
    b, o = quote(d.buyer_id, safe=""), quote(d.ocid, safe="")
    pages = ["/", f"/buyers/{b}", f"/tenders/{o}", f"/suppliers/{d.entity_id}"]
    api = [
        "/v1/meta",
        "/v1/buyers",
        f"/v1/tenders?buyer_id={b}",
        f"/v1/tenders/{o}",
        f"/v1/suppliers/{d.entity_id}",
        f"/v1/suppliers/{d.entity_id}/graph",
    ]
    return pages, api


def walkthrough(d: Demo, base: str) -> str:
    pages, _ = links(d)
    steps = [
        (
            "0:00",
            pages[0],
            "Buyers, ordered by high-tier tenders. Point at the banner: every screen says "
            "these are risk indicators for analyst review, not findings of wrongdoing.",
        ),
        (
            "0:30",
            pages[1],
            f"Search or click '{d.buyer_name}'. Its tenders, riskiest first; each score shows "
            "its tier and the same wording.",
        ),
        (
            "1:00",
            pages[2],
            f"Open '{d.title[:70]}'. Walk the explanation ({d.source}): each sentence cites "
            "evidence items, each indicator has innocent explanations, and the caveat is fixed "
            "text. Then the 13-indicator table and the bidders.",
        ),
        (
            "2:00",
            pages[3],
            f"Click the winning bidder {d.supplier_label}: shown by tax ID only. Its indicators "
            "over won tenders, then the graph of buyers and co-bidders. Read the caption: "
            "co-bidding is common in small markets; a link is not evidence of coordination.",
        ),
        ("2:45", "", "Close: everything here is for analyst review; nothing asserts guilt."),
    ]
    out = ["TenderWatch console demo (about 3 minutes)", ""]
    for t, path, say in steps:
        out.append(f"[{t}] {base + path if path else ''}".rstrip())
        out.append(f"       {say}")
    return "\n".join(out)


def check(client: httpx.Client, d: Demo) -> list[str]:
    pages, api = links(d)
    problems = []
    for path in pages:
        r = client.get(path)
        ok = r.status_code == 200 and PAGE_MARK in r.text.lower()
        print(f"{'ok ' if ok else 'BAD'} {r.status_code} page {path}")
        if not ok:
            problems.append(path)
    for path in api:
        r = client.get(path)
        body: Any = (
            r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        )
        ok = r.status_code == 200
        if path == "/v1/meta":
            ok = ok and str(body.get("label", "")).startswith(LABEL)
        if path.startswith("/v1/tenders/"):
            exp = body.get("explanation") or {}
            ok = ok and str(exp.get("caveat", "")).startswith("These are risk indicators")
        if path.endswith("/graph"):
            ok = (
                ok
                and len(body.get("nodes", [])) <= 41
                and "not evidence" in body.get("caption", "")
            )
        print(f"{'ok ' if ok else 'BAD'} {r.status_code} api  {path}")
        if not ok:
            problems.append(path)
    return problems


def api_memory() -> str:
    docker = shutil.which("docker")
    if docker is None:
        return "docker not found"
    try:
        r = subprocess.run(  # noqa: S603 - fixed argv, docker from PATH
            [docker, "stats", "--no-stream", "--format", "{{.Name}} {{.MemUsage}}"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "docker stats unavailable"
    return next((ln for ln in r.stdout.splitlines() if "tenderwatch-api" in ln), "api not running")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="request every demo link; no browser")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    base = base_url()
    with httpx.Client(base_url=base, timeout=60) as client:
        wait_healthy(client)
        d = build(client)
        if args.check:
            start = time.monotonic()
            problems = check(client, d)
            print(f"checked in {time.monotonic() - start:.1f}s; {api_memory()}")
            if problems:
                print(f"{len(problems)} link(s) failed", file=sys.stderr)
                return 1
            print("demo-check ok")
            return 0
    print(walkthrough(d, base))
    if not args.no_browser:
        webbrowser.open(base + "/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
