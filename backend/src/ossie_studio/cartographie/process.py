"""Format d'un processus BPMN de la cartographie (enabler 1d35290d, epic « Cartographie
— processus BPMN »).

Un processus = **un fichier XML BPMN 2.0 standard**, dessin compris (section `bpmndi`),
rangé dans `cartographie/processus/<clé en minuscules>.bpmn`. La clé suit la règle des
clés de la cartographie (majuscules, chiffres, tirets, unique, figée) ; elle est aussi
l'`id` du `bpmn:definitions`. Ossie **garde le fichier tel quel** : il le lit et le
contrôle, et n'y change que ce qui doit l'être (l'`id` du document à l'import, la
référence au processus métier détaillé), par des retouches ciblées du texte : un fichier
venu de bpmn.io, Camunda ou Signavio garde ses préfixes, ses extensions et son dessin.

**Lien avec la cartographie** : l'extension du composant `urban-bpmn`,
`<urban:reference cle="…" type="…"/>` dans `bpmn:extensionElements` (espace de noms
`https://github.com/gaelgael5/urban-bpmn/schema/1.0`), qu'un autre outil ignore :
- sur `bpmn:process` : le processus métier (`BusinessProcess`) dont il est le détail ;
- sur `bpmn:collaboration` : une collaboration métier (`BusinessCollaboration`), au plus
  une par fichier ;
- sur un participant, un couloir, un objet ou un stockage de données : l'objet Ossie.

Le XML garde le nom de chaque élément rattaché (lisible dans un autre outil) ; la source
est l'objet Ossie : la liste des objets référencés, noms à jour, est passée au composant
à l'ouverture, qui les applique (`references`, contrat d'urban-bpmn).

**Tags gouvernés** (ticket 7658c23f) : `<urban:tags><urban:tag>…</urban:tag></urban:tags>`
dans les `extensionElements` du premier `bpmn:process`, à côté de sa référence (forme et
raisons dans `xml_text`). Posés par la route des tags (`diagram_tags`) ou l'agent ; toute
autre écriture garde ceux du fichier (`save_process`).

Contrôles à la lecture (avec l'identifiant en cause) : XML illisible ou qui n'est pas du
BPMN 2.0 ; dessin absent ; `id` du document différent de la clé ; référence vers une clé
inexistante ; objet détaillé dont le type ne se détaille pas en BPMN (`x-details: bpmn`) ;
collaboration désignée qui n'est pas une `BusinessCollaboration` ; plus d'une collaboration
rattachée.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException  # type: ignore[import-untyped]
from defusedxml import ElementTree as SafeET
from lxml import etree

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.file_keys import file_keys, misnamed_files, upper_key
from ossie_studio.cartographie.model import BPMN, CARTO_DIR, is_valid_key, object_ref, split_ref
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.cartographie.xml_text import (
    URBAN_NS,
    attribute_value,
    escape_attr,
    reference_xml,
    urban_tags_of,
    with_first_text_child,
    with_id,
    with_name,
    with_reference,
    with_urban_tags,
)
from ossie_studio.repo_files import DiskFiles, RepoFiles
from ossie_studio.tree_guard import plain_path

PROCESSES_DIR = f"{CARTO_DIR}/processus"
PROCESS_SUFFIX = ".bpmn"
BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
DC_NS = "http://www.omg.org/spec/DD/20100524/DC"
DI_NS = "http://www.omg.org/spec/DD/20100524/DI"
COLLABORATION_ARCHIMATE = "BusinessCollaboration"

# Les éléments que l'on compte (BPMN 2.0, noms locaux).
FLOW_NODES = frozenset(
    {
        "task", "userTask", "serviceTask", "sendTask", "receiveTask", "manualTask",
        "businessRuleTask", "scriptTask", "subProcess", "transaction", "adHocSubProcess",
        "callActivity", "startEvent", "endEvent", "intermediateCatchEvent",
        "intermediateThrowEvent", "boundaryEvent", "exclusiveGateway", "inclusiveGateway",
        "parallelGateway", "complexGateway", "eventBasedGateway",
    }
)  # fmt: skip
FLOWS = frozenset({"sequenceFlow", "messageFlow"})
# Un élément rattaché, selon sa nature (nom local) : ce que montre une vignette.
ATTACHABLE = {
    "process": "process",
    "collaboration": "collaboration",
    "participant": "participant",
    "lane": "lane",
    "dataObjectReference": "data_object",
    "dataObject": "data_object",
    "dataStoreReference": "data_store",
}


def process_path(key: str) -> str:
    return f"{PROCESSES_DIR}/{key.lower()}{PROCESS_SUFFIX}"


def _local(tag: str) -> tuple[str, str]:
    """(espace de noms, nom local) d'une balise `{ns}nom`."""
    if tag.startswith("{"):
        ns, _, name = tag[1:].partition("}")
        return ns, name
    return "", tag


# --- Lecture ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reference:
    """Un élément du processus rattaché à un objet Ossie."""

    element: str  # id BPMN de l'élément
    kind: str  # process | collaboration | participant | lane | data_object | data_store | other
    name: str  # nom porté par le XML (la source reste l'objet Ossie)
    key: str
    type: str = ""  # slug du type de l'espace, tel que l'extension le garde

    @property
    def designation(self) -> str:
        """L'objet désigné : `type/CLÉ`, ou la clé seule si l'extension n'a pas de
        type (lue comme une extrémité de relation, ticket 421832ee)."""
        return object_ref(self.type, self.key) if self.type else self.key


@dataclass(frozen=True)
class Shape:
    """Une forme du dessin (`bpmndi:BPMNShape`) : géométrie et nature."""

    element: str
    kind: str  # nom local de l'élément BPMN dessiné
    name: str
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class Edge:
    element: str
    points: tuple[tuple[float, float], ...]


@dataclass
class Process:
    """Ce qu'Ossie lit d'un fichier BPMN : identité, rattachements, nombres, dessin."""

    id: str  # id du bpmn:definitions
    name: str
    references: list[Reference] = field(default_factory=list)
    # La `bpmn:documentation` du premier `bpmn:process` (ticket 000d3a27) : la forme du
    # standard, lue et écrite aussi par les autres outils BPMN.
    description: str = ""
    # Les tags gouvernés (ticket 7658c23f), rangés dans les `extensionElements` du premier
    # `bpmn:process` (`xml_text.with_urban_tags`). None : le fichier n'en donne pas.
    tags: tuple[str, ...] | None = None
    participants: int = 0
    lanes: int = 0
    elements: int = 0
    flows: int = 0
    shapes: list[Shape] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)

    @property
    def has_diagram(self) -> bool:
        return bool(self.shapes)

    @property
    def detail_of(self) -> str | None:
        """La clé du processus métier dont ce processus est le détail."""
        return next((r.key for r in self.references if r.kind == "process"), None)

    @property
    def detail_reference(self) -> Reference | None:
        """La référence au processus métier détaillé."""
        return next((r for r in self.references if r.kind == "process"), None)

    def detail_in(self, space: Cartographie) -> str | None:
        """Le processus métier détaillé (`type/CLÉ`), trouvé dans la cartographie."""
        reference = self.detail_reference
        return resolve_reference(space, reference) if reference is not None else None

    @property
    def collaborations(self) -> list[Reference]:
        return [r for r in self.references if r.kind == "collaboration"]

    def attached(self) -> list[Reference]:
        """Les éléments rattachés autres que le processus et la collaboration."""
        return [r for r in self.references if r.kind not in ("process", "collaboration")]


def resolve_reference(space: Cartographie, reference: Reference) -> str | None:
    """L'objet (`type/CLÉ`) qu'une référence désigne : par son type et sa clé ; à défaut
    (pas de type, ou un type que l'objet n'a pas — fichier venu d'un autre espace),
    par sa clé seule si elle n'existe que dans un type (ticket 421832ee)."""
    return space.resolve(reference.designation) or space.resolve(reference.key)


def _reference_of(element: Element) -> tuple[str, str] | None:
    for child in element:
        if _local(child.tag) != (BPMN_NS, "extensionElements"):
            continue
        for value in child:
            if _local(value.tag) == (URBAN_NS, "reference") and value.get("cle"):
                # Une clé écrite `type/CLÉ` (outil d'un objet dont la clé seule serait
                # ambiguë) se lit comme la clé et son type.
                type_slug, key = split_ref(str(value.get("cle")))
                return key, str(value.get("type") or type_slug or "")
    return None


def _documentation(root: Element) -> str:
    """Le texte de la première `documentation` du premier `process` (vide sans elle) :
    l'élément que `with_detail` rattache, celui qui porte la description du fichier."""
    first = next((c for c in root if _local(c.tag) == (BPMN_NS, "process")), None)
    if first is None:
        return ""
    doc = next((c for c in first if _local(c.tag) == (BPMN_NS, "documentation")), None)
    return "".join(doc.itertext()).strip() if doc is not None else ""


def _tags(root: Element) -> tuple[str, ...] | None:
    """Les tags du premier `process` (voir `xml_text.urban_tags_of`)."""
    first = next((c for c in root if _local(c.tag) == (BPMN_NS, "process")), None)
    if first is None:
        return None
    extension = next((c for c in first if _local(c.tag) == (BPMN_NS, "extensionElements")), None)
    return urban_tags_of(extension)


def _number(value: str | None) -> float:
    try:
        number = float(value) if value is not None else 0.0
    except ValueError:
        return 0.0
    # Ticket 9fd73cf5 : le XSD admet `NaN` et `INF` (et `1e999` donne l'infini) ; un nombre
    # non fini dans l'aperçu fait échouer toute la réponse JSON (liste en 500). Repli à 0
    # comme pour une valeur illisible : la forme est déplacée, le fichier reste intact.
    # Même repli dans `decision._number`.
    return number if math.isfinite(number) else 0.0


def parse_process(text: str) -> Process:
    """Lit un fichier BPMN. Lève CartographieError « process_unreadable » (XML
    illisible, avec le message de l'analyseur) ou « process_not_bpmn »."""
    try:
        root = SafeET.fromstring(text)
    except (ParseError, DefusedXmlException) as exc:
        raise CartographieError("process_unreadable", detail=str(exc)) from None
    if _local(root.tag) != (BPMN_NS, "definitions"):
        raise CartographieError("process_not_bpmn", detail=root.tag)
    names: dict[str, tuple[str, str]] = {}  # id -> (nature, nom)
    process = Process(id=str(root.get("id") or ""), name="")
    first_process_name = collaboration_name = ""
    for element in root.iter():
        ns, local = _local(element.tag)
        if ns != BPMN_NS:
            continue
        element_id = str(element.get("id") or "")
        name = str(element.get("name") or "")
        if element_id:
            names[element_id] = (local, name)
        if local == "participant":
            process.participants += 1
        elif local == "lane":
            process.lanes += 1
        elif local in FLOW_NODES:
            process.elements += 1
        elif local in FLOWS:
            process.flows += 1
        elif local == "process" and not first_process_name:
            first_process_name = name
        elif local == "collaboration" and not collaboration_name:
            collaboration_name = name
        found = _reference_of(element)
        if found is not None:
            kind = ATTACHABLE.get(local, "other")
            process.references.append(Reference(element_id, kind, name, found[0], found[1]))
    process.name = first_process_name or collaboration_name
    process.description = _documentation(root)
    process.tags = _tags(root)
    for diagram_element in root.iter():
        ns, local = _local(diagram_element.tag)
        if ns != BPMNDI_NS or local not in ("BPMNShape", "BPMNEdge"):
            continue
        target = str(diagram_element.get("bpmnElement") or "")
        if local == "BPMNShape":
            bounds = next((c for c in diagram_element if _local(c.tag) == (DC_NS, "Bounds")), None)
            if bounds is None:
                continue
            kind, name = names.get(target, ("", ""))
            process.shapes.append(
                Shape(
                    target,
                    kind,
                    name,
                    _number(bounds.get("x")),
                    _number(bounds.get("y")),
                    _number(bounds.get("width")),
                    _number(bounds.get("height")),
                )
            )
        else:
            points = tuple(
                (_number(p.get("x")), _number(p.get("y")))
                for p in diagram_element
                if _local(p.tag) == (DI_NS, "waypoint")
            )
            process.edges.append(Edge(target, points))
    return process


def check_process(
    process: Process, path: str, key: str, space: Cartographie, cat: Catalog
) -> list[Problem]:
    """Les contrôles d'un processus contre la cartographie de la branche."""
    problems: list[Problem] = []

    def add(code: str, detail: str = "", where: str = "") -> None:
        problems.append(Problem(path, code, detail, field=where))

    if not process.has_diagram:
        add("process_no_diagram")
    if process.id != key:
        add("process_id_mismatch", process.id, "definitions")
    for ref in process.references:
        target = resolve_reference(space, ref)
        if target is None:
            add("process_reference_unknown", ref.key, ref.element)
            continue
        archimate = space.archimate(target)
        # Le type de l'objet détaillé doit se détailler en BPMN (`bpmn` dans `x-details`,
        # tickets 2b16e67b et 2e089666) : une décision repose aussi sur BusinessProcess.
        if ref.kind == "process" and BPMN not in space.details(target):
            add("process_detail_not_bpmn", ref.key, ref.element)
        if ref.kind == "collaboration" and archimate != COLLABORATION_ARCHIMATE:
            add("process_collaboration_not_business_collaboration", ref.key, ref.element)
    collaborations = process.collaborations
    if len(collaborations) > 1:
        for ref in collaborations[1:]:
            add("process_collaboration_multiple", ref.key, ref.element)
    return problems


@dataclass
class ProcessRead:
    key: str
    path: str
    process: Process | None
    problems: list[Problem]


def list_processes(root: Path) -> list[str]:
    """Les clés des processus de la branche (d'après le nom de leur fichier)."""
    return process_keys(DiskFiles(root))


def process_keys(files: RepoFiles) -> list[str]:
    """`list_processes`, lu par `files` (la copie de travail ou l'index des documents)."""
    # Un fichier au nom qui ne mène pas à une clé valide est écarté (défaut D7) :
    # `misnamed_process_files` le donne à la validation.
    return file_keys(files, PROCESSES_DIR, PROCESS_SUFFIX, upper_key, process_path)


def misnamed_process_files(files: RepoFiles) -> list[str]:
    """Les fichiers du dossier dont le nom ne donne pas une clé qui mène à eux."""
    return misnamed_files(files, PROCESSES_DIR, PROCESS_SUFFIX, upper_key, process_path)


def process_summary(text: str) -> dict[str, Any]:
    """Ce que la liste des processus montre d'un fichier BPMN (ticket 3ad04bfc : calculé
    une fois, gardé par l'index) : lisible ou non, et pour un processus lisible son nom,
    le processus métier qu'il détaille, la présence du dessin, le nombre d'éléments."""
    try:
        process = parse_process(text)
    except CartographieError:
        return {"readable": False}
    return {
        "readable": True,
        "name": process.name,
        "detail_of": process.detail_of,
        "has_diagram": process.has_diagram,
        "elements": process.elements,
        # La description (ticket feb1dd99) et les tags (ticket 7658c23f) : le texte que la
        # recherche globale cherche, gardés par l'index (INDEXER_VERSION 38) pour ne pas
        # relire le fichier à chaque recherche. La liste ne les montre pas.
        "description": process.description,
        "tags": list(process.tags or ()),
    }


def read_process(
    root: Path, key: str, space: Cartographie | None = None, cat: Catalog | None = None
) -> ProcessRead:
    """Lit un processus avec ses contrôles. Refus nommé « process_not_found »."""
    path = process_path(key)
    file = root / path
    if not is_valid_key(key) or not file.is_file():
        raise CartographieError("process_not_found", status=404, key=key)
    try:
        process = parse_process(file.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        return ProcessRead(key, path, None, [Problem(path, "process_unreadable", str(exc))])
    except CartographieError as exc:
        detail = str(exc.detail.get("detail", ""))
        return ProcessRead(key, path, None, [Problem(path, exc.code, detail)])
    space = space if space is not None else read_cartographie(root, cat)
    problems = check_process(process, path, key, space, cat or catalog())
    return ProcessRead(key, path, process, sorted(set(problems)))


def referenced_objects(process: Process, space: Cartographie) -> list[dict[str, Any]]:
    """Les objets que le processus référence, **noms à jour** : ce que reçoit le
    composant à l'ouverture (`references`) pour remettre les noms des éléments.

    Une entrée par objet, désigné par son type et sa clé : urban-bpmn 0.5.0 apparie un
    élément à l'objet de même type ET de même clé (ticket 0ca0822e). La voie (a) du
    ticket 0527421d, qui taisait une clé rattachée à deux types, n'a plus lieu d'être
    ici ; elle reste dans `decision.py` tant qu'urban-dmn apparie sur la clé seule."""
    out: dict[str, dict[str, Any]] = {}
    for ref in process.references:
        found = space.find(resolve_reference(space, ref))
        if found is not None:
            objects = [found[1]]
        elif not ref.type:
            # Une référence sans type (fichier ancien) dont la clé existe dans plusieurs
            # types ne désigne rien. Le composant complète une telle référence par l'objet
            # de `references` de même clé quand il est seul : sans les autres, il
            # prendrait celui qu'un autre élément rattache par son type. On les envoie
            # tous, pour qu'il ne devine pas (critère 6).
            objects = [space.objects[r][1] for r in space.keys_of(ref.key)]
        else:
            continue
        for obj in objects:
            out.setdefault(obj.ref, {"cle": obj.key, "nom": obj.name, "type": obj.type})
    return list(out.values())


def processes_detailing_described(
    root: Path, ref: str, space: Cartographie | None = None
) -> list[tuple[str, str]]:
    """Les processus BPMN (clé, description) qui détaillent un processus métier
    (`type/CLÉ`). La description vient de la lecture qui trouve le rattachement : aucune
    lecture de plus pour la fiche (ticket 000d3a27).
    `space` : la cartographie déjà lue par l'appelant (la fiche d'un objet la lit une fois
    pour toutes ses recherches) ; relue ici sinon."""
    space = space if space is not None else read_cartographie(root)
    wanted = space.resolve(ref) or ref
    out = []
    for process_key in list_processes(root):
        try:
            text = (root / process_path(process_key)).read_text(encoding="utf-8")
            process = parse_process(text)
            if process.detail_in(space) == wanted:
                out.append((process_key, process.description))
        except (CartographieError, UnicodeDecodeError):
            continue
    return out


def processes_detailing(root: Path, ref: str) -> list[str]:
    """Les processus BPMN qui détaillent un processus métier (`type/CLÉ`)."""
    return [key for key, _description in processes_detailing_described(root, ref)]


# --- Écriture -----------------------------------------------------------------------------


def with_definitions_id(text: str, key: str) -> str:
    """Le même texte, l'`id` du `bpmn:definitions` remplacé par la clé (ajouté s'il
    manque). Rien d'autre ne change."""
    return with_id(text, "definitions", key, "process_not_bpmn")


def with_process_name(text: str, name: str) -> str:
    """Le même texte, le nom du premier `bpmn:process` remplacé (ajouté s'il manque)."""
    return with_name(text, "process", name, "process_not_bpmn")


def renamed_process(text: str, name: str) -> str:
    """Le même texte, le processus renommé (menu « Renommer… » de la vignette, Gael,
    20/12/2026). Le seul participant, s'il portait le même nom que le processus, suit :
    c'est le libellé de la piscine, qui sinon garderait l'ancien nom. Un participant au
    nom différent, ou plusieurs participants, ne sont pas touchés : ils nomment autre
    chose que le processus."""
    read = parse_process(text)
    out = with_process_name(text, name)
    if read.participants == 1 and attribute_value(out, "participant", "name") == read.name:
        out = with_name(out, "participant", name, "process_not_bpmn")
    return out


def with_description(text: str, description: str) -> str:
    """Le même texte, la description du processus (`bpmn:documentation` du premier
    `bpmn:process`) portée à `description` ; vide : retirée. Un texte qui la porte déjà
    revient tel quel (ticket 000d3a27 : le fichier ne change pas pour rien)."""
    value = description.strip()
    if parse_process(text).description == value:
        return text
    return with_first_text_child(text, "process", "documentation", value, "process_not_bpmn")


def with_detail(text: str, key: str | None, type_slug: str = "") -> str:
    """Le même texte, le premier `bpmn:process` rattaché au processus métier `key`
    (None : rattachement retiré). Seule la balise de l'extension change ; l'espace de
    noms d'urban-bpmn est déclaré sur elle, le reste du fichier est intact. Le
    conteneur créé suit les `documentation` du processus (ordre du schéma BPMN)."""
    return with_reference(
        text, "process", key, type_slug, missing="process_not_bpmn", leading=("documentation",)
    )


def with_tags(text: str, tags: tuple[str, ...]) -> str:
    """Le même texte, les tags du premier `bpmn:process` portés à `tags` (aucun : retirés,
    sans laisser de conteneur vide). Un texte qui les porte déjà revient tel quel : un
    fichier sans tag n'est jamais réécrit pour rien (ticket 7658c23f)."""
    if parse_process(text).tags == (tags or None):
        return text
    return with_urban_tags(
        text, "process", tags, missing="process_not_bpmn", leading=("documentation",)
    )


def stored_tags(root: Path, key: str) -> tuple[str, ...]:
    """Les tags du processus tel qu'écrit ; aucun si le fichier manque ou est illisible
    (le réécrire est justement ce que l'écriture fait)."""
    try:
        return parse_process((root / process_path(key)).read_text(encoding="utf-8")).tags or ()
    except (CartographieError, UnicodeDecodeError, OSError):
        return ()


def stored_description(root: Path, key: str) -> str:
    """La description du processus tel qu'écrit ; vide si le fichier manque ou est
    illisible, comme `stored_tags`. Bug C9 : un enregistrement du dessin sans champ
    `description` garde celle-ci, et non celle du XML de l'éditeur — chargé une fois, il
    porte la description de l'ouverture, ce qui défaisait une description appliquée depuis
    ou écrite ailleurs."""
    try:
        return parse_process((root / process_path(key)).read_text(encoding="utf-8")).description
    except (CartographieError, UnicodeDecodeError, OSError):
        return ""


def new_process_xml(
    key: str, name: str, detail_of: str | None = None, detail_type: str = ""
) -> str:
    """Un processus neuf : un événement de début, dessiné."""
    escaped = escape_attr(name)
    reference = reference_xml(detail_of, detail_type) if detail_of else ""
    extension = (
        f"\n    <bpmn:extensionElements>{reference}</bpmn:extensionElements>" if detail_of else ""
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{BPMN_NS}" xmlns:bpmndi="{BPMNDI_NS}"
    xmlns:dc="{DC_NS}" xmlns:di="{DI_NS}"
    id="{key}" targetNamespace="http://bpmn.io/schema/bpmn" exporter="Ossie Studio">
  <bpmn:process id="Process_1" name="{escaped}" isExecutable="false">{extension}
    <bpmn:startEvent id="StartEvent_1" />
  </bpmn:process>
  <bpmndi:BPMNDiagram id="BPMNDiagram_1">
    <bpmndi:BPMNPlane id="BPMNPlane_1" bpmnElement="Process_1">
      <bpmndi:BPMNShape id="StartEvent_1_di" bpmnElement="StartEvent_1">
        <dc:Bounds x="180" y="160" width="36" height="36" />
      </bpmndi:BPMNShape>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>
"""


# --- Conformité au schéma BPMN 2.0 -----------------------------------------------------------

BPMN_XSD = Path(__file__).parent / "bpmn_xsd" / "BPMN20.xsd"
# Aucune entité, aucun DTD, aucun accès réseau : le fichier est une donnée d'utilisateur.
_SAFE_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
_SCHEMA_ERRORS_SHOWN = 5


@cache
def _bpmn_schema() -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(BPMN_XSD), _SAFE_PARSER))


def check_bpmn_schema(text: str) -> None:
    """Le fichier est-il conforme au schéma officiel BPMN 2.0 (OMG) ? Refus nommé
    « process_schema_invalid » avec les premiers écarts (ligne, message). Les
    extensions des autres outils sont permises par le schéma. Décision de Gael
    (27 novembre) : contrôle du service, donc pour tout écrivain (écran, import,
    agent)."""
    try:
        document = etree.fromstring(text.encode("utf-8"), _SAFE_PARSER)
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise CartographieError("process_unreadable", detail=str(exc)) from None
    schema = _bpmn_schema()
    if schema.validate(document):
        return
    errors = [{"line": e.line, "message": e.message} for e in schema.error_log]
    first = errors[0]
    raise CartographieError(
        "process_schema_invalid",
        detail=f"ligne {first['line']} : {first['message']}",
        line=first["line"],
        errors=errors[:_SCHEMA_ERRORS_SHOWN],
    )


def save_process(
    root: Path,
    key: str,
    text: str,
    *,
    create: bool,
    cat: Catalog | None = None,
    tags: tuple[str, ...] | None = None,
) -> list[Problem]:
    """Écrit un processus (création, import ou enregistrement du composant) : le texte
    tel quel, l'`id` du document aligné sur la clé. Refus nommés (rien n'est écrit) :
    clé invalide, processus déjà présent ou absent, XML illisible ou pas du BPMN, non
    conforme au schéma BPMN 2.0, dessin absent, référence vers une clé inexistante ou
    d'un mauvais type. Rend les autres
    signalements (aucun aujourd'hui).

    Tags (ticket 7658c23f) : `tags` donnés (l'agent, contrôlés avant) sont écrits ; sinon
    un texte qui n'en porte pas garde ceux du fichier. Avant sa 0.5.1, urban-bpmn retirait
    `urban:tags` à l'ouverture ; depuis, il rend les tags tels qu'ils étaient à l'ouverture,
    et un tag retiré entre-temps par la fenêtre Propriétés reviendrait : les routes de
    l'éditeur passent donc toujours les tags du fichier."""
    cat = cat or catalog()
    if not is_valid_key(key):
        raise CartographieError("process_key_invalid", key=key)
    path = process_path(key)
    exists = (root / path).exists()
    if create and exists:
        raise CartographieError("process_exists", status=409, key=key)
    if not create and not exists:
        raise CartographieError("process_not_found", status=404, key=key)
    parsed = parse_process(text)  # illisible ou pas du BPMN : refusé avec son message
    if tags is not None:
        text = with_tags(text, tags)
    elif parsed.tags is None and exists and (kept := stored_tags(root, key)):
        text = with_tags(text, kept)
    text = with_definitions_id(_split_reference_keys(text), key)
    process = parse_process(text)
    check_bpmn_schema(text)
    problems = check_process(process, path, key, read_cartographie(root, cat), cat)
    if problems:
        raise CartographieError("process_invalid", problems=problems, key=key)
    # Règle de sécurité (ticket cfe61975) : jamais à travers un lien symbolique du dépôt —
    # le fichier, ou un dossier parent lié, ferait écrire hors de la vue (`plain_path`).
    target = plain_path(root, root / path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return []


# Une référence dont la clé est écrite `type/CLÉ` (l'outil d'un objet dont la clé seule
# serait ambiguë : le composant recopie l'identifiant de l'outil) : la clé reprend sa
# forme seule, le type reste dans son attribut (ticket 421832ee).
_TYPED_KEY = re.compile(
    r"(<(?:[A-Za-z_][\w.-]*:)?reference\b[^>]*?\scle\s*=\s*[\"'])"
    r"([a-z0-9]+(?:-[a-z0-9]+)*)/([A-Z0-9]+(?:-[A-Z0-9]+)*)(?=[\"'])"
)


def _split_reference_keys(text: str) -> str:
    """Le même texte, chaque clé `type/CLÉ` d'une référence typée remise en clé seule
    (une référence sans attribut `type` garde sa forme : elle se lit quand même)."""

    def fix(match: re.Match[str]) -> str:
        tag_end = text.find(">", match.end())
        typed = re.search(r"\stype\s*=", text[match.start() : tag_end])
        return match.group(1) + match.group(3) if typed else match.group(0)

    return _TYPED_KEY.sub(fix, text)


def delete_process(root: Path, key: str) -> None:
    """Supprime le fichier d'un processus ; jamais les objets rattachés."""
    if not is_valid_key(key):
        raise CartographieError("process_not_found", status=404, key=key)
    # Un dossier lié ferait supprimer le fichier de même nom hors de la vue (cfe61975).
    path = plain_path(root, root / process_path(key))
    if not path.is_file():
        raise CartographieError("process_not_found", status=404, key=key)
    path.unlink()


# --- Aperçu d'une vignette ------------------------------------------------------------------


def _preview_kind(kind: str) -> str:
    """La nature simplifiée d'une forme, pour l'aperçu (et ses symboles)."""
    if kind == "participant":
        return "pool"
    if kind == "lane":
        return "lane"
    if kind.endswith("Event"):
        return "event"
    if kind.endswith("Gateway"):
        return "gateway"
    if kind in ("dataObjectReference", "dataStoreReference", "dataObject"):
        return "data"
    if kind in FLOW_NODES:
        return "task"
    return "other"


def preview(process: Process, space: Cartographie) -> dict[str, Any]:
    """L'aperçu du dessin : les formes (géométrie, nature simplifiée, libellé — le nom
    à jour pour un élément rattaché) et les liens (leurs points)."""
    by_element = {r.element: r for r in process.references}

    def label(shape: Shape) -> str:
        ref = by_element.get(shape.element)
        found = space.find(resolve_reference(space, ref)) if ref else None
        return found[1].name if found else shape.name

    return {
        "boxes": [
            {
                "x": s.x,
                "y": s.y,
                "l": s.width,
                "h": s.height,
                "kind": _preview_kind(s.kind),
                "label": label(s),
            }
            for s in process.shapes
        ],
        "links": [{"points": [list(p) for p in e.points]} for e in process.edges if e.points],
    }
