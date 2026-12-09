"""Capture the README GIF: buyer -> ranked tenders -> tender -> supplier graph (make readme-gif).

Drives the console on the running eval API with Playwright (dependency group `media`, never in the
API image), follows the same demo path as `make demo` (scripts/demo.py), and builds
docs/media/demo.gif with Pillow. Supplier identifiers (tax IDs, masked ids) are blanked in the
page and in every API response before each screenshot, because the README is a public,
aggregate-only doc. Before anything is written, the visible text of every frame is checked for
every known supplier name (10+ characters, accents and case ignored) and every
natural-person RUC, exactly as `make console-privacy` checks API responses; one hit aborts.

Setup once: uv sync --group media && uv run playwright install chromium
"""

from __future__ import annotations

import io
import re
import sys
from pathlib import Path
from urllib.parse import quote

import httpx
from PIL import Image
from playwright.sync_api import Page, Route, sync_playwright
from sqlalchemy import text

from scripts.demo import base_url, build, wait_healthy
from tenderwatch.api.display import fold
from tenderwatch.db import get_engine
from tenderwatch.privacy import IDENTIFIER_PATTERN

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "media" / "demo.gif"
VIEW = {"width": 1280, "height": 800}
WIDTH = 960  # GIF width; height scales
MIN_NAME = 10
MAX_BYTES = 3 * 2**20


def forbidden() -> tuple[re.Pattern[str], list[str]]:
    with get_engine().connect() as conn:
        names = {
            fold(str(n)).strip()
            for (n,) in conn.execute(
                text(
                    "select name from supplier_names union "
                    "select latest_name from suppliers where latest_name is not null"
                )
            )
            if n and len(str(n).strip()) >= MIN_NAME
        }
        rucs = [
            str(r)
            for (r,) in conn.execute(
                text("select identifier from suppliers where is_natural_person")
            )
        ]
    alts = sorted((re.escape(n) for n in names), key=len, reverse=True)
    return re.compile(r"(?<!\w)(?:" + "|".join(alts) + r")(?!\w)"), rucs


# The console shows firms by tax ID and persons by a masked id, for analysts. The README is a
# public doc (aggregate only, docs/ethics.md section 1), so every such label is blanked in the page
# before the screenshot, including the graph's SVG labels; IDENTIFIER_PATTERN then checks it.
REDACT_JS = r"""() => {
  const kinds = /\b(company|person|foreign|entity):[^\s,;)]+/g;
  const bare = /\b\d{6,8}-\d\b|\bDNCP-\d{6}\b|\bPF-[0-9a-f]{8}\b/g;
  const dots = "\u2022\u2022\u2022";
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const t = n.nodeValue.replace(kinds, "$1:" + dots).replace(bare, dots);
    if (t !== n.nodeValue) n.nodeValue = t;
  }
  return document.body.innerText + "\n" + document.body.textContent;
}"""


LABELLED = re.compile(r"\b(company|person|foreign|entity):[^\s,;)\"]+")
DOTS = "\u2022\u2022\u2022"


def redact(body: str) -> str:
    """Blank supplier labels and identifiers in an API response before the console renders it
    (the graph is drawn on a canvas, so the DOM pass alone cannot reach its labels)."""
    return IDENTIFIER_PATTERN.sub(DOTS, LABELLED.sub(lambda m: f"{m.group(1)}:{DOTS}", body))


def shot(page: Page, scroll_to: str | None = None) -> tuple[Image.Image, str]:
    if scroll_to:  # put the anchor near the top of the viewport
        page.get_by_text(scroll_to, exact=False).first.evaluate(
            "e => { e.scrollIntoView({block: 'start'}); window.scrollBy(0, -70); }"
        )
    page.wait_for_timeout(500)
    body = str(page.evaluate(REDACT_JS))
    page.wait_for_timeout(100)
    img = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
    return img, body


def main() -> int:
    base = base_url()
    with httpx.Client(base_url=base, timeout=60) as client:
        wait_healthy(client)
        demo = build(client)
    b, o = quote(demo.buyer_id, safe=""), quote(demo.ocid, safe="")
    steps: list[tuple[str, str | None, int]] = [  # (path, text to scroll to, ms on screen)
        ("/", None, 2200),
        (f"/buyers/{b}", None, 2600),
        (f"/tenders/{o}", None, 3600),
        (f"/tenders/{o}", "Bidders", 2600),
        (f"/suppliers/{demo.entity_id}", None, 2400),
        (f"/suppliers/{demo.entity_id}", "Buyers and co-bidders", 4000),
    ]
    frames: list[tuple[Image.Image, int]] = []
    texts: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport=VIEW, device_scale_factor=1)
        served: list[str] = []

        def rewrite(route: Route) -> None:
            resp = route.fetch()
            body = redact(resp.text())
            served.append(body)
            route.fulfill(response=resp, body=body)

        page.route("**/v1/**", rewrite)
        for path, anchor, ms in steps:
            if page.url != base + path:
                page.goto(base + path, wait_until="networkidle")
            img, body = shot(page, anchor)
            frames.append((img, ms))
            texts.append(body)
        browser.close()

    pattern, rucs = forbidden()
    blob = fold("\n".join(texts))
    names_found = len({m.group(0) for m in pattern.finditer(blob)})
    rucs_found = sum(1 for r in rucs if r in "\n".join(texts))
    ids_found = sum(len(IDENTIFIER_PATTERN.findall(t)) for t in [*texts, *served])
    label_ok = all("risk indicators for analyst review" in t.lower() for t in texts)
    print(
        f"frames {len(frames)}; supplier names found {names_found}; person RUCs found "
        f"{rucs_found}; identifiers left after redaction {ids_found} "
        f"({len(served)} API responses rewritten); "
        f"risk label on every frame: {label_ok}"
    )
    if names_found or rucs_found or ids_found or not label_ok:
        print("privacy or label check failed; no GIF written", file=sys.stderr)
        return 1

    scaled = [
        (im.resize((WIDTH, round(im.height * WIDTH / im.width)), Image.Resampling.LANCZOS), ms)
        for im, ms in frames
    ]
    pal = [im.quantize(colors=128, method=Image.Quantize.MEDIANCUT) for im, _ in scaled]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    pal[0].save(
        OUT,
        save_all=True,
        append_images=pal[1:],
        duration=[ms for _, ms in scaled],
        loop=0,
        optimize=True,
        disposal=1,
    )
    size = OUT.stat().st_size
    print(f"wrote {OUT.relative_to(ROOT).as_posix()}: {size / 2**20:.2f} MiB")
    return 0 if size <= MAX_BYTES else 1


if __name__ == "__main__":
    raise SystemExit(main())
