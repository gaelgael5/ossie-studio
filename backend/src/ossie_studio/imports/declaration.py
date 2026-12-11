"""La déclaration d'un import (module commun, enabler 4f32c8c6). Un import est
trois fichiers, dans le dossier d'imports que fixe sa cible (pour un référentiel,
`referentiels/<nom>/imports/`) :

    <slug>.yaml                   la déclaration : libellé, format (csv | json),
                                  réglages de lecture (séparateur, encodage,
                                  ligne d'en-tête, pour le CSV ; feuille du
                                  classeur ; correspondances colonne → propriété),
                                  stratégie de suppression, nom d'origine du
                                  fichier d'exemple, clé du contrat d'import lu
                                  (`contract`, formats d'API) ; pour le format
                                  « API REST » (`rest`, ticket cca4fc61) et
                                  « GraphQL » (`graphql`, ticket 28032759),
                                  l'opération, la requête, la référence du secret,
                                  les réglages non secrets de son authentification
                                  (`auth`, ticket 9f2bbf44 : nom et emplacement
                                  d'une clé d'API, adresse du jeton OAuth2…) et le
                                  réglage de pagination (ticket 1d19915c), qui
                                  porte le chemin des éléments (les
                                  enregistrements, même sans pagination)
    <slug>.jslt                  le template JSLT
    <slug>.exemple.csv | .json    le fichier d'exemple (octets tels quels) ; pour les
                                  formats d'API, la dernière réponse enregistrée

La déclaration d'un import d'un type de la cartographie porte aussi ses **identifiants
de dédoublonnage** (`dedup`, ticket 468a71e0) ; la clé est absente quand il n'y en a
aucun.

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
import re
from dataclasses import dataclass, field
from typing import Any, Literal

import yaml

from ossie_studio.imports.api_auth import parse_auth
from ossie_studio.imports.errors import ImportsError
from ossie_studio.imports.graphql_request import parse_graphql_request
from ossie_studio.imports.pagination import parse_pagination
from ossie_studio.imports.rest_request import RestRequestError, parse_request
from ossie_studio.problems import Problem

# Stratégies de suppression des éléments absents du fichier (ticket 6d36073b).
KEEP = "keep"
CREATED = "created"
ALL = "all"
DELETIONS = (KEEP, CREATED, ALL)

ImportFormat = Literal["csv", "json", "xlsx", "rest", "graphql"]
FORMATS: tuple[ImportFormat, ...] = ("csv", "json", "xlsx", "rest", "graphql")
# Formats lus en lignes et colonnes : la coche « première ligne = en-tête » s'y applique.
TABULAR: tuple[ImportFormat, ...] = ("csv", "xlsx")
# Format « API REST » (ticket cca4fc61) : le serveur appelle l'API décrite (requête JSON,
# secret) ; la réponse JSON passe par le template comme un fichier JSON.
REST: ImportFormat = "rest"
# Format « GraphQL » (ticket 28032759) : même principe, la requête est une requête GraphQL
# et ses variables ; le contenu de `data` passe par le template comme un fichier JSON.
GRAPHQL: ImportFormat = "graphql"
# Les formats d'API : un appel fait par le serveur remplace le fichier d'exemple.
API_FORMATS: tuple[ImportFormat, ...] = (REST, GRAPHQL)
# Extension du fichier d'exemple quand elle diffère du format : la dernière réponse
# d'une API est un fichier JSON.
_EXAMPLE_EXTENSIONS: dict[str, str] = {REST: "json", GRAPHQL: "json"}
# Longueur gardée d'une opération (`GET /pays/{code}`).
_MAX_OPERATION = 500
# Slug d'un secret (`secretstore.service.SLUG_PATTERN`, sans dépendre de la base).
_SECRET_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


@dataclass(frozen=True)
class DedupIdentifier:
    """Un identifiant de dédoublonnage (ticket 468a71e0) : un nom, et les champs dont
    les valeurs, toutes égales, désignent le même élément."""

    name: str
    fields: tuple[str, ...]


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
    # Format « API REST » (ticket cca4fc61) : l'opération choisie dans le contrat
    # (`GET /pays`), la requête JSON (`rest_request`, forme d'urban-http) et la
    # **référence** du secret (son slug, jamais sa valeur). Vides pour un fichier.
    # Format « GraphQL » (ticket 28032759) : le champ racine de `Query` choisi (`pays`),
    # la requête (`graphql_request` : adresse, requête GraphQL, variables) et le secret.
    operation: str = ""
    request: dict[str, Any] | None = None
    secret: str = ""
    # Formats d'API : le réglage de pagination (ticket 1d19915c, `pagination`), à côté de
    # la requête ; None : « Aucune », un appel, une réponse. Il porte le chemin des
    # éléments (`items`), qui désigne les enregistrements même sans pagination
    # (`{mode: none, items: …}`) : une déclaration d'avant se lit telle quelle.
    pagination: dict[str, Any] | None = None
    # Formats d'API : les réglages **non secrets** de l'authentification (ticket 9f2bbf44,
    # `api_auth`) : nom et emplacement d'une clé d'API ; adresse du jeton, portée,
    # audience et envoi de l'identifiant d'un client OAuth2. Jamais une valeur secrète.
    # None : aucun réglage (jeton Bearer, Basic, sans secret).
    auth: dict[str, Any] | None = None
    # Identifiants de dédoublonnage (ticket 468a71e0, Gael : « ajouter un identifiant de
    # dédoublonnage, puis choisir les champs. on peut en ajouter plusieurs ») : réglés
    # **par import** (décision de Gael : deux imports du même type peuvent venir de
    # sources différentes), donc rangés ici. Seule la cible de la cartographie les lit.
    # Les champs permis dépendent du type : la route les contrôle à l'enregistrement,
    # pas `check_declaration`, que la règle de publication applique sans connaître le type.
    dedup: tuple[DedupIdentifier, ...] = ()


@dataclass(frozen=True)
class Import:
    declaration: ImportDeclaration
    template: str
    example: bytes

    @property
    def slug(self) -> str:
        return self.declaration.slug


def example_name(slug: str, fmt: ImportFormat) -> str:
    return f"{slug}.exemple.{_EXAMPLE_EXTENSIONS.get(fmt, fmt)}"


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


def valid_separator(separator: str) -> bool:
    """Un seul caractère, ni guillemet ni fin de ligne (ticket 42aaef3a) : ce que
    le module `csv` accepte comme délimiteur. Un guillemet ou un saut de ligne passait
    le contrôle « un caractère », puis toute lecture du fichier répondait 500."""
    return len(separator) == 1 and separator not in ('"', "\r", "\n")


def check_declaration(decl: ImportDeclaration) -> list[Problem]:
    problems: list[Problem] = []
    if not decl.label.strip():
        problems.append(Problem("label", "import_label_required"))
    if decl.format not in FORMATS:
        problems.append(Problem("format", "import_format_unsupported", str(decl.format)))
    if decl.format == "csv":
        if not valid_separator(decl.separator):
            problems.append(Problem("separator", "import_separator_invalid"))
        if not _known_encoding(decl.encoding):
            problems.append(Problem("encoding", "import_encoding_unknown", decl.encoding))
    if decl.deletion not in DELETIONS:
        problems.append(Problem("deletion", "import_deletion_unknown", decl.deletion))
    if decl.format in API_FORMATS:
        problems.extend(_api_problems(decl))
    return problems


def _api_problems(decl: ImportDeclaration) -> list[Problem]:
    problems: list[Problem] = []
    if decl.request is not None:
        try:
            if decl.format == GRAPHQL:
                parse_graphql_request(decl.request)
            else:
                parse_request(decl.request)
        except RestRequestError as exc:
            problems.append(Problem("request", exc.code, exc.field))
    try:
        parse_pagination(decl.pagination, decl.format)
    except RestRequestError as exc:
        problems.append(Problem("pagination", exc.code, exc.field))
    if decl.secret and not _SECRET_SLUG.fullmatch(decl.secret):
        problems.append(Problem("secret", "import_rest_secret_invalid", decl.secret))
    try:
        parse_auth(decl.auth)
    except RestRequestError as exc:
        problems.append(Problem("auth", exc.code, exc.field))
    if len(decl.operation) > _MAX_OPERATION:
        problems.append(Problem("operation", "import_rest_operation_invalid"))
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
    if decl.format in API_FORMATS:
        if decl.operation:
            data["operation"] = decl.operation
        if decl.secret:
            data["secret"] = decl.secret
        if decl.auth is not None:
            data["auth"] = decl.auth
        if decl.request is not None:
            data["request"] = decl.request
        if decl.pagination is not None:
            data["pagination"] = decl.pagination
    # Écrite seulement s'il y en a : sans identifiant, la déclaration reste la même à
    # l'octet près (ticket 468a71e0), celle d'un référentiel comprise.
    if decl.dedup:
        data["dedup"] = [{"name": i.name, "fields": list(i.fields)} for i in decl.dedup]
    return data


def parse_dedup(raw: Any) -> tuple[DedupIdentifier, ...]:
    """Les identifiants lus dans une déclaration. Une entrée mal formée (fichier écrit à
    la main) est ignorée plutôt que de rendre l'import illisible : un identifiant de
    moins ne fait qu'un contrôle de moins, alors qu'une déclaration illisible bloque
    l'essai, l'import et la publication."""
    if not isinstance(raw, list):
        return ()
    out: list[DedupIdentifier] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        name, fields = entry.get("name"), entry.get("fields")
        if not isinstance(name, str) or not name.strip() or not isinstance(fields, list):
            continue
        kept = tuple(dict.fromkeys(f for f in fields if isinstance(f, str) and f))
        if kept:
            out.append(DedupIdentifier(name.strip(), kept))
    return tuple(out)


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
    request = data.get("request")
    pagination = data.get("pagination")
    auth = data.get("auth")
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
        operation=str(data.get("operation") or ""),
        request=request if isinstance(request, dict) else None,
        secret=str(data.get("secret") or ""),
        pagination=pagination if isinstance(pagination, dict) else None,
        auth=auth if isinstance(auth, dict) else None,
        dedup=parse_dedup(data.get("dedup")),
    )
