"""La déclaration d'un import (module commun, enabler 4f32c8c6). Un import est
trois fichiers, dans le dossier d'imports que fixe sa cible (pour un référentiel,
`referentiels/<nom>/imports/`) :

    <slug>.yaml                   la déclaration : libellé, format (csv | json),
                                  réglages de lecture (séparateur, encodage,
                                  ligne d'en-tête, pour le CSV ; feuille du
                                  classeur ; correspondances colonne → propriété),
                                  stratégie de suppression, nom d'origine du
                                  fichier d'exemple, clé du contrat d'import lu
                                  (`contract`, formats d'API)
    <slug>.jslt                   le template JSLT
    <slug>.exemple.csv | .json    le fichier d'exemple (octets tels quels)

et, tenu par l'import lui-même, `<slug>.provenance.yaml` : les clés des éléments que
cet import a créés (voir `provenance`).

**Fusion seulement** (ticket 6d36073b, Gael : « je corrige ou remplace si l'élément
est différent, et j'ajoute si manquant ») : la suppression des éléments absents du
fichier est une **stratégie de suppression** choisie par import (`deletion`) :
`keep` (par défaut) n'en supprime aucun, `created` supprime ceux que cet import a
créés, `all` les supprime tous. L'ancien mode « remplacement » (`mode: replace`)
se lit comme `all`.
"""

from __future__ import annotations

import codecs
from dataclasses import dataclass, field
from typing import Any, Literal

import yaml

from ossie_studio.imports.errors import ImportsError
from ossie_studio.problems import Problem

# Stratégies de suppression des éléments absents du fichier (ticket 6d36073b).
KEEP = "keep"
CREATED = "created"
ALL = "all"
DELETIONS = (KEEP, CREATED, ALL)

ImportFormat = Literal["csv", "json", "xlsx"]
FORMATS: tuple[ImportFormat, ...] = ("csv", "json", "xlsx")
# Formats lus en lignes et colonnes : la coche « première ligne = en-tête » s'y applique.
TABULAR: tuple[ImportFormat, ...] = ("csv", "xlsx")


@dataclass(frozen=True)
class ImportDeclaration:
    slug: str
    label: str
    format: ImportFormat
    # Réglages de lecture du CSV (sans objet pour le JSON).
    separator: str = ","
    encoding: str = "utf-8"
    header: bool = True
    # Feuille d'un classeur Excel (ticket 6f6066e9) ; vide : la seule feuille, ou à choisir.
    sheet: str = ""
    # Correspondances colonne → propriété choisies à la main (ticket 47716786) ; seuls
    # les choix qui diffèrent de la correspondance par nom sont gardés, "" = colonne
    # ignorée. Lues par « Résoudre le template ».
    mapping: dict[str, str] = field(default_factory=dict)
    # Stratégie de suppression des éléments absents du fichier (ticket 6d36073b).
    deletion: str = KEEP
    # Le nom d'origine du fichier d'exemple déposé (bug 41550d7b) : le fichier est rangé
    # sous `example_name`, ce nom-ci est celui que la personne reconnaît. Vide : inconnu
    # (déposé avant la correction, ou pas de fichier d'exemple).
    example_file: str = ""
    # Le contrat d'import que l'import lit (ticket 7b164d3f) : la clé d'un contrat de
    # « Connecteurs Imports », menu Réglages (`imports/contracts.py`). Vide pour un import
    # de fichier ; les formats d'API (ticket cca4fc61) le remplissent. Il compte les
    # imports qui utilisent un contrat et refuse la suppression d'un contrat utilisé.
    contract: str = ""


@dataclass(frozen=True)
class Import:
    declaration: ImportDeclaration
    template: str
    example: bytes

    @property
    def slug(self) -> str:
        return self.declaration.slug


def example_name(slug: str, fmt: ImportFormat) -> str:
    return f"{slug}.exemple.{fmt}"


# Longueur gardée d'un nom de fichier d'origine.
_MAX_FILE_NAME = 200


def original_name(file_name: str | None) -> str:
    """Le nom d'origine d'un fichier déposé, sans chemin (le navigateur peut en
    envoyer un, à barres obliques ou inverses) ni caractère de contrôle."""
    name = (file_name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    return "" if name in (".", "..") else name[:_MAX_FILE_NAME]


def shown_example_name(decl: ImportDeclaration) -> str:
    """Le nom du fichier d'exemple tel que la page et le journal le montrent : son
    nom d'origine s'il est connu, son nom de rangement sinon."""
    return decl.example_file or example_name(decl.slug, decl.format)


def _known_encoding(name: str) -> bool:
    try:
        codecs.lookup(name)
    except LookupError:
        return False
    return True


def check_declaration(decl: ImportDeclaration) -> list[Problem]:
    problems: list[Problem] = []
    if not decl.label.strip():
        problems.append(Problem("label", "import_label_required"))
    if decl.format not in FORMATS:
        problems.append(Problem("format", "import_format_unsupported", str(decl.format)))
    if decl.format == "csv":
        if len(decl.separator) != 1:
            problems.append(Problem("separator", "import_separator_invalid"))
        if not _known_encoding(decl.encoding):
            problems.append(Problem("encoding", "import_encoding_unknown", decl.encoding))
    if decl.deletion not in DELETIONS:
        problems.append(Problem("deletion", "import_deletion_unknown", decl.deletion))
    return problems


def dump_declaration(decl: ImportDeclaration) -> str:
    return yaml.safe_dump(
        declaration_document(decl), sort_keys=False, allow_unicode=True, default_flow_style=False
    )


def declaration_document(decl: ImportDeclaration) -> dict[str, Any]:
    data: dict[str, Any] = {"label": decl.label.strip(), "format": decl.format}
    if decl.format == "csv":
        data.update({"separator": decl.separator, "encoding": decl.encoding, "header": decl.header})
    elif decl.format == "xlsx":
        data["header"] = decl.header
        if decl.sheet:
            data["sheet"] = decl.sheet
    if decl.mapping and decl.format in TABULAR:
        data["mapping"] = dict(decl.mapping)
    if decl.deletion != KEEP:
        data["deletion"] = decl.deletion
    if decl.example_file:
        data["example_file"] = decl.example_file
    if decl.contract:
        data["contract"] = decl.contract
    return data


def parse_declaration(slug: str, text: str) -> ImportDeclaration:
    """Lit une déclaration ; ImportsError « import_unreadable » si elle est
    illisible ou incomplète."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ImportsError("import_unreadable", slug=slug, detail=str(exc)) from None
    if not isinstance(data, dict) or data.get("format") not in FORMATS:
        raise ImportsError("import_unreadable", slug=slug)
    header = data.get("header", True)
    raw_mapping = data.get("mapping")
    mapping = (
        {str(k): "" if v is None else str(v) for k, v in raw_mapping.items()}
        if isinstance(raw_mapping, dict)
        else {}
    )
    return ImportDeclaration(
        slug=slug,
        label=str(data.get("label") or ""),
        format=data["format"],
        separator=str(data.get("separator", ",")),
        encoding=str(data.get("encoding", "utf-8")),
        header=header if isinstance(header, bool) else True,
        sheet=str(data.get("sheet") or ""),
        mapping=mapping,
        # Un import enregistré en remplacement garde son comportement (ticket 6d36073b).
        deletion=str(data.get("deletion") or (ALL if data.get("mode") == "replace" else KEEP)),
        example_file=str(data.get("example_file") or ""),
        contract=str(data.get("contract") or ""),
    )
