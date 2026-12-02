"""Format d'un diagramme de séquence de la cartographie (enabler 587af259, epic
« Cartographie — diagrammes de séquence »). Aligné sur le format d'une décision DMN
(`decision.py`) : clé propre, un répertoire par type de document, rattachement écrit dans
le document, import possible non rattaché.

Une séquence = **un couple de fichiers** rangé dans `cartographie/sequences/` :

- `<clé en minuscules>.mmd` : le diagramme en **Mermaid pur** (`sequenceDiagram`), au
  format du contrat du composant `urban-sequence` (`formats.diagramme`). Il ne contient
  rien de propre à Ossie et reste lisible par n'importe quel outil Mermaid. Ossie l'écrit
  tel quel et **ne l'analyse pas** (décision de Gael : pas de parseur Mermaid dans Ossie) ;
  il vérifie seulement qu'il s'agit d'un `sequenceDiagram`.
- `<clé en minuscules>.extend.yaml` : son **annexe** (`formats.annexe`), facultative.
  Ce qui est propre à Ossie y vit sous des clés de l'hôte, que le composant conserve sans
  les lire :
  - à la racine : `nom` (le nom de la séquence) et `detaille`, l'objet Interaction qu'elle
    détaille (`<type>/<CLÉ>`, comme les extrémités d'une relation) ;
  - sous `items.<alias d'un participant>` : `objet`, l'objet de la cartographie qu'il
    représente ;
  - sous `items.<id d'un message>` : `flux`, la relation Flux qu'il porte ; de là on
    navigue vers le contrat et l'opération.

Contrôles à la lecture (avec l'item en cause) : diagramme qui n'est pas un
`sequenceDiagram`, annexe illisible ou d'une version inconnue, objet détaillé inexistant
ou dont le type ne se détaille pas en séquence, objet ou relation Flux cités inexistants,
`flux` qui ne désigne pas une relation Flux, `flux` ailleurs que sur un message, `objet`
sur un message, une note ou un bloc. Les types d'objets admis comme participants ne sont
**pas restreints** (Gael, 2 décembre 2026 : « on laisse ouvert »). Qu'un alias ou un id
de l'annexe existe bien dans le Mermaid demande le parseur du paquet `urban-sequence` :
ce contrôle viendra avec lui.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.model import CARTO_DIR, SEQUENCE, is_valid_key
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.repo_files import DiskFiles, RepoFiles
from ossie_studio.roundtrip import dump_yaml, write_document

SEQUENCES_DIR = f"{CARTO_DIR}/sequences"
SEQUENCE_SUFFIX = ".mmd"
ANNEX_SUFFIX = ".extend.yaml"
ANNEX_VERSION = 1
# Les clés de l'annexe propres à Ossie.
NAME_KEY = "nom"
DETAIL_KEY = "detaille"
OBJECT_KEY = "objet"
FLOW_KEY = "flux"
ITEMS_KEY = "items"
FLOW = "Flow"
# Identifiants du contrat d'urban-sequence : `m-` message, `n-` note, `b-` bloc, suivis de
# 4 à 8 caractères base36 ; un participant a pour identifiant son alias Mermaid.
_MESSAGE_ID = re.compile(r"^m-[0-9a-z]{4,8}$")
_ITEM_ID = re.compile(r"^[mnb]-[0-9a-z]{4,8}$")
_HEADER = re.compile(r"^sequenceDiagram\b")


def sequence_path(key: str) -> str:
    return f"{SEQUENCES_DIR}/{key.lower()}{SEQUENCE_SUFFIX}"


def annex_path(key: str) -> str:
    return f"{SEQUENCES_DIR}/{key.lower()}{ANNEX_SUFFIX}"


def is_sequence_diagram(text: str) -> bool:
    """Le texte est-il un `sequenceDiagram` Mermaid ? Seul l'en-tête est regardé : lignes
    vides, commentaires `%%` (directives comprises) et bloc d'en-tête `---` sautés."""
    lines = iter(text.splitlines())
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("%%"):
            continue
        if line == "---":  # en-tête YAML de Mermaid, jusqu'au `---` suivant
            for inner in lines:
                if inner.strip() == "---":
                    break
            continue
        return bool(_HEADER.match(line))
    return False


# --- Lecture ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Link:
    """Un item du diagramme relié à la cartographie par l'annexe."""

    item: str  # alias d'un participant ou id d'un message
    kind: str  # objet | flux
    ref: str  # tel qu'écrit : `type/CLÉ` (ou la clé seule)


@dataclass
class Sequence:
    """Ce qu'Ossie lit d'une séquence : le Mermaid tel quel et ce que dit l'annexe."""

    mermaid: str
    annex: dict[str, Any]
    links: list[Link] = field(default_factory=list)

    @property
    def name(self) -> str:
        return _text(self.annex.get(NAME_KEY))

    @property
    def detail_of(self) -> str | None:
        """L'objet détaillé, tel qu'écrit dans l'annexe (None : non rattachée)."""
        return _text(self.annex.get(DETAIL_KEY)) or None

    def detail_in(self, space: Cartographie) -> str | None:
        """L'objet détaillé (`type/CLÉ`), trouvé dans la cartographie."""
        return space.resolve(self.detail_of)

    @property
    def participants_linked(self) -> int:
        return len([lk for lk in self.links if lk.kind == OBJECT_KEY])

    @property
    def messages_linked(self) -> int:
        return len([lk for lk in self.links if lk.kind == FLOW_KEY])


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def parse_annex(text: str | None) -> dict[str, Any]:
    """L'annexe d'une séquence (vide si absente). Lève CartographieError
    « sequence_annex_unreadable » (YAML illisible, ou qui n'a pas la forme du contrat)."""
    if text is None or not text.strip():
        return {}
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise CartographieError("sequence_annex_unreadable", detail=str(exc)) from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise CartographieError("sequence_annex_unreadable", detail="racine")
    items = data.get(ITEMS_KEY)
    if items is not None and not (
        isinstance(items, dict) and all(isinstance(v, dict) for v in items.values())
    ):
        raise CartographieError("sequence_annex_unreadable", detail=ITEMS_KEY)
    return data


def parse_sequence(mermaid: str, annex_text: str | None) -> Sequence:
    """Lit une séquence. Lève CartographieError « sequence_not_mermaid » ou
    « sequence_annex_unreadable »."""
    if not is_sequence_diagram(mermaid):
        raise CartographieError("sequence_not_mermaid")
    annex = parse_annex(annex_text)
    links: list[Link] = []
    for item, entry in (annex.get(ITEMS_KEY) or {}).items():
        for kind in (OBJECT_KEY, FLOW_KEY):
            ref = _text(entry.get(kind))
            if ref:
                links.append(Link(str(item), kind, ref))
    return Sequence(mermaid, annex, links)


def check_sequence(sequence: Sequence, path: str, space: Cartographie) -> list[Problem]:
    """Les contrôles d'une séquence contre la cartographie de la branche."""
    problems: list[Problem] = []

    def add(code: str, detail: str = "", where: str = "") -> None:
        problems.append(Problem(path, code, detail, field=where))

    version = sequence.annex.get("version")
    if version is not None and version != ANNEX_VERSION:
        add("sequence_annex_version_unknown", str(version), "version")
    if sequence.detail_of is not None:
        target = sequence.detail_in(space)
        if target is None:
            add("sequence_detail_unknown", sequence.detail_of, DETAIL_KEY)
        elif space.details(target) != SEQUENCE:
            add("sequence_detail_not_sequence", sequence.detail_of, DETAIL_KEY)
    for link in sequence.links:
        target = space.resolve(link.ref)
        if link.kind == OBJECT_KEY:
            if _ITEM_ID.match(link.item):
                add("sequence_object_not_on_participant", link.ref, link.item)
            elif target is None:
                add("sequence_object_unknown", link.ref, link.item)
            continue
        if not _MESSAGE_ID.match(link.item):
            add("sequence_flow_not_on_message", link.ref, link.item)
        elif target is None:
            add("sequence_flow_unknown", link.ref, link.item)
        elif space.archimate(target) != FLOW:
            add("sequence_flow_not_flow", link.ref, link.item)
    return problems


@dataclass
class SequenceRead:
    key: str
    path: str
    sequence: Sequence | None
    problems: list[Problem]


def _read_texts(root: Path, key: str) -> tuple[str, str | None]:
    mermaid = (root / sequence_path(key)).read_text(encoding="utf-8")
    annex_file = root / annex_path(key)
    annex = annex_file.read_text(encoding="utf-8") if annex_file.is_file() else None
    return mermaid, annex


def list_sequences(root: Path) -> list[str]:
    """Les clés des séquences de la branche (d'après le nom du fichier Mermaid)."""
    return sequence_keys(DiskFiles(root))


def sequence_keys(files: RepoFiles) -> list[str]:
    """`list_sequences`, lu par `files` (la copie de travail ou l'index des documents)."""
    return sorted(
        rel.rsplit("/", 1)[-1][: -len(SEQUENCE_SUFFIX)].upper()
        for rel in files.files_in(SEQUENCES_DIR, SEQUENCE_SUFFIX, recursive=False)
    )


def sequence_summary(mermaid: str, annex_text: str | None) -> dict[str, Any]:
    """Ce que la liste des séquences montre d'un couple de fichiers : lisible ou non, et
    pour une séquence lisible son nom, l'objet qu'elle détaille et ce qui est relié à la
    cartographie."""
    try:
        sequence = parse_sequence(mermaid, annex_text)
    except CartographieError:
        return {"readable": False}
    return {
        "readable": True,
        "name": sequence.name,
        "detail_of": sequence.detail_of,
        "participants_linked": sequence.participants_linked,
        "messages_linked": sequence.messages_linked,
    }


def read_sequence(root: Path, key: str, space: Cartographie | None = None) -> SequenceRead:
    """Lit une séquence avec ses contrôles. Refus nommé « sequence_not_found »."""
    path = sequence_path(key)
    if not is_valid_key(key) or not (root / path).is_file():
        raise CartographieError("sequence_not_found", status=404, key=key)
    try:
        mermaid, annex = _read_texts(root, key)
    except UnicodeDecodeError as exc:
        return SequenceRead(key, path, None, [Problem(path, "sequence_unreadable", str(exc))])
    try:
        sequence = parse_sequence(mermaid, annex)
    except CartographieError as exc:
        detail = str(exc.detail.get("detail", ""))
        where = annex_path(key) if exc.code == "sequence_annex_unreadable" else path
        return SequenceRead(key, path, None, [Problem(where, exc.code, detail)])
    space = space if space is not None else read_cartographie(root)
    return SequenceRead(key, path, sequence, sorted(set(check_sequence(sequence, path, space))))


def referenced_objects(sequence: Sequence, space: Cartographie) -> list[dict[str, Any]]:
    """Les objets et relations que la séquence cite, **noms à jour** (`type/CLÉ`)."""
    out: dict[str, dict[str, Any]] = {}
    refs = [sequence.detail_of, *(lk.ref for lk in sequence.links)]
    for ref in refs:
        found = space.find(ref)
        if found is None or found[1].ref in out:
            continue
        obj = found[1]
        out[obj.ref] = {"ref": obj.ref, "cle": obj.key, "nom": obj.name, "type": obj.type}
    return list(out.values())


def sequences_detailing(root: Path, ref: str) -> list[str]:
    """Les séquences qui détaillent un objet (`type/CLÉ`)."""
    space = read_cartographie(root)
    wanted = space.resolve(ref) or ref
    out = []
    for key in list_sequences(root):
        try:
            if parse_sequence(*_read_texts(root, key)).detail_in(space) == wanted:
                out.append(key)
        except (CartographieError, UnicodeDecodeError):
            continue
    return out


# --- Écriture -----------------------------------------------------------------------------


def new_sequence_mermaid() -> str:
    """Le diagramme d'une séquence neuve : un `sequenceDiagram` vide."""
    return "sequenceDiagram\n"


def new_annex(name: str, detail_of: str | None = None) -> dict[str, Any]:
    """L'annexe d'une séquence neuve : la version du contrat, le nom, le rattachement."""
    annex: dict[str, Any] = {"version": ANNEX_VERSION, NAME_KEY: name}
    if detail_of:
        annex[DETAIL_KEY] = detail_of
    return annex


def with_detail(annex: dict[str, Any], detail_of: str | None) -> dict[str, Any]:
    """La même annexe, rattachée à `detail_of` (None : rattachement retiré)."""
    out = {k: v for k, v in annex.items() if k != DETAIL_KEY}
    if detail_of:
        out[DETAIL_KEY] = detail_of
    return out


def with_name(annex: dict[str, Any], name: str) -> dict[str, Any]:
    """La même annexe, avec le nom donné."""
    return {**annex, NAME_KEY: name}


def save_sequence(
    root: Path,
    key: str,
    mermaid: str,
    annex: dict[str, Any] | None,
    *,
    create: bool,
) -> None:
    """Écrit une séquence (création, import ou enregistrement de l'éditeur) : le Mermaid
    tel quel ; l'annexe réécrite sur le texte existant (seules les lignes qui changent
    bougent), ou gardée telle quelle si `annex` est None. Refus nommés (rien n'est écrit) :
    clé invalide, séquence déjà présente ou absente, diagramme qui n'est pas un
    `sequenceDiagram`, annexe illisible, référence vers un objet inexistant ou qui ne
    convient pas."""
    if not is_valid_key(key):
        raise CartographieError("sequence_key_invalid", key=key)
    path = sequence_path(key)
    exists = (root / path).exists()
    if create and exists:
        raise CartographieError("sequence_exists", status=409, key=key)
    if not create and not exists:
        raise CartographieError("sequence_not_found", status=404, key=key)
    annex_file = root / annex_path(key)
    if annex is None:
        current = annex_file.read_text(encoding="utf-8") if annex_file.is_file() else None
        sequence = parse_sequence(mermaid, current)
    else:
        sequence = parse_sequence(mermaid, dump_yaml(annex))
    problems = check_sequence(sequence, path, read_cartographie(root))
    if problems:
        raise CartographieError("sequence_invalid", problems=problems, key=key)
    (root / SEQUENCES_DIR).mkdir(parents=True, exist_ok=True)
    (root / path).write_text(mermaid, encoding="utf-8")
    if annex is not None:
        write_document(annex_file, annex, dump_yaml)


def read_annex(root: Path, key: str) -> dict[str, Any]:
    """L'annexe d'une séquence existante (vide si absente)."""
    file = root / annex_path(key)
    return parse_annex(file.read_text(encoding="utf-8") if file.is_file() else None)


def delete_sequence(root: Path, key: str) -> None:
    """Supprime une séquence (le Mermaid et son annexe) ; jamais les objets cités."""
    path = root / sequence_path(key)
    if not is_valid_key(key) or not path.is_file():
        raise CartographieError("sequence_not_found", status=404, key=key)
    path.unlink()
    (root / annex_path(key)).unlink(missing_ok=True)
