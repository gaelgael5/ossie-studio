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
  Ce qui est propre à Ossie y vit, à la racine, sous des clés de l'hôte que le composant
  conserve sans les lire : `nom` (le nom de la séquence), `detaille`, l'objet Interaction
  qu'elle détaille (`<type>/<CLÉ>`, comme les extrémités d'une relation), et `origine`
  pour une séquence importée depuis raw (`source` et `chemin` de la copie sous
  `raw/diagrams/`, ticket 4ddec033) : une information, la séquence est une copie
  indépendante.

Le **lien d'un participant ou d'un message** vers la cartographie (ticket 481c0dc1,
urban-sequence 1.0.0) est la clé du composant `reference` de son entrée d'annexe
(`items.<alias ou id>.reference`), au format `{ cle, type, nom }` : même convention que
les rattachements BPMN et DMN (`cle` = clé de l'objet, `type` = son type dans Ossie,
`nom` = nom lisible, la source restant l'objet Ossie). Le composant dessine un marqueur
sur l'élément. Un participant représente un objet de n'importe quel type ; un message
porte une relation Flux (de là on navigue vers le contrat et l'opération).
**Compatibilité** : une annexe écrite avant ce ticket porte `objet` (participant) ou
`flux` (message), `<type>/<CLÉ>` ; elle est lue comme si elle portait la référence
équivalente, et chaque écriture de l'annexe la remplace par `reference` (`with_references`).
Aucun fichier n'est réécrit sans écriture.

Les **objets liés au diagramme entier** (ticket d5c307a2) vont dans l'entrée du composant
pour le diagramme, `diagram.references` : une liste sans rôle, au même format
`{ cle, type, nom }`. Ils s'ajoutent à `detaille` sans le remplacer : l'objet détaillé
peut y figurer. Une référence (d'un item ou du diagramme) se résout par son type et sa
clé, à défaut par sa clé seule si elle n'existe que dans un type, comme en BPMN.

Contrôles à la lecture (avec l'item en cause) : diagramme qui n'est pas un
`sequenceDiagram` ou qui ne se lit pas (ligne donnée par le parseur), annexe illisible ou
d'une version inconnue, objet détaillé inexistant ou dont le type ne se détaille pas en
séquence, objet ou relation Flux cités inexistants, lien d'un message qui ne désigne pas
une relation Flux, relation Flux ailleurs que sur un message, objet ailleurs que sur un
participant, `reference` d'un item sans `cle` ou sans `type`
(`sequence_item_reference_invalid`). Une entrée d'annexe dont l'item n'existe plus dans le
diagramme est gardée et signalée sans bloquer (`sequence_item_orphan`, l'avertissement
ORPHAN_ITEM du composant). Un objet lié au diagramme introuvable
(`sequence_reference_unknown`), une référence sans `cle` ou sans `type`
(`sequence_reference_invalid`) ou une entrée `diagram` mal formée
(`sequence_diagram_invalid`) est signalé à la lecture, jamais refusé à l'enregistrement :
supprimer un objet référencé reste permis, comme en BPMN. Pour le lien d'un item, un
objet introuvable ou une référence incomplète **déjà écrits** dans le fichier ne bloquent
pas l'enregistrement (l'objet a été supprimé depuis) ; une nouvelle référence cassée est
refusée. Les types d'objets admis comme participants ne sont **pas restreints** (Gael,
2 décembre 2026 : « on laisse ouvert »).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import urban_sequence
import yaml

from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.file_keys import file_keys, misnamed_files, upper_key
from ossie_studio.cartographie.model import (
    CARTO_DIR,
    SEQUENCE,
    is_valid_key,
    object_ref,
    split_ref,
)
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.repo_files import DiskFiles, RepoFiles
from ossie_studio.roundtrip import dump_yaml, write_document
from ossie_studio.snapshots.pointers import POINTERS_KEY
from ossie_studio.tree_guard import plain_path

SEQUENCES_DIR = f"{CARTO_DIR}/sequences"
SEQUENCE_SUFFIX = ".mmd"
ANNEX_SUFFIX = ".extend.yaml"
ANNEX_VERSION = 1
# Les clés de l'annexe propres à Ossie.
NAME_KEY = "nom"
DETAIL_KEY = "detaille"
# La description de la séquence entière (ticket 000d3a27), à côté du nom : une clé de
# l'hôte que le composant garde sans la lire. Gael, 16/12/2026 : « il faut que chaque
# diagramme puisse avoir sa description ».
DESCRIPTION_KEY = "description"
# Les tags gouvernés de la séquence (ticket ee5256c9), à côté de la description : une clé de
# l'hôte, comme elle, que le composant urban-sequence accepte sans la lire. Seule la route
# des tags les change (`diagram_tags`) ; toute autre écriture les garde (`save_sequence`).
TAGS_KEY = "tags"
# L'origine d'une séquence importée depuis raw (ticket 4ddec033) : la source et le chemin
# de la copie sous `raw/diagrams/`. À titre d'information : rien ne suit le diagramme.
ORIGIN_KEY = "origine"
ORIGIN_SOURCE = "source"
ORIGIN_PATH = "chemin"
ITEMS_KEY = "items"
# Le lien d'un item vers la cartographie : la clé du composant `reference`
# (`ExtendEntry.reference`, `{ cle, type, nom }`, urban-sequence 1.0.0 ; ticket 481c0dc1).
REFERENCE_KEY = "reference"
# Les anciennes clés d'Ossie pour ce lien (`<type>/<CLÉ>`), lues comme la référence
# équivalente et remplacées par elle à l'écriture : `objet` sur un participant, `flux` sur
# un message. Elles nomment aussi la sorte d'un lien (`Link.kind`).
OBJECT_KEY = "objet"
FLOW_KEY = "flux"
LEGACY_KEYS = (OBJECT_KEY, FLOW_KEY)
# L'entrée du composant pour le diagramme entier et ses références vers des objets de
# l'hôte (`DiagramExtend.references`, urban-sequence 1.0.0 ; ticket d5c307a2).
DIAGRAM_KEY = "diagram"
REFERENCES_KEY = "references"
FLOW = "Flow"
# Ce qui se signale sans bloquer l'écriture ni la publication : une entrée d'annexe
# orpheline (le composant la garde, ORPHAN_ITEM).
SEQUENCE_WARNINGS = frozenset({"sequence_item_orphan"})
# Ce qui se signale sans bloquer l'écriture (ticket d5c307a2) : un objet lié au diagramme
# introuvable (supprimer un objet référencé reste permis, comme en BPMN), une référence
# incomplète ou une entrée `diagram` mal formée écrites à la main, que la personne corrige
# depuis l'éditeur (« Retirer »).
DIAGRAM_WARNINGS = frozenset(
    {"sequence_reference_unknown", "sequence_reference_invalid", "sequence_diagram_invalid"}
)
SAVE_WARNINGS = SEQUENCE_WARNINGS | DIAGRAM_WARNINGS
# Ce qui ne bloque pas l'écriture quand c'est **déjà dans le fichier** (même code, même
# item, même référence ; ticket 481c0dc1) : le lien d'un item vers un objet qui n'existe
# plus, ou une référence incomplète écrite à la main. La séquence s'enregistre ; une
# nouvelle référence cassée est refusée.
KEPT_ON_SAVE = frozenset(
    {"sequence_object_unknown", "sequence_flow_unknown", "sequence_item_reference_invalid"}
)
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
    """Le lien d'un item du diagramme vers la cartographie : sa `reference` (format du
    composant `{ cle, type, nom }`) ou, dans une annexe écrite avant le ticket 481c0dc1,
    l'ancienne clé `objet` ou `flux` (`<type>/<CLÉ>`) lue comme la référence équivalente."""

    item: str  # alias d'un participant ou id d'un message
    # objet : lien d'un participant ; flux : lien d'un message ; vide : `reference` posée
    # sur une note ou un bloc (ou sur une entrée orpheline). L'ancienne clé dit la sienne.
    kind: str
    key: str  # `cle` tel qu'écrit (vide : référence incomplète)
    type: str  # `type` tel qu'écrit (vide : référence incomplète, ou ancienne clé seule)
    name: str = ""  # `nom` tel qu'écrit (la source reste l'objet Ossie)
    legacy: str | None = None  # l'ancienne clé lue (`objet`, `flux`) ; None : `reference`

    @property
    def complete(self) -> bool:
        """Une `reference` porte sa `cle` et son `type` ; une ancienne clé, au moins une clé."""
        return bool(self.key) and (bool(self.type) or self.legacy is not None)

    @property
    def designation(self) -> str:
        """`type/CLÉ` tel qu'écrit (la clé seule pour une ancienne clé sans type)."""
        return object_ref(self.type, self.key) if self.type else self.key


@dataclass(frozen=True)
class DiagramReference:
    """Un objet lié au diagramme entier (`diagram.references`, format du composant
    `{ cle, type, nom }`), à sa place dans la liste."""

    index: int
    key: str  # `cle` : la clé de l'objet
    type: str  # le slug de son type dans l'espace
    name: str  # `nom` tel qu'écrit (la source reste l'objet Ossie)

    @property
    def designation(self) -> str:
        return object_ref(self.type, self.key)


def resolve_reference(space: Cartographie, reference: DiagramReference | Link) -> str | None:
    """L'objet (`type/CLÉ`) qu'une référence (du diagramme ou d'un item) désigne, comme
    pour les rattachements BPMN (`process.resolve_reference`) : par son type et sa clé ; à
    défaut (type que l'objet n'a pas, annexe venue d'un autre espace), par sa clé seule si
    elle n'existe que dans un type."""
    return space.resolve(reference.designation) or space.resolve(reference.key)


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
    def description(self) -> str:
        """La description de la séquence entière : la clé `description` de l'annexe, à
        côté du nom (ticket 000d3a27). À défaut, la clé libre `description` de l'entrée
        `diagram`, lue avant ce ticket et que rien n'écrit : acceptée à la lecture, jamais
        écrite (`with_description` la retire)."""
        own = _text(self.annex.get(DESCRIPTION_KEY))
        if own:
            return own
        diagram = self.annex.get(DIAGRAM_KEY)
        return _text(diagram.get(DESCRIPTION_KEY)) if isinstance(diagram, dict) else ""

    @property
    def tags(self) -> tuple[str, ...]:
        """Les tags posés (clé `tags` de l'annexe, ticket ee5256c9), tels qu'écrits."""
        return annex_tags(self.annex)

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
    def diagram_entries(self) -> list[Any]:
        """Les entrées de `diagram.references` telles qu'écrites (vide si l'entrée du
        diagramme ou sa liste n'ont pas la bonne forme : la lecture le signale)."""
        diagram = self.annex.get(DIAGRAM_KEY)
        entries = diagram.get(REFERENCES_KEY) if isinstance(diagram, dict) else None
        return entries if isinstance(entries, list) else []

    @property
    def diagram_references(self) -> list[DiagramReference]:
        """Les objets liés au diagramme entier, dans l'ordre de l'annexe ; une entrée sans
        `cle` ou sans `type` n'en est pas un."""
        out = []
        for index, entry in enumerate(self.diagram_entries):
            if not isinstance(entry, dict):
                continue
            key, type_slug = _text(entry.get("cle")), _text(entry.get("type"))
            if key and type_slug:
                out.append(DiagramReference(index, key, type_slug, _text(entry.get("nom"))))
        return out

    @property
    def references_count(self) -> int:
        return len(self.diagram_references)

    @property
    def participants_linked(self) -> int:
        """Les participants reliés à la cartographie (`reference`, ou l'ancienne `objet`)."""
        return len([lk for lk in self.links if lk.kind == OBJECT_KEY])

    @property
    def messages_linked(self) -> int:
        """Les messages reliés à une relation Flux (`reference`, ou l'ancienne `flux`)."""
        return len([lk for lk in self.links if lk.kind == FLOW_KEY])

    def designations(self) -> list[str]:
        """Les objets que l'annexe cite, tels qu'écrits et sans doublon : l'objet détaillé,
        les objets liés au diagramme, puis le lien complet de chaque item (`type/CLÉ`, ou
        la clé seule d'une ancienne clé sans type)."""
        cited = [
            self.detail_of,
            *(r.designation for r in self.diagram_references),
            *(lk.designation for lk in self.links if lk.complete),
        ]
        return [d for d in dict.fromkeys(cited) if d]


def annex_sequence(annex: dict[str, Any]) -> Sequence:
    """Une séquence vue par sa seule annexe (`parse_annex`), sans son diagramme : nom,
    objet détaillé, objets liés au diagramme et liens des items, entrées orphelines
    comprises (la sorte d'un lien demande le diagramme : elle reste vide). Ce que l'index
    des documents lit de l'annexe (ticket b81d7bf6), fonction du seul fichier."""
    return Sequence("", annex, _links(annex, set(), set()))


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def annex_tags(annex: dict[str, Any]) -> tuple[str, ...]:
    """Les tags d'une annexe ; une valeur qui n'est pas une liste de textes (écrite à la
    main) est lue comme aucun tag, sans rendre la séquence illisible."""
    value = annex.get(TAGS_KEY)
    if not isinstance(value, list):
        return ()
    return tuple(text for text in (_text(v) for v in value) if text)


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
    return sequence_of(mermaid, parse_annex(annex_text))


def sequence_of(mermaid: str, annex: dict[str, Any]) -> Sequence:
    """La séquence d'un Mermaid et d'une annexe déjà lue (`parse_annex`). Lève
    CartographieError « sequence_not_mermaid » ou « sequence_unreadable »."""
    model = read_model(mermaid, annex)
    sequence = Sequence(mermaid, annex, [], model)
    sequence.links = _links(annex, sequence.participant_ids, sequence.item_ids("message"))
    return sequence


def _links(annex: dict[str, Any], participants: set[str], messages: set[str]) -> list[Link]:
    """Les liens des items : la `reference` d'une entrée (sa sorte suit celle de l'item) ;
    sans elle, l'ancienne clé `objet` ou `flux`, lue comme la référence équivalente."""
    links: list[Link] = []
    for raw_item, entry in (annex.get(ITEMS_KEY) or {}).items():
        item = str(raw_item)
        reference = entry.get(REFERENCE_KEY)
        if reference is not None:
            kind = OBJECT_KEY if item in participants else FLOW_KEY if item in messages else ""
            if not isinstance(reference, dict):
                links.append(Link(item, kind, "", ""))
                continue
            key, type_slug = _text(reference.get("cle")), _text(reference.get("type"))
            links.append(Link(item, kind, key, type_slug, _text(reference.get("nom"))))
            continue
        for legacy in LEGACY_KEYS:
            ref = _text(entry.get(legacy))
            if ref:
                written_type, written_key = split_ref(ref)
                links.append(Link(item, legacy, written_key, written_type or "", legacy=legacy))
    return links


def has_legacy_links(annex: dict[str, Any] | None) -> bool:
    """L'annexe porte-t-elle encore une ancienne clé de lien (`objet`, `flux`) ?"""
    items = (annex or {}).get(ITEMS_KEY)
    if not isinstance(items, dict):
        return False
    return any(
        isinstance(entry, dict) and any(k in entry for k in LEGACY_KEYS) for entry in items.values()
    )


def _converted(link: Link, space: Cartographie) -> dict[str, Any] | None:
    """La référence `{ cle, type, nom }` équivalente à une ancienne clé : l'objet trouvé
    (sa clé, son type, son nom à jour) ; introuvable, la clé et le type écrits ; None si le
    type ne se déduit pas (clé seule introuvable)."""
    found = space.find(resolve_reference(space, link))
    if found is not None:
        obj = found[1]
        return {"cle": obj.key, "type": obj.type, **({"nom": obj.name} if obj.name else {})}
    return {"cle": link.key, "type": link.type} if link.type else None


def with_references(
    annex: dict[str, Any], sequence: Sequence, space: Cartographie
) -> dict[str, Any]:
    """L'annexe où chaque ancienne clé de lien est remplacée, à sa place, par la référence
    équivalente (`_converted`) : `objet` sur un participant, `flux` sur un message. Une
    entrée qui porte déjà `reference` perd ses anciennes clés (une seule représentation du
    lien). Une ancienne clé ailleurs, doublée sur la même entrée ou dont le type ne se
    déduit pas reste telle quelle (la lecture la signale). Les autres clés ne bougent pas ;
    rend la même annexe si rien ne change. `sequence` : la séquence lue avec cette annexe."""
    items = annex.get(ITEMS_KEY)
    if not has_legacy_links(annex) or not isinstance(items, dict):
        return annex
    participants, messages = sequence.participant_ids, sequence.item_ids("message")
    legacy = {lk.item: lk for lk in sequence.links if lk.legacy is not None}
    out: dict[Any, Any] = {}
    changed = False
    for raw_item, entry in items.items():
        item = str(raw_item)
        present = [k for k in LEGACY_KEYS if k in entry]
        if not present:
            out[raw_item] = entry
            continue
        if entry.get(REFERENCE_KEY) is not None:
            out[raw_item] = {k: v for k, v in entry.items() if k not in LEGACY_KEYS}
            changed = True
            continue
        link = legacy.get(item)
        fits = link is not None and (
            (link.legacy == OBJECT_KEY and item in participants)
            or (link.legacy == FLOW_KEY and item in messages)
        )
        reference = _converted(link, space) if link is not None and fits else None
        if link is None or len(present) > 1 or reference is None:
            out[raw_item] = entry
            continue
        out[raw_item] = {
            (REFERENCE_KEY if k == link.legacy else k): (reference if k == link.legacy else v)
            for k, v in entry.items()
        }
        changed = True
    return {**annex, ITEMS_KEY: out} if changed else annex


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
    problems += _check_diagram(sequence, path, space)
    for link in sequence.links:
        if link.item not in known:
            continue  # déjà signalée orpheline
        if not link.complete:
            add("sequence_item_reference_invalid", link.item, link.item)
            continue
        target = resolve_reference(space, link)
        is_flow = target is not None and space.archimate(target) == FLOW
        # Une `reference` sur une note ou un bloc : une relation Flux ne va que sur un
        # message, tout autre objet que sur un participant.
        kind = link.kind or (FLOW_KEY if is_flow else OBJECT_KEY)
        ref = link.designation
        if kind == OBJECT_KEY:
            if link.item not in participants:
                add("sequence_object_not_on_participant", ref, link.item)
            elif target is None:
                add("sequence_object_unknown", ref, link.item)
            continue
        if link.item not in messages:
            add("sequence_flow_not_on_message", ref, link.item)
        elif target is None:
            add("sequence_flow_unknown", ref, link.item)
        elif not is_flow:
            add("sequence_flow_not_flow", ref, link.item)
    return problems


def _check_diagram(sequence: Sequence, path: str, space: Cartographie) -> list[Problem]:
    """Les objets liés au diagramme entier : la forme de `diagram` et de sa liste
    `references` (`sequence_diagram_invalid`), chaque entrée avec sa `cle` et son `type`
    (`sequence_reference_invalid`, détail : sa place dans la liste à partir de 1) et
    l'existence de chaque objet (`sequence_reference_unknown`, détail : `type/CLÉ`)."""
    diagram = sequence.annex.get(DIAGRAM_KEY)
    if diagram is None:
        return []
    entries = diagram.get(REFERENCES_KEY) if isinstance(diagram, dict) else None
    if not isinstance(diagram, dict) or not isinstance(entries, list | None):
        return [Problem(path, "sequence_diagram_invalid", field=DIAGRAM_KEY)]
    problems: list[Problem] = []
    valid = {r.index: r for r in sequence.diagram_references}
    for index in range(len(sequence.diagram_entries)):
        reference = valid.get(index)
        if reference is None:
            code, detail = "sequence_reference_invalid", str(index + 1)
        elif resolve_reference(space, reference) is None:
            code, detail = "sequence_reference_unknown", reference.designation
        else:
            continue
        problems.append(Problem(path, code, detail, field=DIAGRAM_KEY))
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
    # Un fichier au nom qui ne mène pas à une clé valide est écarté (défaut D7) :
    # `misnamed_sequence_files` le donne à la validation.
    return file_keys(files, SEQUENCES_DIR, SEQUENCE_SUFFIX, upper_key, sequence_path)


def misnamed_sequence_files(files: RepoFiles) -> list[str]:
    """Les fichiers du dossier dont le nom ne donne pas une clé qui mène à eux."""
    return misnamed_files(files, SEQUENCES_DIR, SEQUENCE_SUFFIX, upper_key, sequence_path)


def sequence_summary(mermaid: str, annex_text: str | None) -> dict[str, Any]:
    """Ce que la liste des séquences montre d'un couple de fichiers : lisible ou non, et
    pour une séquence lisible son nom, sa description, l'objet qu'elle détaille et ce qui est
    relié à la cartographie. La description n'est pas montrée par la liste : elle devient le
    texte que la recherche globale cherche (ticket feb1dd99), comme ses tags (ticket
    ee5256c9)."""
    try:
        sequence = parse_sequence(mermaid, annex_text)
    except CartographieError:
        return {"readable": False}
    return {
        "readable": True,
        "name": sequence.name,
        "description": sequence.description,
        "tags": list(sequence.tags),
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
    """Les objets et relations que la séquence cite (objet détaillé, liens des items,
    objets liés au diagramme), **noms à jour** (`type/CLÉ`)."""
    out: dict[str, dict[str, Any]] = {}
    refs = [
        sequence.detail_of,
        *(resolve_reference(space, lk) for lk in sequence.links if lk.complete),
        *(resolve_reference(space, r) for r in sequence.diagram_references),
    ]
    for ref in refs:
        found = space.find(ref)
        if found is None or found[1].ref in out:
            continue
        obj = found[1]
        out[obj.ref] = {"ref": obj.ref, "cle": obj.key, "nom": obj.name, "type": obj.type}
    return list(out.values())


def diagram_references(sequence: Sequence, space: Cartographie) -> list[dict[str, Any]]:
    """Les objets liés au diagramme entier, tels qu'écrits (`cle`, `type`), avec l'objet
    trouvé (`ref`, None s'il est introuvable) et son **nom à jour** (`nom` ; celui de
    l'annexe pour un objet introuvable) : ce que l'éditeur applique à l'ouverture, comme
    `referenced_objects` des processus."""
    out = []
    for reference in sequence.diagram_references:
        found = space.find(resolve_reference(space, reference))
        out.append(
            {
                "cle": reference.key,
                "type": reference.type,
                "nom": found[1].name if found else reference.name,
                "ref": found[1].ref if found else None,
            }
        )
    return out


def item_references(sequence: Sequence, space: Cartographie) -> list[dict[str, Any]]:
    """Les liens des items, comme `diagram_references` : l'item, la référence telle
    qu'écrite (`cle`, `type`), l'objet trouvé (`ref`, None s'il est introuvable) et son
    **nom à jour** (`nom` ; celui de l'annexe pour un objet introuvable), que l'éditeur
    applique à l'ouverture. Seules les `reference` complètes : la séquence est lue après
    `with_references`, une ancienne clé qui y reste ne se convertit pas."""
    out = []
    for link in sequence.links:
        if link.legacy is not None or not link.complete:
            continue
        found = space.find(resolve_reference(space, link))
        out.append(
            {
                "item": link.item,
                "cle": link.key,
                "type": link.type,
                "nom": found[1].name if found else link.name,
                "ref": found[1].ref if found else None,
            }
        )
    return out


def cites(sequence: Sequence, space: Cartographie, wanted: str) -> bool:
    """La séquence cite-t-elle l'objet `wanted` (`type/CLÉ`) : parmi les objets liés au
    diagramme, ou par le lien d'un participant ou d'un message ?"""
    return any(resolve_reference(space, r) == wanted for r in sequence.diagram_references) or any(
        resolve_reference(space, lk) == wanted for lk in sequence.links if lk.complete
    )


def sequences_citing_described(
    root: Path, ref: str, space: Cartographie | None = None
) -> list[tuple[str, str, str]]:
    """Les séquences (clé, nom, description) qui citent un objet (`type/CLÉ`) : parmi les
    objets liés au diagramme (`diagram.references`) ou par le lien (`reference`, ou
    l'ancienne clé) d'un participant ou d'un message ; distinctes de celles qui le
    détaillent. Une séquence illisible est ignorée.
    `space` : la cartographie déjà lue par l'appelant (la fiche d'un objet la lit une fois
    pour toutes ses recherches) ; relue ici sinon."""
    space = space if space is not None else read_cartographie(root)
    wanted = space.resolve(ref) or ref
    out = []
    for key in list_sequences(root):
        try:
            sequence = parse_sequence(*_read_texts(root, key))
        except (CartographieError, UnicodeDecodeError):
            continue
        if cites(sequence, space, wanted):
            out.append((key, sequence.name or key, sequence.description))
    return out


def sequences_citing(root: Path, ref: str) -> list[tuple[str, str]]:
    """Les séquences (clé, nom) qui citent un objet ; la fiche d'un objet lit
    `sequences_citing_described`."""
    return [(key, name) for key, name, _description in sequences_citing_described(root, ref)]


def sequences_detailing_described(
    root: Path, ref: str, space: Cartographie | None = None
) -> list[tuple[str, str]]:
    """Les séquences (clé, description) qui détaillent un objet (`type/CLÉ`). La
    description vient de la lecture qui trouve le rattachement : aucune lecture de plus
    pour la fiche (ticket 000d3a27).
    `space` : la cartographie déjà lue par l'appelant (la fiche d'un objet la lit une fois
    pour toutes ses recherches) ; relue ici sinon."""
    space = space if space is not None else read_cartographie(root)
    wanted = space.resolve(ref) or ref
    out = []
    for key in list_sequences(root):
        try:
            sequence = parse_sequence(*_read_texts(root, key))
            if sequence.detail_in(space) == wanted:
                out.append((key, sequence.description))
        except (CartographieError, UnicodeDecodeError):
            continue
    return out


def sequences_detailing(root: Path, ref: str) -> list[str]:
    """Les séquences qui détaillent un objet (`type/CLÉ`)."""
    return [key for key, _description in sequences_detailing_described(root, ref)]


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


def with_description(annex: dict[str, Any], description: str) -> dict[str, Any]:
    """La même annexe, avec la description donnée à côté du nom ; vide : la clé est
    retirée. L'ancienne forme (`diagram.description`) part dans les deux cas : une seule
    forme écrite, et une description vidée ne revient pas par elle (ticket 000d3a27)."""
    value = description.strip()
    out = {k: v for k, v in annex.items() if k != DESCRIPTION_KEY}
    diagram = out.get(DIAGRAM_KEY)
    if isinstance(diagram, dict) and DESCRIPTION_KEY in diagram:
        rest = {k: v for k, v in diagram.items() if k != DESCRIPTION_KEY}
        if rest:
            out[DIAGRAM_KEY] = rest
        else:
            # Le composant n'écrit pas d'entrée `diagram` vide (« absente tant qu'elle est
            # vide », contrat d'urban-sequence).
            del out[DIAGRAM_KEY]
    if not value:
        return out
    if NAME_KEY not in out:
        return {**out, DESCRIPTION_KEY: value}
    placed: dict[str, Any] = {}
    for k, v in out.items():
        placed[k] = v
        if k == NAME_KEY:  # lue à côté du nom dans le fichier
            placed[DESCRIPTION_KEY] = value
    return placed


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
    bougent), ses anciennes clés de lien `objet` et `flux` remplacées par la référence
    équivalente (`with_references`), ou gardée telle quelle si `annex` est None. Refus
    nommés (rien n'est écrit) : clé invalide, séquence déjà présente ou absente, diagramme
    qui n'est pas un `sequenceDiagram`, annexe illisible, référence vers un objet
    inexistant ou qui ne convient pas. Un objet lié au diagramme n'est que signalé à la
    lecture ; le lien cassé d'un item déjà écrit dans le fichier (`KEPT_ON_SAVE`) aussi."""
    if not is_valid_key(key):
        raise CartographieError("sequence_key_invalid", key=key)
    path = sequence_path(key)
    exists = (root / path).exists()
    if create and exists:
        raise CartographieError("sequence_exists", status=409, key=key)
    if not create and not exists:
        raise CartographieError("sequence_not_found", status=404, key=key)
    annex_file = root / annex_path(key)
    space = read_cartographie(root)
    if annex is None:
        current = annex_file.read_text(encoding="utf-8") if annex_file.is_file() else None
        sequence = parse_sequence(mermaid, current)
    else:
        sequence = parse_sequence(mermaid, dump_yaml(annex))
        # Les anciennes clés `objet` et `flux` deviennent la référence équivalente.
        converted = with_references(annex, sequence, space)
        if converted is not annex:
            annex = converted
            sequence = parse_sequence(mermaid, dump_yaml(annex))
    problems = check_sequence(sequence, path, space)
    kept = _kept_problems(root, key, space) if exists else set()
    blocking = [
        p
        for p in problems
        if p.code not in SAVE_WARNINGS
        and not (p.code in KEPT_ON_SAVE and (p.code, p.detail, p.field) in kept)
    ]
    if blocking:
        raise CartographieError("sequence_invalid", problems=blocking, key=key)
    # Règle de sécurité (ticket cfe61975) : jamais à travers un lien symbolique du dépôt —
    # le fichier, ou un dossier parent lié, ferait écrire le Mermaid ou l'annexe hors de
    # la vue (`plain_path`). Contrôlés tous deux avant la première écriture.
    target = plain_path(root, root / path)
    plain_path(root, annex_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(mermaid, encoding="utf-8")
    if annex is not None:
        write_document(annex_file, _with_current_pointers(annex, annex_file), dump_yaml)


def _with_current_pointers(annex: dict[str, Any], annex_file: Path) -> dict[str, Any]:
    """Les pointeurs des clichés exposés (`cliches`, ticket f67dbc4b) ne s'écrivent que par
    les clichés : ceux de l'annexe actuelle restent, quoi que rende l'éditeur ou un agent
    (un cliché pris pendant l'édition n'est pas perdu à l'enregistrement).

    Les tags (ticket ee5256c9) : une annexe qui ne les donne pas (éditeur, import, agent qui
    ne les connaît pas) garde ceux de l'annexe actuelle ; seule la route des tags les change.
    Une annexe qui les donne les écrit (agent : contrôlés avant, `diagram_tags`)."""
    kept = {k: v for k, v in annex.items() if k != POINTERS_KEY}
    current: dict[str, Any] = {}
    try:
        if annex_file.is_file():
            current = parse_annex(annex_file.read_text(encoding="utf-8"))
    except (CartographieError, UnicodeDecodeError):
        current = {}
    if POINTERS_KEY in current:
        kept[POINTERS_KEY] = current[POINTERS_KEY]
    if TAGS_KEY not in kept and TAGS_KEY in current:
        kept = with_tags(kept, annex_tags(current))
    elif TAGS_KEY in kept and not kept[TAGS_KEY]:
        del kept[TAGS_KEY]  # aucun tag : la clé disparaît
    return kept


def with_tags(annex: dict[str, Any], tags: tuple[str, ...]) -> dict[str, Any]:
    """La même annexe avec ces tags, rangés à côté de la description (sinon du nom, sinon à
    la fin) ; aucun tag : la clé `tags` est retirée (ticket ee5256c9). L'ordre ne vaut que
    pour une annexe neuve : réécrite en aller-retour, une annexe existante reçoit la clé à
    sa fin, sans que ses autres lignes bougent."""
    out = {k: v for k, v in annex.items() if k != TAGS_KEY}
    if not tags:
        return out
    after = next((k for k in (DESCRIPTION_KEY, NAME_KEY) if k in out), None)
    if after is None:
        return {**out, TAGS_KEY: list(tags)}
    placed: dict[str, Any] = {}
    for k, v in out.items():
        placed[k] = v
        if k == after:
            placed[TAGS_KEY] = list(tags)
    return placed


def _kept_problems(root: Path, key: str, space: Cartographie) -> set[tuple[str, str, str]]:
    """Les liens cassés déjà écrits dans le fichier actuel (`KEPT_ON_SAVE`), lus avec la
    même conversion des anciennes clés que l'écriture : (code, référence, item)."""
    try:
        sequence = parse_sequence(*_read_texts(root, key))
    except (CartographieError, UnicodeDecodeError):
        return set()
    converted = with_references(sequence.annex, sequence, space)
    if converted is not sequence.annex:
        sequence = sequence_of(sequence.mermaid, converted)
    return {
        (p.code, p.detail, p.field)
        for p in check_sequence(sequence, sequence_path(key), space)
        if p.code in KEPT_ON_SAVE
    }


def read_annex(root: Path, key: str) -> dict[str, Any]:
    """L'annexe d'une séquence existante (vide si absente)."""
    file = root / annex_path(key)
    return parse_annex(file.read_text(encoding="utf-8") if file.is_file() else None)


def delete_sequence(root: Path, key: str) -> None:
    """Supprime une séquence (le Mermaid et son annexe) ; jamais les objets cités."""
    if not is_valid_key(key):
        raise CartographieError("sequence_not_found", status=404, key=key)
    # Un dossier lié ferait supprimer les fichiers de même nom hors de la vue (cfe61975).
    path = plain_path(root, root / sequence_path(key))
    annex = plain_path(root, root / annex_path(key))
    if not path.is_file():
        raise CartographieError("sequence_not_found", status=404, key=key)
    path.unlink()
    annex.unlink(missing_ok=True)
