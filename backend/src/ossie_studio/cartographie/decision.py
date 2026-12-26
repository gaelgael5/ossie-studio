"""Format d'une décision DMN de la cartographie (enabler c68594d6, epic « Cartographie —
décisions DMN »). Aligné sur le format d'un processus BPMN (`process.py`, Gael le
30/11 : « ok »).

Une décision = **un fichier XML DMN standard** (DMN 1.2 à 1.6), dessin compris (section
**DMNDI**), rangé dans `cartographie/decisions/<clé en minuscules>.dmn`. La clé suit la
règle des clés de la cartographie (majuscules, chiffres, tirets, unique, figée) ; c'est
l'`id` du `dmn:definitions`. Elle est distincte de la clé de l'objet détaillé : le
fichier ne se nomme jamais d'après elle. Ossie **garde le fichier tel quel** : il le lit
et le contrôle, et n'y change que ce qui doit l'être (l'`id` du document, la référence à
l'objet détaillé), par des retouches ciblées du texte (`xml_text.py`). Une expression
FEEL reste du texte : jamais interprétée, jamais réécrite.

**Lien avec la cartographie** : l'extension des composants `urban-bpmn` et `urban-dmn`,
`<urban:reference cle="…" type="…"/>` dans `extensionElements` (même balise et même
espace de noms, contrat d'urban-dmn) :
- sur `dmn:definitions` : l'**objet détaillé**, dont le type porte `x-details: dmn`
  (facultatif : un fichier importé peut être non rattaché) ;
- sur une `inputData`, une `knowledgeSource`, une `decision` ou un
  `businessKnowledgeModel` : un objet de la cartographie d'un type admis par
  `admitted_archimate` — aujourd'hui tout objet qui n'est pas une relation (ticket
  43d5f5f4, Gael le 05/12 : « par défaut tu mets tous les objets »).
Décision et modèle de connaissance (BKM) se rattachent depuis le ticket 99d61588 (Gael le
05/12 : « quels objets de la carto sont acceptables […] sur une décision, sur un Business
knowledge model ») ; ils restaient avant internes au fichier. Le service de décision et
l'annotation le restent : aucun rattachement.

**Tags gouvernés** (ticket 7658c23f) : `<urban:tags><urban:tag>…</urban:tag></urban:tags>`
dans les `extensionElements` du `dmn:definitions`, à côté de la référence à l'objet
détaillé (forme et raisons dans `xml_text`). Posés par la route des tags
(`diagram_tags`) ou l'agent ; toute autre écriture garde ceux du fichier
(`save_decision`).

Contrôles à la lecture (avec l'élément en cause) : XML illisible (entités refusées) ou
qui n'est pas du DMN ; dessin absent ; `id` du document différent de la clé ; référence
vers une clé inexistante ; objet détaillé dont le type ne porte pas `x-details: dmn` ;
Input Data, Knowledge Source, décision ou BKM rattachés à un objet d'un type non admis
(une relation, tant qu'aucune configuration ne restreint).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException  # type: ignore[import-untyped]
from defusedxml import ElementTree as SafeET

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.file_keys import file_keys, misnamed_files, upper_key
from ossie_studio.cartographie.model import (
    CARTO_DIR,
    DMN,
    is_valid_key,
    object_ref,
    split_ref,
)
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.cartographie.xml_text import (
    URBAN_NS,
    attribute_value,
    escape_attr,
    reference_xml,
    start_tag,
    urban_tags_of,
    with_first_text_child,
    with_id,
    with_name,
    with_reference,
    with_urban_tags,
)
from ossie_studio.repo_files import DiskFiles, RepoFiles
from ossie_studio.tree_guard import plain_path

DECISIONS_DIR = f"{CARTO_DIR}/decisions"
# Ce qu'écrit une décision neuve (DMN 1.5, comme l'éditeur d'Apache KIE).
DMN15_NS = "https://www.omg.org/spec/DMN/20230324/MODEL/"
DMNDI15_NS = "https://www.omg.org/spec/DMN/20230324/DMNDI/"
DC_NS = "http://www.omg.org/spec/DMN/20180521/DC/"
DI_NS = "http://www.omg.org/spec/DMN/20180521/DI/"
DECISION_SUFFIX = ".dmn"
# Les espaces de noms du modèle DMN, par version (1.2 à 1.6). L'éditeur urban-dmn
# (ticket 370d1409) enregistre en DMN 1.6, avec le dessin DMNDI de la 1.5.
DMN_NAMESPACES = {
    "http://www.omg.org/spec/DMN/20180521/MODEL/": "1.2",
    "https://www.omg.org/spec/DMN/20191111/MODEL/": "1.3",
    "https://www.omg.org/spec/DMN/20211108/MODEL/": "1.4",
    "https://www.omg.org/spec/DMN/20230324/MODEL/": "1.5",
    "https://www.omg.org/spec/DMN/20240513/MODEL/": "1.6",
}

# Les éléments DMN qui se rattachent à un objet (nature `Reference.kind`) ; les mêmes que
# les natures `ReferencedKind` du composant urban-dmn (1.0.0), qui y affiche « Rattacher ».
ATTACHABLE_KINDS = ("input_data", "knowledge_source", "decision", "business_knowledge_model")


def admitted_archimate(kind: str, space: Cartographie | None = None) -> frozenset[str] | None:
    """**Le** point d'entrée des types ArchiMate admis pour un élément DMN rattachable
    (`ATTACHABLE_KINDS`) : None veut dire « tous les objets » (pas les relations).
    Ticket 43d5f5f4, Gael le 05/12 : « par défaut tu mets tous les objets ».
    L'ancienne table figée (objets métier/de données, contraintes/principes/
    représentations) laissait la boîte à outils vide dans une cartographie sans ces types.
    L'écran « Personnalisation des diagrammes DMN » (ticket 78636c31) y est branché
    (`space.dmn`, `dmn_settings.py`) : boîte à outils, fenêtre « Rattacher », grille de
    propriétés et contrôle d'enregistrement passent tous par cette fonction, pour qu'une
    restriction s'applique partout à la fois. Élément sans réglage : tous les objets."""
    if kind not in ATTACHABLE_KINDS:
        return frozenset()
    return space.dmn.admitted.get(kind) if space is not None else None


def _is_relation(space: Cartographie, target: str, cat: Catalog | None = None) -> bool:
    base = (cat or catalog()).get(space.archimate(target) or "")
    return base is not None and base.is_relation


def is_admitted(space: Cartographie, kind: str, target: str, cat: Catalog | None = None) -> bool:
    """L'objet `target` (`type/CLÉ`) peut-il être désigné par un élément de cette nature ?
    Une relation ne l'est jamais : elle n'est pas un objet qu'on pose dans un dessin."""
    admitted = admitted_archimate(kind, space)
    archimate = space.archimate(target) or ""
    base = (cat or catalog()).get(archimate)
    if base is not None and base.is_relation:
        return False
    return admitted is None or archimate in admitted


# Un élément rattaché, selon sa nature (nom local DMN).
_KINDS = {
    "definitions": "definitions",
    "inputData": "input_data",
    "knowledgeSource": "knowledge_source",
    "decision": "decision",
    "businessKnowledgeModel": "business_knowledge_model",
}
# Ce que compte une vignette (noms locaux DMN).
_COUNTED = {
    "decision": "decisions",
    "inputData": "inputs",
    "knowledgeSource": "sources",
    "businessKnowledgeModel": "knowledge_models",
    "decisionTable": "tables",
}


def decision_path(key: str) -> str:
    return f"{DECISIONS_DIR}/{key.lower()}{DECISION_SUFFIX}"


def _local(tag: str) -> tuple[str, str]:
    """(espace de noms, nom local) d'une balise `{ns}nom`."""
    if tag.startswith("{"):
        ns, _, name = tag[1:].partition("}")
        return ns, name
    return "", tag


# --- Lecture ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reference:
    """Un élément de la décision rattaché à un objet Ossie."""

    element: str  # id DMN de l'élément
    # definitions | input_data | knowledge_source | decision | business_knowledge_model | other
    kind: str
    name: str  # nom porté par le XML (la source reste l'objet Ossie)
    key: str
    type: str = ""  # slug du type de l'espace, tel que l'extension le garde

    @property
    def designation(self) -> str:
        """L'objet désigné : `type/CLÉ`, ou la clé seule sans type."""
        return object_ref(self.type, self.key) if self.type else self.key


@dataclass(frozen=True)
class Shape:
    """Une forme du dessin (`dmndi:DMNShape`) : géométrie et nature."""

    element: str
    kind: str  # nom local de l'élément DMN dessiné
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
class Decision:
    """Ce qu'Ossie lit d'un fichier DMN : identité, version, rattachements, nombres,
    dessin."""

    id: str  # id du dmn:definitions
    name: str
    version: str  # 1.2 à 1.6
    references: list[Reference] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    shapes: list[Shape] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    input_ids: list[str] = field(default_factory=list)
    # La `description` du `dmn:definitions` (ticket 000d3a27) : la forme du standard,
    # lue et écrite aussi par les autres outils DMN (urban-dmn la montre dans les
    # propriétés du modèle).
    description: str = ""
    # Les tags gouvernés (ticket 7658c23f), rangés dans les `extensionElements` du
    # `dmn:definitions` (`xml_text.with_urban_tags`). None : le fichier n'en donne pas.
    tags: tuple[str, ...] | None = None

    @property
    def has_diagram(self) -> bool:
        return bool(self.shapes)

    @property
    def unattached_inputs(self) -> int:
        """Les données d'entrée qui ne désignent aucun objet de la cartographie."""
        attached = {r.element for r in self.references if r.kind == "input_data"}
        return len([i for i in self.input_ids if i not in attached])

    @property
    def detail_reference(self) -> Reference | None:
        """La référence à l'objet détaillé (sur `dmn:definitions`)."""
        return next((r for r in self.references if r.kind == "definitions"), None)

    @property
    def detail_of(self) -> str | None:
        reference = self.detail_reference
        return reference.key if reference is not None else None

    def detail_in(self, space: Cartographie) -> str | None:
        """L'objet détaillé (`type/CLÉ`), trouvé dans la cartographie."""
        reference = self.detail_reference
        return resolve_reference(space, reference) if reference is not None else None


def resolve_reference(space: Cartographie, reference: Reference) -> str | None:
    """L'objet (`type/CLÉ`) qu'une référence désigne : par son type et sa clé ; à défaut,
    par sa clé seule si elle n'existe que dans un type (comme le BPMN)."""
    return space.resolve(reference.designation) or space.resolve(reference.key)


def _reference_of(element: Element, model_ns: str) -> tuple[str, str] | None:
    for child in element:
        if _local(child.tag) != (model_ns, "extensionElements"):
            continue
        for value in child:
            if _local(value.tag) == (URBAN_NS, "reference") and value.get("cle"):
                type_slug, key = split_ref(str(value.get("cle")))
                return key, str(value.get("type") or type_slug or "")
    return None


def parse_decision(text: str) -> Decision:
    """Lit un fichier DMN. Lève CartographieError « decision_unreadable » (XML illisible
    ou entités, avec le message de l'analyseur) ou « decision_not_dmn »."""
    try:
        root = SafeET.fromstring(text)
    except (ParseError, DefusedXmlException) as exc:
        raise CartographieError("decision_unreadable", detail=str(exc)) from None
    model_ns, local = _local(root.tag)
    if local != "definitions" or model_ns not in DMN_NAMESPACES:
        raise CartographieError("decision_not_dmn", detail=root.tag)
    decision = Decision(
        id=str(root.get("id") or ""),
        name=str(root.get("name") or ""),
        version=DMN_NAMESPACES[model_ns],
        counts={name: 0 for name in _COUNTED.values()},
    )
    described = next((c for c in root if _local(c.tag) == (model_ns, "description")), None)
    if described is not None:
        decision.description = "".join(described.itertext()).strip()
    extension = next((c for c in root if _local(c.tag) == (model_ns, "extensionElements")), None)
    decision.tags = urban_tags_of(extension)
    names: dict[str, tuple[str, str]] = {}  # id -> (nature, nom)
    for element in root.iter():
        ns, name = _local(element.tag)
        if ns != model_ns:
            continue
        element_id = str(element.get("id") or "")
        if element_id:
            names[element_id] = (name, str(element.get("name") or ""))
        if name in _COUNTED:
            decision.counts[_COUNTED[name]] += 1
        if name == "inputData":
            decision.input_ids.append(element_id)
        found = _reference_of(element, model_ns)
        if found is not None:
            decision.references.append(
                Reference(
                    element_id,
                    _KINDS.get(name, "other"),
                    str(element.get("name") or ""),
                    found[0],
                    found[1],
                )
            )
    for drawn in root.iter():
        ns, name = _local(drawn.tag)
        if "/DMNDI/" not in ns or name not in ("DMNShape", "DMNEdge"):
            continue
        # `dmnElementRef` est un QName : l'élément d'un modèle importé garde son préfixe.
        target = str(drawn.get("dmnElementRef") or "").rsplit(":", 1)[-1]
        if name == "DMNShape":
            bounds = next((c for c in drawn if _local(c.tag)[1] == "Bounds"), None)
            if bounds is None:
                continue
            kind, label = names.get(target, ("", ""))
            decision.shapes.append(
                Shape(
                    target,
                    kind,
                    label,
                    _number(bounds.get("x")),
                    _number(bounds.get("y")),
                    _number(bounds.get("width")),
                    _number(bounds.get("height")),
                )
            )
        else:
            points = tuple(
                (_number(w.get("x")), _number(w.get("y")))
                for w in drawn
                if _local(w.tag)[1] == "waypoint"
            )
            decision.edges.append(Edge(target, points))
    return decision


def _number(value: str | None) -> float:
    try:
        number = float(value) if value is not None else 0.0
    except ValueError:
        return 0.0
    # Ticket 9fd73cf5 : `NaN`, `INF` ou `1e999` (admis par le XSD) rendaient l'aperçu
    # impossible à écrire en JSON (liste des décisions en 500) ; repli à 0 comme pour une
    # valeur illisible, le fichier reste intact. Même repli dans `process._number`.
    return number if math.isfinite(number) else 0.0


def check_decision(decision: Decision, path: str, key: str, space: Cartographie) -> list[Problem]:
    """Les contrôles d'une décision contre la cartographie de la branche."""
    problems: list[Problem] = []

    def add(code: str, detail: str = "", where: str = "") -> None:
        problems.append(Problem(path, code, detail, field=where))

    if not decision.has_diagram:
        add("decision_no_diagram")
    if decision.id != key:
        add("decision_id_mismatch", decision.id, "definitions")
    for ref in decision.references:
        target = resolve_reference(space, ref)
        if target is None:
            add("decision_reference_unknown", ref.key, ref.element)
            continue
        # Le type de l'objet détaillé accepte le DMN (`dmn` dans `x-details`, ticket 2e089666).
        if ref.kind == "definitions" and DMN not in space.details(target):
            add("decision_detail_not_dmn", ref.key, ref.element)
        if ref.kind in ATTACHABLE_KINDS and not is_admitted(space, ref.kind, target):
            # Une relation n'est jamais posée : refus (`_not_allowed`). Un objet que seul le
            # réglage « Personnalisation des diagrammes DMN » n'admet plus : avertissement
            # (`_not_admitted`), l'enregistrement passe (Gael, 06/12/2026, « oui » à
            # « enregistrer quand même, avec un avertissement »).
            code = "not_allowed" if _is_relation(space, target) else "not_admitted"
            add(f"decision_{ref.kind}_{code}", ref.key, ref.element)
    return problems


# Avertissements : signalés à la lecture, ils ne refusent pas l'enregistrement.
WARNING_CODES = frozenset(f"decision_{kind}_not_admitted" for kind in ATTACHABLE_KINDS)


@dataclass
class DecisionRead:
    key: str
    path: str
    decision: Decision | None
    problems: list[Problem]


def list_decisions(root: Path) -> list[str]:
    """Les clés des décisions de la branche (d'après le nom de leur fichier)."""
    return decision_keys(DiskFiles(root))


def decision_keys(files: RepoFiles) -> list[str]:
    """`list_decisions`, lu par `files` (la copie de travail ou l'index des documents)."""
    # Un fichier au nom qui ne mène pas à une clé valide est écarté (défaut D7) :
    # `misnamed_decision_files` le donne à la validation.
    return file_keys(files, DECISIONS_DIR, DECISION_SUFFIX, upper_key, decision_path)


def misnamed_decision_files(files: RepoFiles) -> list[str]:
    """Les fichiers du dossier dont le nom ne donne pas une clé qui mène à eux."""
    return misnamed_files(files, DECISIONS_DIR, DECISION_SUFFIX, upper_key, decision_path)


def decision_summary(text: str) -> dict[str, Any]:
    """Ce que la liste des décisions montre d'un fichier DMN (calculé une fois, gardé
    par l'index) : lisible ou non, et pour une décision lisible son nom, sa version,
    l'objet qu'elle détaille, la présence du dessin et ses nombres."""
    try:
        decision = parse_decision(text)
    except CartographieError:
        return {"readable": False}
    return {
        "readable": True,
        "name": decision.name,
        "version": decision.version,
        "detail_of": decision.detail_of,
        "has_diagram": decision.has_diagram,
        "unattached_inputs": decision.unattached_inputs,
        **decision.counts,
        # La description (ticket feb1dd99) et les tags (ticket 7658c23f) : le texte que la
        # recherche globale cherche, gardés par l'index (INDEXER_VERSION 38) pour ne pas
        # relire le fichier à chaque recherche. La liste ne les montre pas.
        "description": decision.description,
        "tags": list(decision.tags or ()),
    }


def read_decision(root: Path, key: str, space: Cartographie | None = None) -> DecisionRead:
    """Lit une décision avec ses contrôles. Refus nommé « decision_not_found »."""
    path = decision_path(key)
    file = root / path
    if not is_valid_key(key) or not file.is_file():
        raise CartographieError("decision_not_found", status=404, key=key)
    try:
        decision = parse_decision(file.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        return DecisionRead(key, path, None, [Problem(path, "decision_unreadable", str(exc))])
    except CartographieError as exc:
        detail = str(exc.detail.get("detail", ""))
        return DecisionRead(key, path, None, [Problem(path, exc.code, detail)])
    space = space if space is not None else read_cartographie(root)
    problems = check_decision(decision, path, key, space)
    return DecisionRead(key, path, decision, sorted(set(problems)))


def referenced_objects(decision: Decision, space: Cartographie) -> list[dict[str, Any]]:
    """Les objets que la décision référence, **noms à jour** : ce que reçoit le
    composant à l'ouverture (`references`) pour remettre les noms des éléments.

    Une entrée par objet, désigné par son type et sa clé : urban-dmn 3.1.0 apparie un
    élément à l'objet de même type ET de même clé, comme urban-bpmn (ticket 0527421d).
    La voie (a) de ce ticket, qui taisait une clé rattachée à deux types, est retirée."""
    out: dict[str, dict[str, Any]] = {}
    for ref in decision.references:
        found = space.find(resolve_reference(space, ref))
        if found is not None:
            objects = [found[1]]
        elif not ref.type:
            # Une référence sans type (fichier ancien) dont la clé existe dans plusieurs
            # types ne désigne rien. Le composant complète une telle référence par l'objet
            # de `references` de même clé quand il est seul : sans les autres, il
            # prendrait celui qu'un autre élément rattache par son type. On les envoie
            # tous, pour qu'il ne devine pas.
            objects = [space.objects[r][1] for r in space.keys_of(ref.key)]
        else:
            continue
        for obj in objects:
            out.setdefault(obj.ref, {"cle": obj.key, "nom": obj.name, "type": obj.type})
    return list(out.values())


def decisions_detailing_described(
    root: Path, ref: str, space: Cartographie | None = None
) -> list[tuple[str, str]]:
    """Les décisions DMN (clé, description) qui détaillent un objet (`type/CLÉ`). La
    description vient de la lecture qui trouve le rattachement : aucune lecture de plus
    pour la fiche (ticket 000d3a27).
    `space` : la cartographie déjà lue par l'appelant (la fiche d'un objet la lit une fois
    pour toutes ses recherches) ; relue ici sinon."""
    space = space if space is not None else read_cartographie(root)
    wanted = space.resolve(ref) or ref
    out = []
    for decision_key in list_decisions(root):
        try:
            text = (root / decision_path(decision_key)).read_text(encoding="utf-8")
            decision = parse_decision(text)
            if decision.detail_in(space) == wanted:
                out.append((decision_key, decision.description))
        except (CartographieError, UnicodeDecodeError):
            continue
    return out


def decisions_detailing(root: Path, ref: str) -> list[str]:
    """Les décisions DMN qui détaillent un objet (`type/CLÉ`)."""
    return [key for key, _description in decisions_detailing_described(root, ref)]


# --- Écriture -----------------------------------------------------------------------------


def with_definitions_id(text: str, key: str) -> str:
    """Le même texte, l'`id` du `dmn:definitions` remplacé par la clé (ajouté s'il
    manque). Rien d'autre ne change."""
    return with_id(text, "definitions", key, "decision_not_dmn")


def with_description(text: str, description: str) -> str:
    """Le même texte, la description de la décision (`description` du `dmn:definitions`)
    portée à `description` ; vide : retirée. Un texte qui la porte déjà revient tel quel
    (ticket 000d3a27 : le fichier ne change pas pour rien)."""
    value = description.strip()
    if parse_decision(text).description == value:
        return text
    return with_first_text_child(text, "definitions", "description", value, "decision_not_dmn")


def with_tags(text: str, tags: tuple[str, ...]) -> str:
    """Le même texte, les tags du `dmn:definitions` portés à `tags` (aucun : retirés, sans
    laisser de conteneur vide). Un texte qui les porte déjà revient tel quel (ticket
    7658c23f)."""
    if parse_decision(text).tags == (tags or None):
        return text
    return with_urban_tags(
        text, "definitions", tags, missing="decision_not_dmn", leading=("description",)
    )


def stored_tags(root: Path, key: str) -> tuple[str, ...]:
    """Les tags de la décision telle qu'écrite ; aucun si le fichier manque ou est
    illisible."""
    try:
        return parse_decision((root / decision_path(key)).read_text(encoding="utf-8")).tags or ()
    except (CartographieError, UnicodeDecodeError, OSError):
        return ()


def with_detail(text: str, key: str | None, type_slug: str = "") -> str:
    """Le même texte, le `dmn:definitions` rattaché à l'objet détaillé `key` (None :
    rattachement retiré). Seule la référence change ; le conteneur créé suit la
    `description` du document (ordre du schéma DMN)."""
    return with_reference(
        text, "definitions", key, type_slug, missing="decision_not_dmn", leading=("description",)
    )


def save_decision(
    root: Path, key: str, text: str, *, create: bool, tags: tuple[str, ...] | None = None
) -> list[Problem]:
    """Écrit une décision (création, import ou enregistrement de l'éditeur) : le texte
    tel quel, l'`id` du document aligné sur la clé. Refus nommés (rien n'est écrit) :
    clé invalide, décision déjà présente ou absente, XML illisible ou pas du DMN, dessin
    absent, référence vers une clé inexistante ou vers une relation. Un objet que le
    réglage DMN n'admet plus n'est qu'un avertissement (`WARNING_CODES`), relu ensuite.

    Tags (ticket 7658c23f) : `tags` donnés (l'agent, contrôlés avant) sont écrits ; sinon
    un texte qui n'en porte pas garde ceux du fichier. La route de l'éditeur retire ceux
    qu'il rend (`cartographie_decisions`) : urban-dmn garde les extensions telles qu'à
    l'ouverture, et rendrait des tags changés depuis dans « Propriétés »."""
    if not is_valid_key(key):
        raise CartographieError("decision_key_invalid", key=key)
    path = decision_path(key)
    exists = (root / path).exists()
    if create and exists:
        raise CartographieError("decision_exists", status=409, key=key)
    if not create and not exists:
        raise CartographieError("decision_not_found", status=404, key=key)
    parsed = parse_decision(text)  # illisible ou pas du DMN : refusé avec son message
    if tags is not None:
        text = with_tags(text, tags)
    elif parsed.tags is None and exists and (kept := stored_tags(root, key)):
        text = with_tags(text, kept)
    text = with_definitions_id(text, key)
    problems = check_decision(parse_decision(text), path, key, read_cartographie(root))
    blocking = [p for p in problems if p.code not in WARNING_CODES]
    if blocking:
        raise CartographieError("decision_invalid", problems=blocking, key=key)
    # Règle de sécurité (ticket cfe61975) : jamais à travers un lien symbolique du dépôt —
    # le fichier, ou un dossier parent lié, ferait écrire hors de la vue (`plain_path`).
    target = plain_path(root, root / path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return []


def delete_decision(root: Path, key: str) -> None:
    """Supprime le fichier d'une décision ; jamais les objets rattachés."""
    if not is_valid_key(key):
        raise CartographieError("decision_not_found", status=404, key=key)
    # Un dossier lié ferait supprimer le fichier de même nom hors de la vue (cfe61975).
    path = plain_path(root, root / decision_path(key))
    if not path.is_file():
        raise CartographieError("decision_not_found", status=404, key=key)
    path.unlink()


# --- Écritures de l'écran -------------------------------------------------------------------


def new_decision_xml(
    key: str, name: str, detail_of: str | None = None, detail_type: str = ""
) -> str:
    """Une décision neuve (DMN 1.5) : une décision portant le nom saisi, dessinée."""
    escaped = escape_attr(name)
    reference = reference_xml(detail_of, detail_type) if detail_of else ""
    extension = f"\n  <extensionElements>{reference}</extensionElements>" if detail_of else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="{DMN15_NS}" xmlns:dmndi="{DMNDI15_NS}"
    xmlns:dc="{DC_NS}" xmlns:di="{DI_NS}"
    id="{key}" name="{escaped}" namespace="https://ossie.studio/dmn/{key.lower()}"
    exporter="Ossie Studio">{extension}
  <decision id="Decision_1" name="{escaped}" />
  <dmndi:DMNDI>
    <dmndi:DMNDiagram id="DMNDiagram_1">
      <dmndi:DMNShape id="DMNShape_Decision_1" dmnElementRef="Decision_1">
        <dc:Bounds x="160" y="100" width="180" height="80" />
      </dmndi:DMNShape>
    </dmndi:DMNDiagram>
  </dmndi:DMNDI>
</definitions>
"""


def with_decision_name(text: str, name: str) -> str:
    """Le même texte, le nom du `dmn:definitions` remplacé (ajouté s'il manque)."""
    return with_name(text, "definitions", name, "decision_not_dmn")


def renamed_decision(text: str, name: str) -> str:
    """Le même texte, la décision renommée (menu « Renommer… » de la vignette, Gael,
    20/12/2026) : le nom du `dmn:definitions`, que montre la vignette. La seule décision
    dessinée, si elle portait le même nom, suit (Gael, 20/12/2026 : même règle que la
    piscine d'un processus) : une décision créée dans Ossie naît sous ce nom, et l'aperçu
    garderait sinon l'ancien. Plusieurs décisions, ou une décision au nom différent, ne
    sont pas touchées : elles nomment autre chose que le fichier."""
    old = attribute_value(text, "definitions", "name")
    out = with_decision_name(text, name)
    if (
        _decision_count(out) == 1
        and old is not None
        and attribute_value(out, "decision", "name") == old
    ):
        out = with_name(out, "decision", name, "decision_not_dmn")
    return out


def _decision_count(text: str) -> int:
    count, start = 0, 0
    while (tag := start_tag(text, "decision", start)) is not None:
        count, start = count + 1, tag.end()
    return count


# --- Aperçu d'une vignette ------------------------------------------------------------------

_PREVIEW_KINDS = {
    "decision": "decision",
    "inputData": "input",
    "knowledgeSource": "source",
    "businessKnowledgeModel": "knowledge",
    "decisionService": "service",
    "textAnnotation": "annotation",
}


def preview(decision: Decision, space: Cartographie) -> dict[str, Any]:
    """L'aperçu du dessin : les formes (géométrie, nature simplifiée, libellé — le nom à
    jour pour un élément rattaché) et les liens (leurs points)."""
    by_element = {r.element: r for r in decision.references}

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
                "kind": _PREVIEW_KINDS.get(s.kind, "other"),
                "label": label(s),
            }
            for s in decision.shapes
        ],
        "links": [{"points": [list(p) for p in e.points]} for e in decision.edges if e.points],
    }
