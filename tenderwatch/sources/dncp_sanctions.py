"""Parse DNCP's public sanctions search pages (shared by eval ground truth and the live watch).

Source: https://www.contrataciones.gov.py/buscador/sanciones.html. Only the sanction id, supplier
RUC, type, start date, status and resolution kinds are parsed: **supplier names and page slugs are
never read into a field** (docs/ethics.md). Moved here from `eval/groundtruth/dncp_sanctions.py` so
production code never imports `eval`; behaviour is unchanged.

Sanction types: INHA = Inhabilitación (debarment), AMO = Amonestación (warning), MUL = Multa (fine).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import unquote

SEARCH_URL = "https://www.contrataciones.gov.py/buscador/sanciones.html"
TYPES = ("INHA", "AMO", "MUL")
PAGE_SIZE = 10

_ARTICLE = re.compile(r"<article.*?</article>", re.S)
_SANCTION_ID = re.compile(r"/sancion/([^/\"]+)/historial-de-eventos")
_LABEL = re.compile(r'<span class="info-label">([^<]*)</span>\s*(?:<em>)?\s*([^<]*)')
_RESOLUTION = re.compile(r"Descargar Resoluci[oó]n de ([A-ZÁÉÍÓÚÑ ]+)")
_TOTAL = re.compile(r"de\s+([\d.,]+)\s+resultados")


@dataclass(frozen=True)
class Sanction:
    sanction_id: str
    ruc: str
    sanction_type: str
    start_date: str  # ISO yyyy-mm-dd, or "" if not shown
    status: str  # e.g. "Inhabilitación Cumplida"; "" when the page shows none
    resolutions: str  # distinct resolution kinds, ";"-joined, e.g. "INHABILITACION;RECONSIDERACION"

    @property
    def revoked(self) -> bool:
        return "revocada" in self.status.lower()


def normalise_id(raw: str) -> str:
    """Reduce a page's sanction token to its base64 core.

    Links URL-encode the token twice and sometimes append stray characters after it
    (e.g. a trailing backtick or '+'), so the same sanction shows several raw ids.
    """
    decoded = unquote(unquote(raw))
    match = re.match(r"[A-Za-z0-9+/]+=*", decoded)
    return match.group(0) if match else decoded


def _iso(date_text: str) -> str:
    date_text = date_text.strip()
    if not date_text:
        return ""
    return datetime.strptime(date_text, "%d-%m-%Y").date().isoformat()


def parse_total(html: str) -> int:
    """Total number of results the search reports (0 when no 'de N resultados' line)."""
    match = _TOTAL.search(html)
    if not match:
        return html.count("<article")
    return int(re.sub(r"[.,]", "", match.group(1)))


def parse_page(html: str) -> list[Sanction]:
    results = html.find('<ul class="results">')
    if results < 0:
        return []
    sanctions = []
    for article in _ARTICLE.findall(html[results:]):
        id_match = _SANCTION_ID.search(article)
        labels: dict[str, str] = {}
        for label, value in _LABEL.findall(article):
            labels.setdefault(label.strip(), value.strip())
        ruc = labels.get("RUC", "")
        if not ruc:
            continue
        start = labels.get("Fecha de Inicio") or labels.get("Fecha de la Amonestación") or ""
        resolutions = sorted({r.strip() for r in _RESOLUTION.findall(article)})
        sanctions.append(
            Sanction(
                sanction_id=normalise_id(id_match.group(1)) if id_match else "",
                ruc=ruc.upper(),
                sanction_type=labels.get("Tipo de Sanción", ""),
                start_date=_iso(start),
                status=labels.get("Estado", ""),
                resolutions=";".join(resolutions),
            )
        )
    return sanctions
