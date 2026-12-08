"""Paraguayan procurement thresholds, with their sources.

Procedure ceilings are set in *jornales mínimos* (daily minimum wages) in force on the date of the
call (Ley 2051/2003 Art. 16). The 2024 data mixes procedures of both laws:

- Ley 2051/2003 Art. 16 (text: bacn.gov.py, Ley N° 2051/2003): Contratación Directa below
  2,000 jornales; Licitación por Concurso de Ofertas from 2,000 to 10,000; Licitación Pública
  above 10,000. Art. 21: Licitación Pública minimum 20 calendar days (national), 40 (international).
- Ley 7021/2022 (DNCP portal, "Nuevos procedimientos de contratación"): Licitación de Menor
  Cuantía below 5,000 jornales; Licitación Pública above 5,000.

Jornal mínimo (actividades diversas no especificadas, Capital):
- 103,091 PYG from 2023-07-01 (monthly minimum wage 2,680,373 PYG);
- 107,627 PYG from 2024-07-01 (2,798,309 PYG; Decreto 1909/2024, Resolución MTESS 507/2024).

Earlier jornal values are not sourced here, so calls published before 2023-07-01 get no ceiling
(threshold flags report `na` for them rather than guess).
"""

from __future__ import annotations

from datetime import date

# (valid_from, PYG per jornal), ascending.
JORNAL_PYG: tuple[tuple[date, int], ...] = (
    (date(2023, 7, 1), 103_091),
    (date(2024, 7, 1), 107_627),
)
# The last sourced value is used up to this date (the next annual adjustment is each July).
JORNAL_VALID_UNTIL = date(2025, 6, 30)

# Upper limit of each procedure, in jornales: an estimate at or above it requires a stricter one.
CEILING_JORNALES: dict[str, int] = {
    "Contratación Directa": 2_000,  # Ley 2051 Art. 16 c)
    "Menor cuantía nacional": 5_000,  # Ley 7021 (Licitación de Menor Cuantía)
    "Concurso de Ofertas": 10_000,  # Ley 2051 Art. 16 b)
}

# Ley 2051 Art. 21: minimum days from the (last) publication of the call to the offer deadline.
MIN_WINDOW_DAYS: dict[str, int] = {
    "Licitación Pública Nacional": 20,
    "Licitación Pública Internacional": 40,
}


def jornal_on(day: date) -> int | None:
    """The jornal mínimo in force on `day`, or None outside the sourced range."""
    if day < JORNAL_PYG[0][0] or day > JORNAL_VALID_UNTIL:
        return None
    value = JORNAL_PYG[0][1]
    for start, amount in JORNAL_PYG:
        if day >= start:
            value = amount
    return value


def ceiling_pyg(method: str | None, day: date | None) -> int | None:
    """The PYG ceiling of procedure `method` for a call published on `day`, if known."""
    if method is None or day is None or method not in CEILING_JORNALES:
        return None
    jornal = jornal_on(day)
    return None if jornal is None else CEILING_JORNALES[method] * jornal
