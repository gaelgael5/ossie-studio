"""Le nom sous lequel la page Publier montre un fichier (ticket 7027bd01, epic « Publication
compréhensible »).

Raison : un chemin de fichier parle à qui connaît le dépôt ; les autres reconnaissent leur
fiche à son nom. Chaque fichier reçoit un **nom**, un **genre** (que l'écran traduit) et,
pour un objet de la cartographie, le **titre de son type** (« Application »).

Tout vient de l'index : aucun fichier n'est lu. Quatre cas :
- **un document** : son nom, tel que l'index l'a extrait ;
- **un fichier qui n'est pas un document du registre** mais dont l'index garde le nom (un
  contrat, un répertoire de la documentation, un préréglage de nommage) : ce nom ;
- **un fichier rattaché à un élément** (les valeurs d'un référentiel, une version de contrat,
  l'extension d'un type…) : le nom de cet élément. Son genre et son chemin le distinguent ;
- **rien de tout cela**, un fichier illisible ou un élément sans nom : pas de nom, l'écran
  montre le chemin. L'index nomme un tel document par son identité (la clé, le slug) : ce
  repli est reconnu (`_WRITTEN`) et n'est pas donné pour un nom.

Un fichier absent de la vue de la personne (supprimé dans son brouillon) prend le nom qu'il a
dans la version publiée.

Les primitives des agents ne passent pas par ici : leurs réponses ne changent pas.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import asyncpg
import yaml

from ossie_studio.cartographie.diagram import GRAPHIC_SUFFIX, MODEL_SUFFIX, MODELS_DIR
from ossie_studio.cartographie.model import CARTO_DIR, OBJECT_SUFFIX, OBJECTS_DIR, TYPES_DIR
from ossie_studio.cartographie.object_links import LINKS_DIR
from ossie_studio.contrats import format as contrats
from ossie_studio.contrats.indexed import MANIFEST_FACT
from ossie_studio.doc_index.state import DELETED, FileState, ValidationState
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.documentation.indexed import FACT as DOCUMENTATION_FACT
from ossie_studio.domains import documents as domains
from ossie_studio.sources.naming_presets import PRESET_TEXT_FACT


@dataclass(frozen=True)
class FileLabel:
    """`name` : None quand le fichier n'a pas de nom connu (l'écran montre son chemin).
    `kind` : le type de document, ou le genre d'un fichier rattaché ; None s'il est inconnu.
    `type_name` : le titre du type d'un objet de la cartographie."""

    name: str | None = None
    kind: str | None = None
    type_name: str | None = None

    def payload(self) -> dict[str, str | None]:
        return {"name": self.name, "kind": self.kind, "type_name": self.type_name}


# --- Les fichiers rattachés à un élément --------------------------------------------------


@dataclass(frozen=True)
class Part:
    """Un fichier que le registre ne nomme pas lui-même : son genre, et les fichiers qui
    peuvent porter le nom de son élément, parfois lui (le premier qui en a un l'emporte)."""

    kind: str
    owners: tuple[str, ...]


_TYPE = f"{TYPES_DIR}/{{0}}.schema.yaml"
_REFERENTIEL = "referentiels/{0}/modele.schema.yaml"
_ASSET = "sources/{0}/assets/{1}"

# Motif du chemin → genre, et chemins de l'élément (les groupes du motif, dans l'ordre).
_PARTS: tuple[tuple[re.Pattern[str], str, tuple[str, ...]], ...] = tuple(
    (re.compile(pattern), kind, owners)
    for pattern, kind, owners in (
        (rf"{TYPES_DIR}/([^/]+)\.extend\.yaml", "carto_type_extend", (_TYPE,)),
        (rf"{CARTO_DIR}/imports/([^/]+)/.+", "carto_import", (_TYPE,)),
        (
            rf"{LINKS_DIR}/([^/]+)/([^/]+){re.escape(OBJECT_SUFFIX)}",
            "carto_liens",
            (f"{OBJECTS_DIR}/{{0}}/{{1}}{OBJECT_SUFFIX}",),
        ),
        (
            rf"{MODELS_DIR}/([^/]+){re.escape(GRAPHIC_SUFFIX)}",
            "carto_graphique",
            (f"{MODELS_DIR}/{{0}}{MODEL_SUFFIX}",),
        ),
        # Le nom d'une séquence vit dans son annexe, pas dans son diagramme.
        (
            rf"({CARTO_DIR}/sequences/[^/]+)\.mmd",
            "sequence",
            ("{0}.extend.yaml",),
        ),
        (rf"({CARTO_DIR}/sequences/[^/]+\.extend\.yaml)", "sequence_annexe", ("{0}",)),
        (r"referentiels/([^/]+)/valeurs\.json", "referentiel_valeurs", (_REFERENTIEL,)),
        (r"referentiels/([^/]+)/modele\.extend\.yaml", "referentiel_extend", (_REFERENTIEL,)),
        (r"referentiels/([^/]+)/imports/.+", "referentiel_import", (_REFERENTIEL,)),
        (
            r"sources/([^/]+)/assets/(.+)\.extend\.yaml",
            "schema_asset_extend",
            tuple(f"{_ASSET}{suffix}" for suffix in (".schema.yaml", ".schema.json", ".json")),
        ),
        (r"(sources/[^/]+\.naming\.yaml)", "prereglage_nommage", ("{0}",)),
        (r"(documentation/.+/repertoire\.yaml)", "documentation_repertoire", ("{0}",)),
        # L'annexe d'une copie de raw : le titre est celui du Markdown qu'elle accompagne.
        (r"(documentation/.+)\.extend\.yaml", "documentation_annexe", ("{0}.md",)),
    )
)

# La nature d'un fichier de contrat (l'avant-dernière partie de son nom) → son genre.
_CONTRACT_KINDS = {
    contrats.VERSION_SUFFIX: "contrat_version",
    contrats.ORIGINAL_SUFFIX: "contrat_version",
    contrats.FILES_NATURE: "contrat_version",
    contrats.MESSAGES_NATURE: "contrat_version",
    contrats.SCHEMA_SUFFIX: "contrat_schema",
    contrats.DOCUMENT_NATURE: "contrat_document",
    contrats.ATTACHMENT_NATURE: "contrat_piece_jointe",
}


def _contract_part(path: str) -> Part | None:
    found = contrats.split_contract_file(path)
    if found is None:
        return None
    manifest = contrats.manifest_path(*found)
    if path == manifest:
        return Part("contrat", (manifest,))
    kind = _CONTRACT_KINDS.get(path.split(".")[-2])
    return Part(kind, (manifest,)) if kind else None


def _domain_part(path: str) -> Part | None:
    """L'extension ou la mise en page d'un dataset, la mise en page d'un domaine."""
    folder, _, name = path.partition("/")
    file = domains.parse_file_name(name) if folder == domains.DOMAINS_DIR else None
    if file is None or file.kind in (domains.DOMAIN_KIND, *_DATASET_FILES):
        return None
    base = f"{domains.DOMAINS_DIR}/{file.domain}"
    # Un diagramme ajouté au domaine porte un nom qui n'est pas celui d'un dataset.
    if file.kind == domains.DIAGRAM_KIND or name.count(".") == 2:
        return Part("domaine_diagramme", (f"{base}.{domains.DOMAIN_KIND}.yaml",))
    dataset = name.split(".")[1]
    kind = "dataset_extend" if file.kind == domains.EXTEND_KIND else "domaine_diagramme"
    return Part(kind, tuple(f"{base}.{dataset}.{suffix}.yaml" for suffix in _DATASET_FILES))


_DATASET_FILES = (domains.DATASET_KIND, domains.VIRTUAL_KIND)


def part_of(path: str) -> Part | None:
    """L'élément auquel ce fichier est rattaché ; None pour un fichier qui a son propre
    nom, ou que rien ne reconnaît."""
    for pattern, kind, owners in _PARTS:
        match = pattern.fullmatch(path)
        if match is not None:
            return Part(kind, tuple(owner.format(*match.groups()) for owner in owners))
    return _contract_part(path) or _domain_part(path)


def _type_file(path: str) -> str | None:
    """Le fichier du type d'un objet de la cartographie, d'après le chemin de l'objet."""
    parts = path.split("/")
    if len(parts) != 4 or f"{parts[0]}/{parts[1]}" != OBJECTS_DIR:
        return None
    return _TYPE.format(parts[2])


# --- Lire les noms dans l'index -----------------------------------------------------------

# Où l'index garde le nom écrit dans le fichier. Lu seulement quand le nom d'un document est
# aussi son identité : l'élément s'appelle vraiment ainsi (un référentiel « pays » de slug
# `pays`), ou l'index l'a nommé par défaut (fichier illisible, nom absent). Une étape qui
# tombe sur un texte (`carto_text`…) le lit en YAML. Un type absent d'ici n'est nommé que par
# un nom différent de son identité. Une définition et un thème lisibles mais sans nom gardent
# leur identifiant, comme dans leurs propres écrans : l'index ne dit pas que le nom manque.
_WRITTEN: dict[str, tuple[str, ...]] = {
    "carto_objet": ("fields", "nom"),
    "carto_type": ("fields", "title"),
    "carto_modele": ("carto_text", "nom"),
    "processus": ("process", "name"),
    "decision": ("decision", "name"),
    "sequence": ("sequence_text", "nom"),
    "definition": ("fields", "readable"),
    "referentiel_modele": ("referentiel_model", "model", "title"),
    "source": ("source_manifest", "label"),
    "domaine": ("domain_file", "doc", "label"),
    "documentation": ("documentation", "title"),
    "theme": ("theme", "label"),
    "theme_document": ("theme", "title"),
    **dict.fromkeys(
        (
            "tag",
            "classification",
            "certification",
            "regle_tag",
            "regle_classification",
            "profil_relation",
        ),
        ("governance_text", "label"),
    ),
}
# Le nom d'un dataset EST son identité.
_NAMED_BY_IDENTITY = frozenset({"dataset"})


def _mapping(text: str) -> Any:
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return None


def _line_value(line: str | None) -> str | None:
    """La valeur d'une ligne `clé: valeur`, écrite en YAML ; None si ce n'est pas un texte."""
    read = _mapping(line) if line else None
    value = next(iter(read.values()), None) if isinstance(read, Mapping) else None
    return value if isinstance(value, str) else None


def _is_written(document_type: str, content: Mapping[str, Any]) -> bool:
    value: Any = content
    for step in _WRITTEN.get(document_type, ("",)):
        value = _mapping(value) if isinstance(value, str) else value
        value = value.get(step) if isinstance(value, Mapping) else None
    return bool(value)


@dataclass(frozen=True)
class _Row:
    kind: str | None
    name: str | None


def _json(raw: object) -> Any:
    return json.loads(raw) if isinstance(raw, str) else raw


async def _rows(conn: asyncpg.Connection, key: ViewKey, paths: list[str]) -> dict[str, _Row]:
    """Les fichiers de la vue `key` parmi `paths` : leur type de document et leur nom."""
    rows = await conn.fetch(
        """
        SELECT f.path, f.content_id,
            c.documents -> 0 ->> 'document_type' AS document_type,
            c.documents -> 0 ->> 'name' AS name,
            c.documents -> 0 -> 'identity' AS identity,
            -- Les fichiers sans document : la seule ligne du nom, sans rapporter le reste.
            substring(c.facts ->> $5 FROM '(?n)^nom:.*$') AS contract_name,
            substring(c.facts ->> $6 FROM '(?n)^label:.*$') AS preset_name,
            c.facts #>> ARRAY[$7, 'title'] AS documentation_title
        FROM doc_index_view v
        JOIN doc_index_file f ON f.view_id = v.id
        JOIN doc_index_content c ON c.id = f.content_id
        WHERE v.space_id = $1 AND v.branch_id = $2 AND v.user_id IS NOT DISTINCT FROM $3
          AND f.path = ANY($4::text[])
        """,
        key.space_id,
        key.branch_id,
        key.user_id,
        paths,
        MANIFEST_FACT,
        PRESET_TEXT_FACT,
        DOCUMENTATION_FACT,
    )
    out: dict[str, _Row] = {}
    doubtful: dict[int, str] = {}
    for r in rows:
        document_type, name = r["document_type"], r["name"]
        if document_type is None:
            name = (
                _line_value(r["contract_name"])
                or _line_value(r["preset_name"])
                or r["documentation_title"]
            )
        elif name and document_type not in _NAMED_BY_IDENTITY:
            if name in (_json(r["identity"]) or {}).values():
                doubtful[r["content_id"]] = r["path"]
        out[r["path"]] = _Row(document_type, name or None)
    if doubtful:
        contents = await conn.fetch(
            "SELECT id, documents -> 0 -> 'fields' AS fields, facts FROM doc_index_content "
            "WHERE id = ANY($1::bigint[])",
            list(doubtful),
        )
        for r in contents:
            path = doubtful[r["id"]]
            kind = out[path].kind or ""
            facts = _json(r["facts"]) or {}
            if not _is_written(kind, {**facts, "fields": _json(r["fields"])}):
                out[path] = _Row(kind, None)
    return out


async def file_labels(
    conn: asyncpg.Connection, key: ViewKey, paths: Iterable[str]
) -> dict[str, FileLabel]:
    """Le nom, le genre et le type de chaque fichier de `paths`, lus en une fois dans la vue
    de la personne, puis dans la version publiée pour ceux qui n'y sont pas (supprimés)."""
    asked = list(dict.fromkeys(paths))
    parts = {path: part for path in asked if (part := part_of(path)) is not None}
    types = {path: file for path in asked if (file := _type_file(path)) is not None}
    wanted = {*asked, *types.values()}
    for part in parts.values():
        wanted.update(part.owners)
    if not wanted:
        return {}
    rows = await _rows(conn, key, sorted(wanted))
    missing = sorted(wanted - rows.keys())
    if missing and key.user_id is not None:
        rows.update(await _rows(conn, key.published, missing))

    def name_of(files: Iterable[str]) -> str | None:
        return next((row.name for f in files if (row := rows.get(f)) and row.name), None)

    out: dict[str, FileLabel] = {}
    for path in asked:
        attached, row = parts.get(path), rows.get(path)
        if attached is not None:
            out[path] = FileLabel(name_of(attached.owners), attached.kind)
        elif row is not None:
            type_name = name_of([types[path]]) if path in types else None
            out[path] = FileLabel(row.name, row.kind, type_name)
        else:
            out[path] = FileLabel()
    return out


# --- L'état de validation, avec les noms --------------------------------------------------


async def labelled_state(
    conn: asyncpg.Connection, state: ValidationState, filter_name: str, text: str, limit: int
) -> dict[str, Any]:
    """L'état de validation que lit la page Publier : celui des agents (`payload`), où chaque
    fichier porte son libellé, et où la recherche trouve aussi un fichier par ce libellé (le
    contrat d'une version, le nom d'un élément supprimé). Seuls les fichiers rendus, ou dont
    le nom peut répondre à la recherche, sont nommés."""
    named: frozenset[str] = frozenset()
    if text:
        unsure = [f.path for f in state.files if f.matches(filter_name) and _named_elsewhere(f)]
        needle = text.lower()
        labels = await file_labels(conn, state.key, unsure)
        named = frozenset(p for p, label in labels.items() if needle in (label.name or "").lower())
    out = state.payload(filter_name, text, limit, named)
    shown = await file_labels(conn, state.key, [f["path"] for f in out["files"]])
    for file in out["files"]:
        file["label"] = shown[file["path"]].payload()
    return out


def _named_elsewhere(file: FileState) -> bool:
    """Le nom affiché ne vient pas du fichier lui-même : la recherche ordinaire
    (`FileState.found`) ne le connaît pas."""
    return file.status == DELETED or part_of(file.path) is not None
