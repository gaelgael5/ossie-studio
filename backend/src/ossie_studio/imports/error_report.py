"""Compte rendu des erreurs d'un import en CSV (ticket 941de5c4).

Gael (29/11) : « un fichier CSV de compte rendu téléchargeable qui reprenne dans la
colonne 1 le numéro de la ligne qui plante, en colonne 2 le message, et ensuite sur
les colonnes suivantes la ligne complète du fichier source qui plante. »

Une ligne par erreur (une ligne source en erreur sur deux champs en donne deux),
triées par ligne source ; **toutes** les erreurs, pas seulement celles rendues à
l'écran. Séparateur « ; » et BOM UTF-8 : le fichier s'ouvre tel quel dans Excel.
"""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

from ossie_studio.imports.engine import Example, Transformed

_LINE = re.compile(r"^ligne (\d+)$")
BOM = "﻿"


def _line(where: str) -> tuple[int, str]:
    """« ligne 3 » → (3, "3") ; un autre repère (« élément [2] ») est gardé tel quel."""
    found = _LINE.match(where)
    return (int(found.group(1)), found.group(1)) if found else (10**9, where)


def _message(error: dict[str, Any]) -> str:
    """Le message de l'erreur, son champ en cause compris quand il n'y figure pas."""
    text = str(error.get("message") or error.get("code") or "")
    field = str(error.get("field") or error.get("path") or "").removeprefix("$.")
    if error.get("expected"):
        text = f"{text} (attendu : {error['expected']})"
    if field and field not in text:
        text = f"{field} : {text}"
    return text


# Premier caractère qui fait lire une cellule comme une formule par un tableur
# (ticket a76b22ef) : `=`, `+`, `-`, `@`, tabulation, retour chariot.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _text(value: str) -> str:
    """Une cellule écrite comme du texte : précédée d'une apostrophe quand un tableur la
    lirait comme une formule. Les valeurs viennent du fichier ou de l'API importés,
    choisies par n'importe qui : `=HYPERLINK(...)` ne doit pas s'exécuter à l'ouverture."""
    return "'" + value if value.startswith(_FORMULA_START) else value


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _row(cells: list[str]) -> list[str]:
    return [_text(cell) for cell in cells]


def errors_csv(done: Transformed, example: Example) -> str:
    """Le CSV : `ligne;message;` puis les colonnes du fichier source."""
    columns = list(example.columns)
    if not columns:
        # Fichier JSON : les clés des éléments, dans l'ordre où elles apparaissent.
        seen: dict[str, None] = {}
        for record in example.records:
            if isinstance(record.data, dict):
                seen.update(dict.fromkeys(record.data))
        columns = list(seen)
    by_where = {record.where: record.data for record in example.records}
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow(_row(["ligne", "message", *columns]))
    # Template illisible : rien n'a été évalué, une ligne par problème.
    for problem in done.template_problems:
        payload = problem.payload()
        where = f"template ligne {payload['line']}" if payload.get("line") else "template"
        writer.writerow(_row([where, str(payload.get("message") or payload.get("code") or "")]))
    for error in sorted(done.errors, key=lambda e: _line(str(e.get("where") or ""))):
        where = str(error.get("where") or "")
        data = by_where.get(where)
        cells = [_cell(data.get(c)) for c in columns] if isinstance(data, dict) else []
        writer.writerow(_row([_line(where)[1], _message(error), *cells]))
    return BOM + out.getvalue()
