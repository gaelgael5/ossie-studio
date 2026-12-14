"""Socle commun des parseurs de diagrammes `plantuml` et `mermaid` (ticket docflow
ee2949c2, epic « Parseurs et extracteurs »).

Gael : « des parseurs pour intégrer des diagrammes PlantUML et des diagrammes Mermaid
dans les repos Git ». Un diagramme n'est pas un objet structuré : il n'est pas converti
en JSON Schema. Comme un contrat GraphQL ou WSDL, raw en garde une **copie intégrale**
du texte ; le genre, le titre et les éléments nommés se relisent dans cette copie.

- **Copie** : un diagramme raw par diagramme du fichier (un fichier PlantUML peut en
  porter plusieurs blocs `@startuml … @enduml`), sous
  `raw/diagrams/<chemin dans le dépôt>/<n>.<puml|mmd>` (n à partir de 1). Le chemin
  de la copie dit d'où elle vient (fichier d'origine, rang du bloc, format) : la copie
  se suffit à elle-même, l'Explorateur et l'index des documents n'ont besoin de rien
  d'autre (`analyze_copy`).
- **Manifeste technique** (`manifest-<parseur>.yaml`, le format de `collect_core`) :
  checksum de chaque fichier d'origine, version du parseur, copies produites. La
  collecte suivante ne relit que les fichiers dont l'empreinte a changé (ou tous si la
  version du parseur a changé), et retire les copies d'un fichier disparu.
- **Compte rendu** : un diagramme mal formé (bloc sans fin, syntaxe Mermaid invalide)
  est signalé avec sa cause (erreur du fichier) mais reste copié — son texte reste
  lisible dans l'Explorateur ; tant qu'il est mal formé, chaque collecte le signale. Un
  `!include` PlantUML est un avertissement (`external_import`), jamais suivi.

Aucun rendu ici, et aucun appel réseau : le rendu Mermaid se fait dans le navigateur ;
le rendu PlantUML attend le lecteur interne retenu par l'étude 9b17aa42 (Gael : pas
de serveur de rendu, ni public ni auto-hébergé).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ossie_studio.parsers.base import (
    CIBLE_RAW,
    STATUT_ERREUR,
    STATUT_INCHANGE,
    STATUT_TRAITE,
    OutputAction,
    ParseNote,
    PluginContext,
    PluginError,
    PluginParam,
    PluginResult,
    decode_error_detail,
    matches_globs,
)

DIAGRAMS_DIR = "diagrams"
FORMAT_PLANTUML = "plantuml"
FORMAT_MERMAID = "mermaid"
DIAGRAM_FORMATS = (FORMAT_PLANTUML, FORMAT_MERMAID)
# Extension des copies, par format : la copie dit son format.
COPY_SUFFIX = {FORMAT_PLANTUML: ".puml", FORMAT_MERMAID: ".mmd"}
_FORMAT_OF_SUFFIX = {v: k for k, v in COPY_SUFFIX.items()}
_COPY_NAME = re.compile(r"^(?P<block>[1-9][0-9]*)(?P<suffix>\.puml|\.mmd)$")

# Genres de diagramme (codes stables, traduits par l'interface).
KIND_SEQUENCE = "sequence"
# Diagramme de classes et entité-relation : les deux genres que dessine le composant
# `<urban-class>` (ticket docflow 9cd9eff0, epic « Diagrammes de classes et de datasets »).
KIND_CLASS = "class"
KIND_ER = "er"
KIND_OTHER = "other"

# Codes des erreurs propres aux diagrammes (en plus de `syntax` et `unreadable`).
CAUSE_UNCLOSED = "diagram_unclosed"
CAUSE_EXTERNAL_IMPORT = "external_import"
CAUSE_SYNTAX = "syntax"


@dataclass(frozen=True)
class Participant:
    """Un participant d'un diagramme de séquence : son identifiant dans le texte
    (alias), son libellé et sa nature (`participant`, `actor`, `database`…)."""

    id: str
    label: str
    type: str = "participant"


@dataclass(frozen=True)
class Diagram:
    """Un diagramme lu dans un fichier : son texte intégral (tel qu'écrit, fins de
    ligne comprises), sa première ligne dans le fichier, son genre, son titre, ses
    éléments nommés (participants, classes, composants… selon le genre) et, pour une
    séquence, ses participants détaillés. `error` : (cause, précision) s'il est mal
    formé ; `imports` : les `!include` non suivis. `copied` faux : signalé sans être
    recopié — un bloc ` ```mermaid ` non fermé d'un Markdown, dont on ne sait pas où
    s'arrête le diagramme (ticket 945275bd)."""

    text: str
    line: int
    kind: str
    title: str = ""
    elements: tuple[str, ...] = ()
    participants: tuple[Participant, ...] = ()
    error: tuple[str, str] | None = None
    imports: tuple[str, ...] = ()
    copied: bool = True


@dataclass(frozen=True)
class DiagramFacts:
    """Ce que l'on sait d'une copie raw, d'après son seul chemin et son texte : le
    fichier d'origine dans le dépôt, le rang du diagramme dans ce fichier, le format,
    et ce que le parseur lit du texte. Partagé par l'Explorateur (`raw_facts`), l'index
    des documents et toute fonction qui liste les diagrammes collectés (import d'une
    séquence depuis raw, ticket 4ddec033)."""

    path: str  # chemin sous `raw/diagrams/`
    origin: str  # fichier d'origine dans le dépôt
    block: int
    format: str
    kind: str
    title: str = ""
    elements: tuple[str, ...] = ()
    participants: tuple[Participant, ...] = ()
    error: str = ""
    error_detail: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "origin": self.origin,
            "block": self.block,
            "format": self.format,
            "kind": self.kind,
            "title": self.title,
            "elements": list(self.elements),
            "participants": [
                {"id": p.id, "label": p.label, "type": p.type} for p in self.participants
            ],
            "error": self.error,
            "error_detail": self.error_detail,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DiagramFacts:
        return cls(
            path=str(data.get("path") or ""),
            origin=str(data.get("origin") or ""),
            block=int(data.get("block") or 1),
            format=str(data.get("format") or ""),
            kind=str(data.get("kind") or KIND_OTHER),
            title=str(data.get("title") or ""),
            elements=tuple(str(e) for e in data.get("elements") or ()),
            participants=tuple(
                Participant(str(p.get("id", "")), str(p.get("label", "")), str(p.get("type", "")))
                for p in data.get("participants") or ()
                if isinstance(p, dict)
            ),
            error=str(data.get("error") or ""),
            error_detail=str(data.get("error_detail") or ""),
        )


# --- Chemins des copies --------------------------------------------------------------------


def copy_path(origin: str, block: int, fmt: str) -> str:
    """Chemin (sous `raw/diagrams/`) de la copie du `block`-ième diagramme du fichier
    `origin` : `docs/archi/flux.puml/2.puml`."""
    return f"{origin}/{block}{COPY_SUFFIX[fmt]}"


def parse_copy_path(path: str) -> tuple[str, int, str] | None:
    """(fichier d'origine, rang, format) d'un chemin de copie sous `raw/diagrams/`,
    None si ce n'est pas le chemin d'une copie."""
    origin, sep, name = path.rpartition("/")
    found = _COPY_NAME.match(name)
    if not sep or not origin or found is None:
        return None
    return origin, int(found["block"]), _FORMAT_OF_SUFFIX[found["suffix"]]


def is_copy_path(path: str) -> bool:
    return parse_copy_path(path) is not None


# --- Outils de lecture partagés -----------------------------------------------------------


def dedup(names: list[str]) -> tuple[str, ...]:
    """Les noms, sans vide ni doublon, dans l'ordre d'apparition."""
    return tuple(dict.fromkeys(n.strip() for n in names if n and n.strip()))


def unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'`":
        return text[1:-1].strip()
    return text


def unbalanced(lines: list[str], open_char: str = "{", close_char: str = "}") -> str | None:
    """La précision d'une accolade non fermée (ou fermée sans être ouverte) dans
    ces lignes, guillemets ignorés ; None si tout est équilibré."""
    depth = 0
    opened: list[int] = []
    for number, line in enumerate(lines, start=1):
        bare = re.sub(r'"[^"]*"', "", line)
        for char in bare:
            if char == open_char:
                depth += 1
                opened.append(number)
            elif char == close_char:
                if depth == 0:
                    return f"line {number}: '{close_char}' without '{open_char}'"
                depth -= 1
                opened.pop()
    if depth:
        return f"line {opened[-1]}: '{open_char}' never closed"
    return None


# --- Le parseur commun ---------------------------------------------------------------------

# Lit un fichier : (chemin, texte) → ses diagrammes.
Reader = Callable[[str, str], list[Diagram]]


def analyze_copy(path: str, text: str) -> DiagramFacts | None:
    """Les faits d'une copie raw (`path` sous `raw/diagrams/`), relus dans son texte
    par le parseur de son format ; None si le chemin n'est pas celui d'une copie."""
    parsed = parse_copy_path(path)
    if parsed is None:
        return None
    origin, block, fmt = parsed
    # Import local : les deux formats importent ce module.
    if fmt == FORMAT_PLANTUML:
        from ossie_studio.parsers.plantuml import read_plantuml as read
    else:
        from ossie_studio.parsers.mermaid import read_mermaid as read
    found = read(origin, text)
    diagram = found[0] if found else Diagram(text=text, line=1, kind=KIND_OTHER)
    error, detail = diagram.error or ("", "")
    return DiagramFacts(
        path=path,
        origin=origin,
        block=block,
        format=fmt,
        kind=diagram.kind,
        title=diagram.title,
        elements=diagram.elements,
        participants=diagram.participants,
        error=error,
        error_detail=detail,
    )


@dataclass(frozen=True)
class FoundDiagram:
    """Un diagramme trouvé dans un dépôt, pour « Rechercher les diagrammes » (avant
    toute collecte, rien n'est écrit)."""

    path: str
    block: int
    line: int
    format: str
    kind: str
    title: str = ""
    elements: int = 0
    status: str = "supported"  # supported | invalid (mal formé)
    error: str = ""
    detail: str = ""


def inspect_diagrams(path: str, raw: bytes, fmt: str, read: Reader) -> list[FoundDiagram]:
    """Les diagrammes d'un fichier du dépôt déjà reconnu, sans rien écrire."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return [
            FoundDiagram(
                path, 1, 1, fmt, KIND_OTHER, status="invalid", error="unreadable",
                detail=decode_error_detail(exc),
            )
        ]  # fmt: skip
    out = []
    for block, diagram in enumerate(read(path, text), start=1):
        error, detail = diagram.error or ("", "")
        out.append(
            FoundDiagram(
                path=path,
                block=block,
                line=diagram.line,
                format=fmt,
                kind=diagram.kind,
                title=diagram.title,
                elements=len(diagram.elements),
                status="invalid" if error else "supported",
                error=error,
                detail=detail,
            )
        )
    return out


@dataclass
class _Counts:
    added: int = 0
    modified: int = 0
    deleted: int = 0


def _errors_of(source: str, diagrams: list[Diagram]) -> list[PluginError]:
    out = []
    for block, diagram in enumerate(diagrams, start=1):
        if diagram.error is None:
            continue
        cause, detail = diagram.error
        where = f"#{block}" if len(diagrams) > 1 else ""
        out.append(PluginError(source=source, cause=cause, detail=f"{where} {detail}".strip()))
    return out


def diagram_plugin_run(
    context: PluginContext,
    *,
    parser_id: str,
    version: str,
    fmt: str,
    claims: Callable[[str, bytes], bool],
    read: Reader,
    reread: Callable[[str], bool] | None = None,
) -> PluginResult:
    """Collecte incrémentale des diagrammes d'un format, sur le motif de
    `schema_plugin_run` (GraphQL, WSDL) : manifeste technique propre au parseur,
    checksum par fichier d'origine, version du parseur, copies écrites et retirées,
    statut et erreurs par fichier, avertissements. N'écrit rien : rend des actions.

    `reread` : fichiers dont les erreurs, quand ils n'ont pas changé, se relisent dans
    le fichier plutôt que dans leurs copies — un Markdown, dont un bloc non fermé n'a
    pas de copie (ticket 945275bd)."""
    # Import local : le socle des collectes importe les parseurs.
    from ossie_studio.sources.collect_core import (
        TechEntry,
        TechManifest,
        dump_tech_manifest,
        parse_tech_manifest,
        schema_index_name,
    )

    index_name = schema_index_name(parser_id)
    prev_text = context.raw.read_index(index_name)
    previous = parse_tech_manifest(prev_text) if prev_text else TechManifest()
    version_changed = previous.parsers.get(parser_id) != version
    manifest = TechManifest(parsers={parser_id: version})
    result = PluginResult()
    counts = _Counts()
    produced: set[str] = set()

    handled = [f for f in context.files if claims(f.path, context.contents[f.path])]
    for file in handled:
        old = previous.entries.get(file.path)
        unchanged = (
            old is not None
            and old.checksum == file.crc
            and old.parser == parser_id
            and not version_changed
            and not context.force
        )
        if unchanged and old is not None:
            manifest.entries[file.path] = old
            produced.update(old.destinations)
            result.unchanged += 1
            result.statuses[file.path] = STATUT_INCHANGE
            # Un diagramme mal formé le reste tant que son fichier ne change pas : la
            # collecte le signale encore, d'après sa copie (sans relire le dépôt).
            if reread is not None and reread(file.path):
                kept = [d for d in _read_content(read, file.path, context) if d.error]
            else:
                kept = [
                    Diagram(text="", line=1, kind=KIND_OTHER, error=(f.error, f.error_detail))
                    for dest in old.destinations
                    if (copy := context.raw.read_output(dest)) is not None
                    and (f := analyze_copy(dest.removeprefix(f"{DIAGRAMS_DIR}/"), copy)) is not None
                    and f.error
                ]
            if kept:
                result.errors.extend(_errors_of(file.path, kept))
                result.statuses[file.path] = STATUT_ERREUR
            continue
        result.read += 1
        try:
            text = context.contents[file.path].decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            result.errors.append(
                PluginError(source=file.path, cause="unreadable", detail=decode_error_detail(exc))
            )
            result.statuses[file.path] = STATUT_ERREUR
            continue
        diagrams = read(file.path, text)
        destinations = []
        for block, diagram in enumerate(diagrams, start=1):
            if not diagram.copied:
                continue
            dest = f"{DIAGRAMS_DIR}/{copy_path(file.path, block, fmt)}"
            destinations.append(dest)
            produced.add(dest)
            before = context.raw.read_output(dest)
            if before is None:
                counts.added += 1
            elif before != diagram.text:
                counts.modified += 1
            result.writes.append(OutputAction(path=dest, content=diagram.text))
            result.notes.extend(
                ParseNote(file.path, CAUSE_EXTERNAL_IMPORT, target) for target in diagram.imports
            )
        manifest.entries[file.path] = TechEntry(
            checksum=file.crc,
            destinations=destinations,
            branch=context.branch,
            parser=parser_id,
        )
        errors = _errors_of(file.path, diagrams)
        result.errors.extend(errors)
        result.statuses[file.path] = STATUT_ERREUR if errors else STATUT_TRAITE

    # Copies d'un fichier disparu (ou devenu illisible), et celles qu'un fichier relu ne
    # produit plus (un bloc retiré) : supprimées.
    for entry in previous.entries.values():
        for dest in entry.destinations:
            if dest not in produced and context.raw.read_output(dest) is not None:
                result.deletes.append(dest)
                counts.deleted += 1
    result.added, result.modified, result.deleted = counts.added, counts.modified, counts.deleted
    result.retained = len(handled)
    result.writes.append(OutputAction(path=index_name, content=dump_tech_manifest(manifest)))
    return result


def _read_content(read: Reader, path: str, context: PluginContext) -> list[Diagram]:
    try:
        text = context.contents[path].decode("utf-8-sig")
    except UnicodeDecodeError:
        return []
    return read(path, text)


class DiagramParser:
    """Ce que partagent les plugins `plantuml` et `mermaid` : identité, cible, motifs,
    et la collecte commune. Chaque format fournit `sniff` (le fichier est-il un
    diagramme de ce format ?) et `read_text` (ses diagrammes).

    `shared_patterns` : motifs (parmi `patterns`) dont les fichiers appartiennent à un
    autre parseur, qui les traite aussi — les Markdown, recopiés par `markdown`, dont
    `mermaid` lit les blocs (ticket 945275bd). Ils ne font pas de conflit de motifs."""

    id: str
    version: str
    label: str
    format: str
    cible = CIBLE_RAW
    patterns: tuple[str, ...] = ()
    shared_patterns: tuple[str, ...] = ()

    def sniff(self, path: str, content: bytes) -> bool:
        raise NotImplementedError

    def read_text(self, path: str, text: str) -> list[Diagram]:
        raise NotImplementedError

    def globs(self) -> list[str]:
        return list(self.patterns)

    def parameters(self) -> list[PluginParam]:
        return []

    def handles(self, path: str) -> bool:
        return matches_globs(self.globs(), path.lower())

    def claims(self, path: str, content: bytes) -> bool:
        return self.handles(path) and self.sniff(path, content)

    def reread(self, path: str) -> bool:
        """Erreurs d'un fichier inchangé relues dans le fichier (voir `diagram_plugin_run`)."""
        del path
        return False

    def run(self, context: PluginContext) -> PluginResult:
        return diagram_plugin_run(
            context,
            parser_id=self.id,
            version=self.version,
            fmt=self.format,
            claims=self.claims,
            read=self.read_text,
            reread=self.reread,
        )

    def inspect(self, path: str, raw: bytes) -> list[FoundDiagram]:
        """« Rechercher les diagrammes » : ceux du fichier, s'il est de ce format."""
        if not self.claims(path, raw):
            return []
        return inspect_diagrams(path, raw, self.format, self.read_text)
