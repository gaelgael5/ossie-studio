"""Le contenu du PDF d'un contrat de fichiers (ticket docflow 93a2df79) : les parties sur la
page de titre, puis, pour chaque fichier, sa description, sa forme et ses colonnes ; pour un
fichier qui a une colonne qui commande, une section par valeur ; enfin les listes de valeurs
et les catalogues de clés. Le rendu est générique : rien ici ne connaît un métier.

Ce qui est vide ne produit rien : un fichier sans colonne qui commande n'a pas de sections
par valeur, un contrat sans liste n'a pas de partie Listes de valeurs. Les libellés sont
ceux de la fiche à l'écran."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.contrats.files import read_version_spec
from ossie_studio.contrats.files_model import (
    EMPTY,
    Column,
    DataFile,
    FilesSpec,
    Rule,
    Shape,
    ValueList,
)
from ossie_studio.contrats.format import Contract, ContractError
from ossie_studio.contrats.pdf.document import PdfContent, PendingContent, failed, ready
from ossie_studio.contrats.pdf.html import (
    EMPTY as NOTHING,
)
from ossie_studio.contrats.pdf.html import (
    Html,
    esc,
    facts,
    join,
    lines,
    mono,
    muted,
    or_empty,
    table,
    tag,
)
from ossie_studio.contrats.raw import RawContracts

TYPES = {
    "texte": "Texte",
    "entier": "Entier",
    "decimal": "Nombre décimal",
    "date": "Date",
    "date-heure": "Date et heure",
    "booleen": "Booléen",
}
OBLIGATIONS = {
    "obligatoire": "Obligatoire",
    "facultative": "Facultative",
    "vide": "Doit rester vide",
}


SHAPE_KINDS = {"separateur": "Fichier à séparateur"}


def files_pdf_content(root: Path, contract: Contract, name: str) -> PdfContent:
    """Le contenu de la version `name`. Lève ContractError si elle ne se lit pas."""
    spec = read_version_spec(root, contract, name)
    return PdfContent(title=_parties(spec), body=_body(spec))


def files_pdf_reader(
    root: Path, _raw: RawContracts, contract: Contract, name: str
) -> PendingContent:
    """Le contenu de la version `name`, lu entièrement dans la vue (le contenu d'un contrat
    de fichiers est toujours écrit dans le contrat, jamais dans raw)."""
    try:
        return ready(files_pdf_content(root, contract, name))
    except ContractError as exc:
        return failed(exc)


def _type(value: str) -> str:
    return TYPES.get(value, value)


def _obligation(value: str) -> str:
    return OBLIGATIONS.get(value, value)


def _quoted(char: str) -> str:
    if char == "\t":
        return "tabulation"
    if char == " ":
        return "espace"
    return f"« {char} »"


def _parties(spec: FilesSpec) -> Html:
    if not spec.parties:
        return Html("")
    rows = [(mono(p.key), or_empty(p.name)) for p in spec.parties]
    return Html(
        f"<h2>Parties</h2>{table(('Clé de la partie', 'Nom de la partie'), rows, widths=(35, 65))}"
    )


def _body(spec: FilesSpec) -> Html:
    lists = {v.key: v for v in spec.lists}
    parties = {p.key: p.name or p.key for p in spec.parties}
    files = [_file(f, lists, parties) for f in spec.files]
    return Html(join(files) + _lists(spec) + _catalogs(spec))


# --- Un fichier ------------------------------------------------------------------------------


def _shape(shape: Shape) -> Html:
    if shape.escape and shape.escape == shape.quote:
        escape = f"{_quoted(shape.escape)} (par doublement)"
    else:
        escape = _quoted(shape.escape) if shape.escape else "aucun"
    return facts(
        [
            ("Type de fichier", esc(SHAPE_KINDS.get(shape.kind, shape.kind))),
            ("Séparateur", mono(_quoted(shape.separator))),
            ("Encodage", mono(shape.encoding)),
            ("Marque d'ordre des octets (BOM)", esc("oui" if shape.bom else "non")),
            ("Ligne d'en-tête", esc("oui" if shape.header else "non")),
            ("Guillemets", mono(_quoted(shape.quote)) if shape.quote else esc("aucun")),
            ("Échappement", esc(escape)),
        ]
    )


def _column_format(column: Column, lists: dict[str, ValueList]) -> Html:
    """Le format écrit, puis ce que dit la liste de la colonne : sa liste de valeurs, ou la
    liste qu'elle contient (éléments séparés, paires clé-valeur)."""
    parts: list[Html] = []
    if column.format:
        parts.append(mono(column.format))
    if column.list_key:
        found = lists.get(column.list_key)
        parts.append(esc(f"Liste : {found.name or found.key if found else column.list_key}"))
    if column.multiple is not None:
        summary = f"Liste séparée par {_quoted(column.multiple.separator)}"
        if column.multiple.pair:
            summary += (
                f", paires CLÉ{column.multiple.pair}VALEUR (catalogue des clés en fin de document)"
            )
        parts.append(esc(summary))
    return lines(parts) if parts else NOTHING


def _columns(data_file: DataFile, lists: dict[str, ValueList]) -> Html:
    rows = [
        (
            mono(str(rank)),
            Html(f"<strong>{esc(c.name)}</strong>"),
            esc(_type(c.type)),
            or_empty("" if c.length is None else str(c.length)),
            _column_format(c, lists),
            esc(_obligation(c.obligation)),
            or_empty(c.example, code=True),
            or_empty(c.description),
        )
        for rank, c in enumerate(data_file.columns, start=1)
    ]
    headers = (
        "N°", "Nom", "Type", "Longueur", "Format", "Obligation par défaut", "Exemple",
        "Description",
    )  # fmt: skip
    return table(headers, rows, widths=(4, 14, 9, 10, 14, 12, 15, 22))


def _file(data_file: DataFile, lists: dict[str, ValueList], parties: dict[str, str]) -> Html:
    emitters = ", ".join(parties.get(k, k) for k in data_file.emitters)
    head = tag("h2", Html(esc(data_file.name or data_file.key) + " " + muted(f"({data_file.key})")))
    about = tag("p", esc(data_file.description)) if data_file.description else Html("")
    meta = facts(
        [
            ("Émis par", or_empty(emitters)),
            ("Modèle du nom de fichier", or_empty(data_file.name_pattern, code=True)),
        ]
    )
    columns = (
        Html(f"<h3>Colonnes ({len(data_file.columns)})</h3>{_columns(data_file, lists)}")
        if data_file.columns
        else tag("p", muted("Aucune colonne décrite."))
    )
    return Html(
        f'<section class="file">{head}{about}{meta}<h3>Forme</h3>{_shape(data_file.shape)}'
        f"{columns}{_values(data_file, lists, parties)}</section>"
    )


# --- Une section par valeur de la colonne qui commande ---------------------------------------


def _values(data_file: DataFile, lists: dict[str, ValueList], parties: dict[str, str]) -> Html:
    """Pour chaque valeur de la colonne qui commande (dans l'ordre de sa liste) : la partie
    qui l'émet, sa description, et pour chaque colonne l'obligation, les valeurs et les clés
    permises et la note. Sans colonne qui commande, ou si sa liste est vide : rien."""
    control = next((c for c in data_file.columns if c.name == data_file.controlled_by), None)
    values = lists.get(control.list_key) if control is not None and control.list_key else None
    if control is None or values is None or not values.values:
        return Html("")
    rules = {r.value: r for r in data_file.rules}
    sections = [
        _value(data_file, control, v.value, v.description, rules.get(v.value), lists, parties)
        for v in values.values
    ]
    intro = tag(
        "p",
        esc(
            f"La colonne {control.name} commande les autres : pour chacune de ses valeurs, "
            "ce que chaque colonne doit contenir. Une case sans règle garde l'obligation par "
            "défaut de la colonne et tout ce que sa liste permet."
        ),
    )
    head = f"<h3>Règles par valeur de {esc(control.name)}</h3>{intro}"
    return Html(f'<div class="rules-head">{head}</div>{join(sections)}')


def _value(
    data_file: DataFile,
    control: Column,
    value: str,
    description: str,
    rule: Rule | None,
    lists: dict[str, ValueList],
    parties: dict[str, str],
) -> Html:
    cells = {c.column: c for c in rule.cells} if rule else {}
    rows = []
    for rank, column in enumerate(data_file.columns, start=1):
        cell = cells.get(column.name)
        obligation = cell.obligation if cell and cell.obligation else column.obligation
        by_default = not (cell and cell.obligation)
        empty = obligation == EMPTY
        found = lists.get(column.list_key) if column.list_key else None
        if column.name == control.name:
            allowed = mono(value)
        elif empty:
            allowed = NOTHING
        elif cell and cell.values:
            allowed = mono(", ".join(cell.values))
        elif found is not None:
            allowed = muted(f"Toutes ({found.name or found.key})")
        else:
            allowed = NOTHING
        pairs = column.multiple is not None and bool(column.multiple.pair)
        if not empty and cell and cell.keys:
            keys = mono(", ".join(cell.keys))
        elif not empty and pairs:
            keys = muted("Toutes")
        else:
            keys = NOTHING
        rows.append(
            (
                mono(str(rank)),
                esc(column.name),
                Html(esc(_obligation(obligation)) + (muted(" (par défaut)") if by_default else "")),
                allowed,
                keys,
                or_empty(cell.note if cell else ""),
            )
        )
    emitter = (
        esc(f"Émise par {parties.get(rule.emitter, rule.emitter)}")
        if rule and rule.emitter
        else muted("Émetteur non dit")
    )
    title = Html(
        mono(f"{control.name} = {value}") + (esc(f" — {description}") if description else "")
    )
    about = Html(emitter + (esc(f" · {rule.description}") if rule and rule.description else ""))
    headers = ("N°", "Colonne", "Obligation", "Valeurs permises", "Clés permises", "Note")
    return Html(
        f'<div class="value"><div class="value-head"><h4>{title}</h4><p>{about}</p></div>'
        f"{table(headers, rows, widths=(5, 18, 17, 22, 18, 20))}</div>"
    )


# --- Listes de valeurs et catalogues de clés -------------------------------------------------


def _users(spec: FilesSpec, list_key: str) -> list[str]:
    """Où une liste sert : « FICHIER_B · Code », « FICHIER_B · Attributs · CLE_A »."""
    out: list[str] = []
    for data_file in spec.files:
        label = data_file.name or data_file.key
        for column in data_file.columns:
            if column.list_key == list_key:
                out.append(f"{label} · {column.name}")
            if column.multiple is not None:
                out.extend(
                    f"{label} · {column.name} · {k.key}"
                    for k in column.multiple.keys
                    if k.list_key == list_key
                )
    return out


def _lists(spec: FilesSpec) -> Html:
    if not spec.lists:
        return Html("")
    parts = []
    for value_list in spec.lists:
        users = _users(spec, value_list.key)
        rows = [(mono(v.value), or_empty(v.description)) for v in value_list.values]
        parts.append(
            Html(
                f"<h3>{esc(value_list.name or value_list.key)} {muted(f'({value_list.key})')}</h3>"
                + (tag("p", esc(value_list.description)) if value_list.description else "")
                + (tag("p", muted("Rattachée à : " + ", ".join(users))) if users else "")
                + (
                    table(("Valeur", "Description"), rows, widths=(30, 70))
                    if rows
                    else tag("p", muted("Aucune valeur."))
                )
            )
        )
    return Html(f'<section class="lists"><h2>Listes de valeurs</h2>{join(parts)}</section>')


_CATALOG_HEADERS = ("Clé", "Type", "Format", "Liste de valeurs", "Description")


def _list_name(lists: dict[str, ValueList], key: str) -> str:
    found = lists.get(key)
    return (found.name or found.key) if found is not None else key


def _catalogs(spec: FilesSpec) -> Html:
    """Les clés de chaque colonne à paires clé-valeur, chacune avec le format de sa valeur."""
    lists = {v.key: v for v in spec.lists}
    parts = []
    for data_file in spec.files:
        for column in data_file.columns:
            multiple = column.multiple
            if multiple is None or not multiple.pair:
                continue
            rows = [
                (
                    mono(k.key),
                    esc(_type(k.type)),
                    or_empty(k.format, code=True),
                    or_empty(_list_name(lists, k.list_key)),
                    or_empty(k.description),
                )
                for k in multiple.keys
            ]
            label = f"{data_file.name or data_file.key} · {column.name}"
            summary = f"Paires CLÉ{multiple.pair}VALEUR séparées par {_quoted(multiple.separator)}."
            parts.append(
                Html(
                    f"<h3>{esc(label)}</h3>{tag('p', esc(summary))}"
                    + (
                        table(_CATALOG_HEADERS, rows, widths=(18, 14, 22, 18, 28))
                        if rows
                        else tag("p", muted("Aucune clé décrite."))
                    )
                )
            )
    if not parts:
        return Html("")
    return Html(f'<section class="catalogs"><h2>Catalogues de clés</h2>{join(parts)}</section>')
