"""Parsers for DNCP's supplier search and consortium-members pages (synthetic HTML)."""

from __future__ import annotations

from tenderwatch.entities.consortia import find_slug, parse_member_rucs

SEARCH = """
<ul class="results">
<li><article><header><h3><a href="/proveedor/consorcio-ficticio-1.html">CONSORCIO FICTICIO</a>
</h3></header><div class="row"><span class="info-label">RUC</span>
<em>DNCP-000001</em></div></article></li>
<li><article><header><h3><a href="/proveedor/consorcio-ficticio-2.html">CONSORCIO FICTICIO</a>
</h3></header><div class="row"><span class="info-label">RUC</span>
<em>80000010-1</em></div></article></li>
</ul>
"""

MEMBERS = """
<div class="dncp-table"><table><caption>Miembros</caption>
<thead><tr><th>RUC</th><th>Proveedor</th><th>Nombre de Fantasía</th><th>Acciones</th></tr></thead>
<tbody>
  <tr><td>80000001-1</td><td>EMPRESA UNO S.A.</td><td>UNO</td>
      <td class="text-center"><a href="/proveedor/empresa-uno.html">Ver</a></td></tr>
  <tr><td>1234567-8</td><td>NOMBRE FICTICIO</td><td></td><td></td></tr>
  <tr><td>80000001-1</td><td>EMPRESA UNO S.A.</td><td>UNO</td><td></td></tr>
</tbody></table></div>
"""

EMPTY = """<div class="dncp-table"><div class="alert alert-info">No se encontraron datos.</div>
</div>"""


def test_find_slug_matches_the_exact_ruc_not_the_first_result() -> None:
    assert find_slug(SEARCH, "80000010-1") == "consorcio-ficticio-2"
    assert find_slug(SEARCH, "dncp-000001") == "consorcio-ficticio-1"
    assert find_slug(SEARCH, "80000099-9") is None


def test_parse_member_rucs_keeps_only_rucs_in_order_without_duplicates() -> None:
    assert parse_member_rucs(MEMBERS) == ["80000001-1", "1234567-8"]


def test_parse_member_rucs_on_a_page_without_members() -> None:
    assert parse_member_rucs(EMPTY) == []
