"""Format d'un diagramme de séquence de la cartographie (enabler 587af259, epic
« Cartographie — diagrammes de séquence »). Aligné sur le format d'une décision DMN
(`decision.py`) : clé propre, un répertoire par type de document, rattachement écrit dans
le document, import possible non rattaché.

Une séquence = **un couple de fichiers** rangé dans `cartographie/sequences/` :

- `<clé en minuscules>.mmd` : le diagramme en **Mermaid pur** (`sequenceDiagram`), au
  format du contrat du composant `urban-sequence` (`formats.diagramme`). Il ne contient
  rien de propre à Ossie et reste lisible par n'importe quel outil Mermaid. Ossie l'écrit
  tel quel et le lit avec **le parseur du paquet `urban-sequence`** (`urban_sequence.parse`,
  le même modèle que `getModel()` du composant) : pas de parseur Mermaid dans Ossie
  (décision de Gael).
- `<clé en minuscules>.extend.yaml` : son **annexe** (`formats.annexe`), facultative.
  Ce qui est propre à Ossie y vit sous des clés de l'hôte, que le composant conserve sans
  les lire :
  - à la racine : `nom` (le nom de la séquence), `detaille`, l'objet Interaction qu'elle
    détaille (`<type>/<CLÉ>`, comme les extrémités d'une relation), et `origine` pour une
    séquence importée depuis raw (`source` et `chemin` de la copie sous `raw/diagrams/`,
    ticket 4ddec033) : une information, la séquence est une copie indépendante ;
  - sous `items.<alias d'un participant>` : `objet`, l'objet de la cartographie qu'il
    représente ;
  - sous `items.<id d'un message>` : `flux`, la relation Flux qu'il porte ; de là on
    navigue vers le contrat et l'opération.

Contrôles à la lecture (avec l'item en cause) : diagramme qui n'est pas un
`sequenceDiagram` ou qui ne se lit pas (ligne donnée par le parseur), annexe illisible ou
d'une version inconnue, objet détaillé inexistant ou dont le type ne se détaille pas en
séquence, objet ou relation Flux cités inexistants, `flux` qui ne désigne pas une relation
Flux, `flux` ailleurs que sur un message, `objet` ailleurs que sur un participant. Une
entrée d'annexe dont l'item n'existe plus dans le diagramme est gardée et signalée sans
bloquer (`sequence_item_orphan`, l'avertissement ORPHAN_ITEM du composant). Les types
d'objets admis comme participants ne sont **pas restreints** (Gael, 2 décembre 2026 :
« on laisse ouvert »).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import urban_sequence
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
# L'origine d'une séquence importée depuis raw (ticket 4ddec033) : la source et le chemin
# de la copie sous `raw/diagrams/`. À titre d'information : rien ne suit le diagramme.
ORIGIN_KEY = "origine"
ORIGIN_SOURCE = "source"
ORIGIN_PATH = "chemin"
OBJECT_KEY = "objet"
FLOW_KEY = "flux"
ITEMS_KEY = "items"
FLOW = "Flow"
# Ce qui se signale sans bloquer l'écriture ni la publication : une entrée d'annexe
# orpheline (le composant la garde, ORPHAN_ITEM).
SEQUENCE_WARNINGS = frozenset({"sequence_item_orphan"})
# Ce que montre l'aperçu d'une séquence dans la liste, au plus.
PREVIEW_PARTICIPANTS = 8
PREVIEW_MESSAGES = 12


def sequence_path(key: str) -> str:
    return f"{SEQUENCES_DIR}/{key.lower()}{SEQUENCE_SUFFIX}"


def annex_path(key: str) -> str:
    return f"{SEQUENCES_DIR}/{key.lower()}{ANNEX_SUFFIX}"


def read_model(mermaid: str, annex: dict[str, Any] | None = None) -> dict[str, Any]:
    """Le modèle du diagramme (`{autonumber, participants, items}`, comme `getModel()` du
    composant), lu par le parseur du paquet `urban-sequence`. Lève CartographieError
    « sequence_not_mermaid » (pas un `sequenceDiagram`) ou « sequence_unreadable » (avec
    la ligne en cause)."""
    try:
        model: dict[str, Any] = urban_sequence.parse(mermaid, annex)
    except urban_sequence.UrbanSequenceError as exc:
        if exc.code == "NOT_SEQUENCE":
            raise CartographieError("sequence_not_mermaid", detail=exc.message) from None
        where = f"ligne {exc.line} : " if exc.line else ""
        raise CartographieError("sequence_unreadable", detail=f"{where}{exc.message}") from None
    return model


def is_sequence_diagram(text: str) -> bool:
    """Le texte est-il un `sequenceDiagram` Mermaid lisible par le composant ?"""
    try:
        read_model(text)
    except CartographieError:
        return False
    return True


# --- Lecture ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Link:
    """Un item du diagramme relié à la cartographie par l'annexe."""

    item: str  # alias d'un participant ou id d'un message
    kind: str  # objet | flux
    ref: str  # tel qu'écrit : `type/CLÉ` (ou la clé seule)


@dataclass
class Sequence:
    """Ce qu'Ossie lit d'une séquence : le Mermaid tel quel, son modèle (parseur du
    composant) et ce que dit l'annexe."""

    mermaid: str
    annex: dict[str, Any]
    links: list[Link] = field(default_factory=list)
    model: dict[str, Any] = field(default_factory=dict)

    @property
    def participant_ids(self) -> set[str]:
        return {str(p["id"]) for p in self.model.get("participants", [])}

    def item_ids(self, kind: str | None = None) -> set[str]:
        return {
            str(i["id"])
            for i in self.model.get("items", [])
            if kind is None or i.get("kind") == kind
        }

    @property
    def participants_count(self) -> int:
        return len(self.model.get("participants", []))

    @property
    def messages_count(self) -> int:
        return len(self.item_ids("message"))

    def preview(self) -> dict[str, Any]:
        """L'aperçu de la liste : les premiers participants et messages du modèle."""
        participants = self.model.get("participants", [])
        messages = [i for i in self.model.get("items", []) if i.get("kind") == "message"]
        return {
            "participants": [
                {"id": p["id"], "label": p.get("label") or p["id"], "type": p.get("type")}
                for p in participants[:PREVIEW_PARTICIPANTS]
            ],
            "messages": [
                {"from": m["from"], "to": m["to"], "arrow": m.get("arrow")}
                for m in messages[:PREVIEW_MESSAGES]
            ],
            "more": len(participants) > PREVIEW_PARTICIPANTS or len(messages) > PREVIEW_MESSAGES,
        }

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
    def origin(self) -> dict[str, str] | None:
        """D'où vient une séquence importée depuis raw (`{source, path}`) ; None sinon,
        ou si l'annexe ne dit pas les deux."""
        value = self.annex.get(ORIGIN_KEY)
        if not isinstance(value, dict):
            return None
        source, path = _text(value.get(ORIGIN_SOURCE)), _text(value.get(ORIGIN_PATH))
        return {"source": source, "path": path} if source and path else None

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
    """Lit une séquence. Lève CartographieError « sequence_not_mermaid »,
    « sequence_unreadable » ou « sequence_annex_unreadable »."""
    annex = parse_annex(annex_text)
    model = read_model(mermaid, annex)
    links: list[Link] = []
    for item, entry in (annex.get(ITEMS_KEY) or {}).items():
        for kind in (OBJECT_KEY, FLOW_KEY):
            ref = _text(entry.get(kind))
            if ref:
                links.append(Link(str(item), kind, ref))
    return Sequence(mermaid, annex, links, model)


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
        elif SEQUENCE not in space.details(target):  # `x-details` en liste (ticket 2e089666)
            add("sequence_detail_not_sequence", sequence.detail_of, DETAIL_KEY)
    participants = sequence.participant_ids
    messages = sequence.item_ids("message")
    known = participants | sequence.item_ids()
    for item in sequence.annex.get(ITEMS_KEY) or {}:
        if str(item) not in known:
            add("sequence_item_orphan", str(item), str(item))
    for link in sequence.links:
        if link.item not in known:
            continue  # déjà signalée orpheline
        target = space.resolve(link.ref)
        if link.kind == OBJECT_KEY:
            if link.item not in participants:
                add("sequence_object_not_on_participant", link.ref, link.item)
            elif target is None:
                add("sequence_object_unknown", link.ref, link.item)
            continue
        if link.item not in messages:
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
        "participants_count": sequence.participants_count,
        "messages_count": sequence.messages_count,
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


def new_annex(
    name: str, detail_of: str | None = None, origin: tuple[str, str] | None = None
) -> dict[str, Any]:
    """L'annexe d'une séquence neuve : la version du contrat, le nom, le rattachement, et
    pour une séquence importée depuis raw son origine (source, chemin de la copie)."""
    annex: dict[str, Any] = {"version": ANNEX_VERSION, NAME_KEY: name}
    if detail_of:
        annex[DETAIL_KEY] = detail_of
    if origin:
        annex[ORIGIN_KEY] = {ORIGIN_SOURCE: origin[0], ORIGIN_PATH: origin[1]}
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
    blocking = [p for p in problems if p.code not in SEQUENCE_WARNINGS]
    if blocking:
        raise CartographieError("sequence_invalid", problems=blocking, key=key)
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
