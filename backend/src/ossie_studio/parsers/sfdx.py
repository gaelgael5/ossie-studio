"""Parseur `sfdx` : les objets Salesforce d'un dépôt Git au **format source SFDX**
(ticket ebc1ff75), écrits dans `raw/` au format commun des objets Salesforce
(Conventions des schémas Salesforce, docflow ossie-studio, Documentation).

Ce qu'il lit, sous les dossiers de paquets du projet :

- `objects/<Objet>/<Objet>.object-meta.xml` : l'objet ;
- `objects/<Objet>/fields/*.field-meta.xml` : ses champs ;
- `objects/<Objet>/recordTypes/*.recordType-meta.xml` : ses record types ;
- `globalValueSets/*.globalValueSet-meta.xml` : les jeux de valeurs globaux que ses
  picklists nomment.

Les dossiers de paquets viennent de `sfdx-project.json` (`packageDirectories`, il
peut y en avoir plusieurs) ; sans ce fichier, tout dossier `objects/` du dépôt est lu.
Un même objet réparti sur plusieurs dossiers de paquets donne **un** schéma.

**Un objet = plusieurs fichiers.** Chaque fichier a son entrée (et son checksum) dans
le manifeste technique, avec l'objet pour destination : modifier, ajouter ou retirer
un seul fichier retransforme l'objet entier, et lui seul. Un jeu de valeurs global n'a
pas de destination ; quand il change, les objets qui le nomment sont retransformés.

**Objet standard = objet partiel.** Le dépôt ne porte d'un objet standard que ce qui
lui a été ajouté : le schéma est marqué `x-sf-partial: true`, sans inventer le reste.

Ce parseur ne fait que lire des fichiers : il n'exécute aucun outil Salesforce et
n'appelle aucune org. Le format métadonnées historique (`objects/<Objet>.object`)
est reconnu et signalé « non pris en charge », sans erreur.
"""

from __future__ import annotations

import json
import posixpath
from dataclasses import dataclass, field
from typing import Any

from ossie_studio.parsers.base import (
    CIBLE_RAW,
    STATUT_ERREUR,
    STATUT_TRAITE,
    ParsedObject,
    ParseNote,
    ParserError,
    PluginContext,
    PluginError,
    PluginParam,
    PluginResult,
    matches_globs,
)
from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.parsers.salesforce_format import (
    FAMILY_CUSTOM,
    FORMAT_VERSION,
    build_schema,
    classify_family,
)
from ossie_studio.parsers.salesforce_metadata import (
    MetadataError,
    object_from_metadata,
    parse_metadata_xml,
)

SFDX_PARSER_ID = "sfdx"
# La version porte celle du format commun : un format qui change retransforme tout.
SFDX_PARSER_VERSION = f"1.0-format{FORMAT_VERSION}"

PROJECT_FILE = "sfdx-project.json"
_OBJECT_SUFFIX = ".object-meta.xml"
_FIELD_SUFFIX = ".field-meta.xml"
_RECORD_TYPE_SUFFIX = ".recordType-meta.xml"
_VALUE_SET_SUFFIX = ".globalValueSet-meta.xml"
_LEGACY_SUFFIX = ".object"

_GLOBS = [
    f"**/*{_OBJECT_SUFFIX}",
    f"**/*{_FIELD_SUFFIX}",
    f"**/*{_RECORD_TYPE_SUFFIX}",
    f"**/*{_VALUE_SET_SUFFIX}",
    f"**/{PROJECT_FILE}",
    # Format métadonnées historique : lu seulement pour être signalé.
    f"**/*{_LEGACY_SUFFIX}",
]

# Causes du compte rendu (codes stables, traduits par l'interface).
XML_INVALID = "xml_invalid"
VALUE_SET_MISSING = "global_value_set_missing"
VALUE_SET_UNREADABLE = "global_value_set_unreadable"
DUPLICATE = "sfdx_duplicate"
PROJECT_INVALID = "sfdx_project_invalid"
LEGACY_FORMAT = "sfdx_metadata_format"

KIND_OBJECT = "object"
KIND_FIELD = "field"
KIND_RECORD_TYPE = "record_type"
KIND_VALUE_SET = "value_set"
KIND_LEGACY = "legacy"


@dataclass(frozen=True)
class Part:
    """Ce qu'un fichier du dépôt apporte : à quel objet (ou jeu de valeurs), sous
    quel nom."""

    kind: str
    owner: str  # nom d'API de l'objet ; nom du jeu pour un jeu de valeurs global
    name: str = ""  # nom du champ ou du record type


def classify(path: str) -> Part | None:
    """Reconnaît un fichier de métadonnées d'objet à sa place dans l'arbre SFDX.
    None : ce n'en est pas un."""
    parts = path.split("/")
    leaf = parts[-1]
    if leaf.endswith(_VALUE_SET_SUFFIX):
        if len(parts) >= 2 and parts[-2] == "globalValueSets":
            return Part(KIND_VALUE_SET, leaf.removesuffix(_VALUE_SET_SUFFIX))
        return None
    if leaf.endswith(_LEGACY_SUFFIX):
        if len(parts) >= 2 and parts[-2] == "objects":
            return Part(KIND_LEGACY, leaf.removesuffix(_LEGACY_SUFFIX))
        return None
    if leaf.endswith(_OBJECT_SUFFIX):
        # `objects/<Objet>/<Objet>.object-meta.xml` : le dossier nomme l'objet.
        if len(parts) >= 3 and parts[-3] == "objects":
            return Part(KIND_OBJECT, parts[-2])
        return None
    for suffix, folder, kind in (
        (_FIELD_SUFFIX, "fields", KIND_FIELD),
        (_RECORD_TYPE_SUFFIX, "recordTypes", KIND_RECORD_TYPE),
    ):
        if leaf.endswith(suffix):
            if len(parts) >= 4 and parts[-2] == folder and parts[-4] == "objects":
                return Part(kind, parts[-3], leaf.removesuffix(suffix))
            return None
    return None


class SfdxError(ParserError):
    """Un objet (ou un jeu de valeurs) qui ne se lit pas. `source` : le fichier en
    cause, celui que le compte rendu nomme."""

    def __init__(self, code: str, detail: str, source: str) -> None:
        super().__init__(code, detail)
        self.source = source


@dataclass
class _ObjectFiles:
    """Les fichiers d'un objet, tous dossiers de paquets confondus. Une liste par
    composant : deux fichiers pour le même composant sont un doublon."""

    meta: list[str] = field(default_factory=list)
    fields: dict[str, list[str]] = field(default_factory=dict)
    record_types: dict[str, list[str]] = field(default_factory=dict)

    def paths(self) -> list[str]:
        found = list(self.meta)
        for group in (self.fields, self.record_types):
            for paths in group.values():
                found.extend(paths)
        return sorted(found)


def _package_dirs(
    contents: dict[str, bytes],
) -> tuple[list[str] | None, list[PluginError], list[str]]:
    """Les dossiers de paquets déclarés par les `sfdx-project.json` du dépôt (chemins
    relatifs à la racine de la source ; `""` : la racine). None : aucun fichier de
    projet exploitable, tout dossier `objects/` est lu. Rend aussi les fichiers de
    projet illisibles (signalés) et ceux qui ont été lus."""
    found: list[str] = []
    errors: list[PluginError] = []
    read: list[str] = []
    for path in sorted(contents):
        if posixpath.basename(path) != PROJECT_FILE:
            continue
        root = posixpath.dirname(path)
        try:
            data = json.loads(contents[path].decode("utf-8-sig"))
            entries = data["packageDirectories"]
            dirs = [str(entry["path"]) for entry in entries]
        except (UnicodeDecodeError, ValueError, KeyError, TypeError) as exc:
            errors.append(PluginError(source=path, cause=PROJECT_INVALID, detail=_short(exc)))
            continue
        read.append(path)
        for entry in dirs:
            target = posixpath.normpath(posixpath.join(root, entry.replace("\\", "/")))
            if target == "." or target == "":
                found.append("")
            elif not target.startswith(".."):
                found.append(target.strip("/"))
    if not read or not found:
        return None, errors, read
    return sorted(set(found)), errors, read


def _short(exc: Exception) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text if len(text) <= 200 else f"{text[:197]}…"


def _within(path: str, dirs: list[str] | None) -> bool:
    if dirs is None:
        return True
    return any(d == "" or path.startswith(f"{d}/") for d in dirs)


class SfdxRepo:
    """Les métadonnées d'objets d'un dépôt, rangées par objet. Construit une fois par
    collecte, sur **tous** les fichiers du dépôt que le parseur reçoit : un objet se
    lit toujours en entier, quels que soient les fichiers qui ont changé."""

    def __init__(self, contents: dict[str, bytes]) -> None:
        self.contents = contents
        self.package_dirs, self.project_errors, self.project_files = _package_dirs(contents)
        self.objects: dict[str, _ObjectFiles] = {}
        self.value_sets: dict[str, list[str]] = {}
        self.legacy: list[str] = []
        self.parts: dict[str, Part] = {}
        for path in sorted(contents):
            part = classify(path)
            if part is None:
                continue
            if part.kind == KIND_LEGACY:
                self.legacy.append(path)
                continue
            if not _within(path, self.package_dirs):
                continue
            self.parts[path] = part
            if part.kind == KIND_VALUE_SET:
                self.value_sets.setdefault(part.owner, []).append(path)
                continue
            files = self.objects.setdefault(part.owner, _ObjectFiles())
            if part.kind == KIND_OBJECT:
                files.meta.append(path)
            elif part.kind == KIND_FIELD:
                files.fields.setdefault(part.name, []).append(path)
            else:
                files.record_types.setdefault(part.name, []).append(path)
        self._built: dict[str, ParsedObject | SfdxError] = {}
        self._sets: dict[str, dict[str, Any] | SfdxError] = {}
        self._uses: dict[str, set[str]] | None = None

    # --- Lecture ------------------------------------------------------------------------

    def handles(self, path: str) -> bool:
        return path in self.parts

    def _read(self, path: str) -> dict[str, Any]:
        try:
            return parse_metadata_xml(self.contents[path])[1]
        except MetadataError as exc:
            raise SfdxError(exc.code, exc.detail, path) from None

    @staticmethod
    def _single(paths: list[str]) -> str:
        if len(paths) > 1:
            raise SfdxError(DUPLICATE, paths[0], paths[1])
        return paths[0]

    def value_set(self, name: str) -> dict[str, Any]:
        """Le contenu d'un jeu de valeurs global. Lève SfdxError (fichier mal formé,
        ou présent deux fois)."""
        if name not in self._sets:
            try:
                self._sets[name] = self._read(self._single(self.value_sets[name]))
            except SfdxError as exc:
                self._sets[name] = exc
        found = self._sets[name]
        if isinstance(found, SfdxError):
            raise found
        return found

    def uses(self) -> dict[str, set[str]]:
        """Objet → noms des jeux de valeurs globaux que ses picklists nomment. Seuls
        les champs qui en parlent sont lus ; un champ illisible est ignoré ici (il
        sera signalé à la transformation de son objet)."""
        if self._uses is None:
            self._uses = {}
            for name, files in self.objects.items():
                for paths in files.fields.values():
                    for path in paths:
                        if b"valueSetName" not in self.contents[path]:
                            continue
                        try:
                            wanted = _value_set_name(self._read(path))
                        except SfdxError:
                            continue
                        if wanted:
                            self._uses.setdefault(name, set()).add(wanted)
        return self._uses

    def build(self, name: str) -> ParsedObject:
        """Le schéma d'un objet, lu en entier (une fois par collecte). Lève
        SfdxError, qui nomme le fichier en cause."""
        if name not in self._built:
            try:
                self._built[name] = self._build(name)
            except SfdxError as exc:
                self._built[name] = exc
        found = self._built[name]
        if isinstance(found, SfdxError):
            raise found
        return found

    def _build(self, name: str) -> ParsedObject:
        files = self.objects[name]
        meta_path = self._single(files.meta) if files.meta else ""
        object_meta = self._read(meta_path) if meta_path else None
        fields: dict[str, dict[str, Any]] = {}
        field_paths: dict[str, str] = {}
        wanted_sets: dict[str, dict[str, Any]] = {}
        for key in sorted(files.fields):
            path = self._single(files.fields[key])
            fields[key] = self._read(path)
            field_paths[key] = path
            wanted = _value_set_name(fields[key])
            if not wanted:
                continue
            if wanted not in self.value_sets:
                raise SfdxError(VALUE_SET_MISSING, wanted, path)
            try:
                wanted_sets[wanted] = self.value_set(wanted)
            except SfdxError as exc:
                # Le jeu est signalé pour lui-même ; l'objet, lui, nomme le champ qui
                # en dépend et le fichier du jeu.
                raise SfdxError(VALUE_SET_UNREADABLE, exc.source, path) from None
        record_types = {
            key: self._read(self._single(files.record_types[key]))
            for key in sorted(files.record_types)
        }
        try:
            obj = object_from_metadata(
                name,
                object_meta=object_meta,
                fields=fields,
                record_types=record_types,
                global_value_sets=wanted_sets,
                partial=is_partial(name, has_object_file=bool(meta_path)),
            )
        except MetadataError as exc:
            blamed = meta_path or next(iter(field_paths.values()), files.paths()[0])
            raise SfdxError(exc.code, exc.detail, blamed) from None
        return ParsedObject(key=name, sources=files.paths(), schema=dump_schema(build_schema(obj)))

    # --- Ce qui doit être relu sans avoir changé soi-même -----------------------------

    def stale_sources(self, previous: dict[str, str]) -> set[str]:
        """Fichiers à retransformer bien que leur contenu n'ait pas changé, d'après le
        manifeste technique de la collecte précédente (`previous` : fichier →
        checksum) :

        - les fichiers d'un objet dont un fichier a **disparu** (champ supprimé) ;
        - les fichiers des objets qui nomment un jeu de valeurs global ajouté,
          modifié ou supprimé.
        """
        from ossie_studio.sources.collect_core import checksum

        touched: set[str] = set()
        changed_sets: set[str] = set()
        for path in previous:
            if path in self.parts:
                continue
            part = classify(path)
            if part is None:
                continue
            if part.kind == KIND_VALUE_SET:
                changed_sets.add(part.owner)
            elif part.owner in self.objects:
                touched.add(part.owner)
        for name, paths in self.value_sets.items():
            if any(previous.get(p) != checksum(self.contents[p]) for p in paths):
                changed_sets.add(name)
        if changed_sets:
            for name, wanted in self.uses().items():
                if wanted & changed_sets:
                    touched.add(name)
        return {path for name in touched for path in self.objects[name].paths()}


def _value_set_name(meta: dict[str, Any]) -> str:
    value_set = meta.get("valueSet")
    if not isinstance(value_set, dict):
        return ""
    name = value_set.get("valueSetName")
    return name.strip() if isinstance(name, str) else ""


def is_partial(name: str, *, has_object_file: bool) -> bool:
    """Le dépôt ne porte-t-il qu'une partie de l'objet ? Oui pour un objet standard
    ou technique (le dépôt n'en a que les ajouts), et pour un objet personnalisé
    dont le fichier d'objet n'est pas dans le dépôt (objet d'un autre paquet)."""
    return classify_family(name) != FAMILY_CUSTOM or not has_object_file


class _RepoParser:
    """Le contrat `Parser` du moteur incrémental, pour **un** dépôt. Le moteur lui
    passe les fichiers d'un groupe ; l'objet, lui, se lit toujours en entier."""

    id = SFDX_PARSER_ID
    version = SFDX_PARSER_VERSION

    def __init__(self, repo: SfdxRepo) -> None:
        self.repo = repo

    def handles(self, path: str) -> bool:
        return self.repo.handles(path)

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        objects: dict[str, ParsedObject] = {}
        for path in sorted(files):
            part = self.repo.parts.get(path)
            if part is None:
                continue
            if part.kind == KIND_VALUE_SET:
                # Un jeu de valeurs ne produit rien seul : il est vérifié, c'est tout.
                self.repo.value_set(part.owner)
            elif part.owner not in objects:
                objects[part.owner] = self.repo.build(part.owner)
        return [objects[name] for name in sorted(objects)]


def _legacy_notes(paths: list[str]) -> list[ParseNote]:
    """Un avertissement par dossier `objects/` au format métadonnées historique."""
    by_dir: dict[str, list[str]] = {}
    for path in paths:
        by_dir.setdefault(posixpath.dirname(path), []).append(path)
    return [
        ParseNote(
            source=sorted(found)[0],
            cause=LEGACY_FORMAT,
            detail=f"{folder}/ : {len(found)} fichier(s) *{_LEGACY_SUFFIX}",
        )
        for folder, found in sorted(by_dir.items())
    ]


class SfdxParser:
    """Plugin `sfdx` d'une source Git."""

    id = SFDX_PARSER_ID
    cible = CIBLE_RAW
    label = "Objets Salesforce (dépôt SFDX)"
    version = SFDX_PARSER_VERSION

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        repo = SfdxRepo(context.contents)
        result = schema_plugin_run(
            context,
            _RepoParser(repo),
            stale=lambda previous: repo.stale_sources(
                {source: entry.checksum for source, entry in previous.entries.items()}
            ),
        )
        # Le moteur signale chaque fichier d'un groupe en échec. Un objet a des
        # dizaines de fichiers : le compte rendu n'en garde qu'une ligne par objet,
        # sur le fichier en cause.
        result.errors = [e for e in result.errors if self._blamed(repo, e)]
        for error in repo.project_errors:
            result.errors.append(error)
            result.statuses[error.source] = STATUT_ERREUR
        for path in repo.project_files:
            result.statuses[path] = STATUT_TRAITE
        result.notes.extend(_legacy_notes(repo.legacy))
        return result

    @staticmethod
    def _blamed(repo: SfdxRepo, error: PluginError) -> bool:
        """Cette ligne d'erreur est-elle celle à garder pour son objet ? Oui pour le
        fichier en cause ; à défaut (schéma refusé par le validateur), pour le
        premier fichier de l'objet."""
        part = repo.parts.get(error.source)
        if part is None or part.kind == KIND_VALUE_SET:
            return True
        try:
            repo.build(part.owner)
        except SfdxError as exc:
            return exc.source == error.source
        files = repo.objects[part.owner]
        return error.source == (files.meta[0] if files.meta else files.paths()[0])

    # Contrat `Parser`, hors collecte (outils, tests) : `files` est le dépôt entier.

    def handles(self, path: str) -> bool:
        part = classify(path)
        return part is not None and part.kind != KIND_LEGACY and matches_globs(_GLOBS, path)

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        repo = SfdxRepo(files)
        return _RepoParser(repo).parse({path: files[path] for path in repo.parts})
