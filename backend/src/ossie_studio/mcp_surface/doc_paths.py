"""Les chemins d'opération de `patch_document` (ticket 10cc4ed6) : JSONPath pour un
document YAML/JSON, XPath pour un processus BPMN (Gael : « le JSONPath ne s'applique
pas, mais dans ce cas précis il faut mettre en xmlpath »).

Règle commune : un chemin d'opération désigne **exactement un nœud** (sauf `add`, qui
désigne la place d'un nœud nouveau). Zéro ou plusieurs nœuds, c'est une erreur
explicite. Opérations :

- `set` : remplace la valeur d'un nœud qui existe ;
- `add` : ajoute un membre absent d'un objet, insère dans un tableau (indice, ou
  l'indice qui suit le dernier pour ajouter à la fin) ; en XPath, ajoute un élément
  enfant (fragment XML) ou un attribut absent (`…/@nom`) ;
- `remove` : retire un nœud qui existe.

JSONPath : la forme « singulière » de la RFC 9535 (noms et indices : `$.a.b[0]['c d']`),
la seule qui désigne un nœud et un seul. XPath 1.0 (lxml), préfixes `bpmn:`, `bpmndi:`,
`dc:`, `di:`, `urban:` et ceux déclarés par le document ; le fichier est relu et réécrit
par lxml, qui garde préfixes, commentaires et extensions.

Un XPath vient de l'appelant et lxml l'évalue sans limite (ticket 87a9b736) : sa longueur
est bornée, aucune fonction d'extension n'est admise, et son coût est estimé avant
l'évaluation (`xpath_cost`), cumulé sur toutes les opérations d'un appel.
"""

from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass
from typing import Any, Literal

from lxml import etree

from ossie_studio.mcp_surface import xpath_cost

Op = Literal["set", "add", "remove"]
# Longueur d'un chemin d'opération, JSONPath ou XPath : un chemin qui désigne un nœud tient
# en quelques dizaines de caractères ; au-delà, il n'est ni lu ni évalué.
MAX_PATH_LENGTH = 1000
# Coût estimé des XPath de tout un appel, en nœuds parcourus (`xpath_cost`). Mesuré : de
# l'ordre d'une seconde de calcul au pire ; deux cents opérations ordinaires sur un document
# de la taille maximale par défaut en consomment moins du tiers.
MAX_XPATH_COST = 60_000_000

_SEGMENT = re.compile(r"\.([A-Za-z_][A-Za-z0-9_-]*)|\[(-?\d+)\]|\['([^']+)'\]|\[\"([^\"]+)\"\]")


class PathError(Exception):
    """Une opération impossible : le code et la raison, en français."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.index = -1  # le rang de l'opération en cause


@dataclass(frozen=True)
class Operation:
    op: Op
    path: str
    value: Any = None


# --- JSONPath -----------------------------------------------------------------------------


def parse_jsonpath(path: str) -> list[str | int]:
    """`$.a.b[0]['c d']` → ['a', 'b', 0, 'c d'] ; refus `write_jsonpath_invalid` si la
    forme n'est pas une requête singulière."""
    text = path.strip()
    if not text.startswith("$"):
        raise PathError("write_jsonpath_invalid", "Un JSONPath commence par « $ ».")
    pos = 1
    segments: list[str | int] = []
    while pos < len(text):
        m = _SEGMENT.match(text, pos)
        if m is None:
            raise PathError(
                "write_jsonpath_invalid",
                f"JSONPath non lu à partir de « {text[pos:]} » : attendu « .nom », « [indice] » "
                "ou « ['nom'] » (un seul nœud : ni « * », ni « .. », ni filtre).",
            )
        name, index, quoted, double = m.groups()
        segments.append(int(index) if index is not None else (name or quoted or double))
        pos = m.end()
    if not segments:
        raise PathError(
            "write_jsonpath_invalid", "Le document entier ne se modifie pas : « $ » seul."
        )
    return segments


def _step(node: Any, seg: str | int, where: str) -> Any:
    if isinstance(seg, int):
        if not isinstance(node, list):
            raise PathError("write_path_not_single", f"{where} n'est pas un tableau.")
        index = seg if seg >= 0 else len(node) + seg
        if not 0 <= index < len(node):
            raise PathError("write_path_not_single", f"{where}[{seg}] n'existe pas (aucun nœud).")
        return node[index]
    if not isinstance(node, dict):
        raise PathError("write_path_not_single", f"{where} n'est pas un objet.")
    if seg not in node:
        raise PathError("write_path_not_single", f"{where}.{seg} n'existe pas (aucun nœud).")
    return node[seg]


def apply_json(document: Any, operations: list[Operation]) -> Any:
    """Applique les opérations sur une copie du document ; la première impossible
    lève PathError (avec son rang dans `index`)."""
    doc = copy.deepcopy(document)
    for i, operation in enumerate(operations):
        try:
            _apply_one(doc, parse_jsonpath(operation.path), operation)
        except PathError as exc:
            exc.index = i
            raise
    return doc


def _apply_one(doc: Any, segments: list[str | int], operation: Operation) -> None:
    node = doc
    where = "$"
    for seg in segments[:-1]:
        node = _step(node, seg, where)
        where += f"[{seg}]" if isinstance(seg, int) else f".{seg}"
    last = segments[-1]
    if isinstance(last, int):
        if not isinstance(node, list):
            raise PathError("write_path_not_single", f"{where} n'est pas un tableau.")
        index = last if last >= 0 else len(node) + last
        if operation.op == "add":
            if not 0 <= index <= len(node):
                raise PathError(
                    "write_path_not_single",
                    f"{where}[{last}] : un ajout se fait à un indice existant ou à la fin "
                    f"({len(node)}).",
                )
            node.insert(index, operation.value)
            return
        if not 0 <= index < len(node):
            raise PathError("write_path_not_single", f"{where}[{last}] n'existe pas (aucun nœud).")
        if operation.op == "remove":
            node.pop(index)
        else:
            node[index] = operation.value
        return
    if not isinstance(node, dict):
        raise PathError("write_path_not_single", f"{where} n'est pas un objet.")
    exists = last in node
    if operation.op == "add":
        if exists:
            raise PathError(
                "write_path_not_single",
                f"{where}.{last} existe déjà : « set » pour le remplacer.",
            )
        node[last] = operation.value
    elif not exists:
        raise PathError(
            "write_path_not_single",
            f"{where}.{last} n'existe pas (aucun nœud)"
            + (" : « add » pour l'ajouter." if operation.op == "set" else "."),
        )
    elif operation.op == "remove":
        del node[last]
    else:
        node[last] = operation.value


# --- XPath (BPMN, DMN) --------------------------------------------------------------------

NAMESPACES = {
    "bpmn": "http://www.omg.org/spec/BPMN/20100524/MODEL",
    "bpmndi": "http://www.omg.org/spec/BPMN/20100524/DI",
    "dc": "http://www.omg.org/spec/DD/20100524/DC",
    "di": "http://www.omg.org/spec/DD/20100524/DI",
    "urban": "https://github.com/gaelgael5/urban-bpmn/schema/1.0",
    # Une icône de séquence (feature b5d89076) : un SVG écrit sans préfixe.
    "svg": "http://www.w3.org/2000/svg",
}
# Le dessin d'une décision DMN : les mêmes espaces de noms de la version 1.2 à la 1.6.
DMN_DC_NS = "http://www.omg.org/spec/DMN/20180521/DC/"
DMN_DI_NS = "http://www.omg.org/spec/DMN/20180521/DI/"
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
# Les caractères que XML 1.0 n'admet pas : contrôles (sauf tabulation et retours à la
# ligne), moitiés de paires UTF-16 isolées, U+FFFE et U+FFFF.
_NOT_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_ATTRIBUTE = re.compile(r"^(.*)/@([A-Za-z_][\w.-]*(?::[A-Za-z_][\w.-]*)?)$")
# lxml fournit des fonctions d'extension (expressions régulières, chaînes, ensembles, dates)
# au préfixe qui désigne un de ces espaces de noms : un XPath n'en reçoit aucun.
_EXTENSION_NAMESPACES = "http://exslt.org/"


class _Scope(dict[str, str]):
    """Les préfixes d'un document, avec ce qui borne les XPath d'un appel : les préfixes
    qu'un XPath peut employer, les mesures du document et le coût déjà consommé."""

    def __init__(self, namespaces: dict[str, str], stats: xpath_cost.DocumentStats) -> None:
        super().__init__(namespaces)
        self.selectable = {
            prefix: uri
            for prefix, uri in namespaces.items()
            if not uri.startswith(_EXTENSION_NAMESPACES)
        }
        self.stats = stats
        self.spent = 0.0
        self._grown = False

    def charge(self, path: str, select: Any) -> None:
        """Compte le coût estimé de ce XPath avant son évaluation par `select` ; refus s'il
        n'est pas lu, ou si l'appel dépasse `MAX_XPATH_COST`."""
        if len(path) > MAX_PATH_LENGTH:
            raise PathError(
                "write_xpath_invalid",
                f"XPath trop long : {len(path)} caractères pour une limite de {MAX_PATH_LENGTH}.",
            )
        try:
            cost = xpath_cost.estimate(
                path,
                self.stats,
                self.selectable,
                count=lambda start: float(select(f"count({start})")),
                afford=MAX_XPATH_COST - self.spent,
            )
        except xpath_cost.XPathRefused as exc:
            raise PathError("write_xpath_invalid", exc.message) from None
        # Écrit pour qu'un coût qui n'est pas un nombre soit refusé.
        if not cost <= MAX_XPATH_COST:
            raise PathError(
                "write_xpath_too_costly",
                "Ce XPath relirait le document trop de fois (prédicats imbriqués qui le "
                "parcourent, axe large suivi depuis beaucoup de nœuds, grand ensemble comparé "
                "ou trié) : désigner le nœud directement, par exemple par son attribut id.",
            )
        self.spent += cost
        if not self.spent <= MAX_XPATH_COST:
            raise PathError(
                "write_xpath_too_costly",
                "Les XPath de cet appel coûtent trop cher ensemble : répartir les opérations "
                "sur plusieurs appels, ou désigner les nœuds par leur attribut id.",
            )

    def grow(self, fragment: Any, source: str) -> None:
        """Un élément va entrer dans le document : les XPath suivants le parcourront."""
        self.stats.grow(fragment, source)
        self._grown = True

    def wrote(self, operation: Operation) -> None:
        """Après une opération : un attribut ou un texte écrit compte dans les mesures."""
        if not self._grown and operation.op != "remove":
            self.stats.wrote(len(str(operation.value)))
        self._grown = False


def _namespaces(root: Any) -> dict[str, str]:
    found = {k: v for k, v in (root.nsmap or {}).items() if k}
    model = etree.QName(root).namespace or ""
    if not ("/spec/DMN/" in model and model.endswith("/MODEL/")):
        return {**found, **NAMESPACES}

    # Une décision DMN (ticket 970e183d) : `dmn:` et `dmndi:` désignent les espaces de noms
    # de sa version, même quand le fichier écrit le modèle sans préfixe (dmn-js). Le dessin
    # garde l'espace de noms qu'il déclare : DMN 1.6 dessine avec le DMNDI de la 1.5.
    # `dc:` et `di:` désignent ceux du dessin DMN, pas ceux du dessin BPMN : ce que le fichier
    # déclare, sous n'importe quel préfixe, sinon ceux de DMN 1.2 à 1.6.
    def declared(suffix: str, default: str) -> str:
        uris = [v for v in found.values() if "/spec/DMN/" in v and v.endswith(suffix)]
        return uris[0] if uris else default

    return {
        **found,
        **NAMESPACES,
        "dmn": model,
        "dmndi": declared("/DMNDI/", model[: -len("MODEL/")] + "DMNDI/"),
        "dc": declared("/DC/", DMN_DC_NS),
        "di": declared("/DI/", DMN_DI_NS),
    }


def _select(root: Any, path: str, namespaces: _Scope) -> list[Any]:
    # Comme `root.xpath`, sans les expressions régulières que lxml y ajoute.
    select = etree.XPathElementEvaluator(root, namespaces=namespaces.selectable, regexp=False)
    try:
        namespaces.charge(path, select)
        result = select(path)
    except (etree.XPathEvalError, etree.XPathSyntaxError) as exc:
        raise PathError("write_xpath_invalid", f"XPath non lu : {exc}.") from None
    if not isinstance(result, list):
        raise PathError(
            "write_xpath_invalid",
            "Le XPath doit désigner un élément, un attribut ou un texte, pas une valeur calculée.",
        )
    return result


def _single(nodes: list[Any], path: str) -> Any:
    if len(nodes) != 1:
        raise PathError(
            "write_path_not_single",
            f"Le XPath « {path} » désigne {len(nodes)} nœud(s) ; il en faut exactement un.",
        )
    return nodes[0]


def _fragment(value: Any, namespaces: _Scope) -> Any:
    """Un fragment XML, avec les préfixes du document."""
    if not isinstance(value, str) or not value.strip():
        raise PathError("write_xpath_value_invalid", "La valeur d'un élément est un fragment XML.")
    declared = " ".join(f'xmlns:{k}="{v}"' for k, v in namespaces.items())
    try:
        holder = etree.fromstring(f"<holder {declared}>{value}</holder>".encode(), _PARSER)
    except etree.XMLSyntaxError as exc:
        raise PathError("write_xpath_value_invalid", f"Fragment XML mal formé : {exc}.") from None
    children = list(holder)
    if len(children) != 1:
        raise PathError(
            "write_xpath_value_invalid", "La valeur d'un élément est un seul élément XML."
        )
    namespaces.grow(children[0], value)
    return children[0]


def apply_xml(text: str, operations: list[Operation]) -> str:
    """Applique les opérations sur le XML ; rend le XML réécrit par lxml."""
    try:
        root = etree.fromstring(text.encode("utf-8"), _PARSER)
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise PathError("carto_process_unreadable", f"XML mal formé : {exc}.") from None
    namespaces = _Scope(_namespaces(root), xpath_cost.measure(root, text))
    for i, operation in enumerate(operations):
        try:
            try:
                _apply_xml_one(root, operation, namespaces)
            except (ValueError, TypeError, etree.LxmlError) as exc:
                # Ce que lxml refuse et qu'aucun contrôle ci-dessous n'a prévu : un refus
                # nommé, jamais une erreur interne.
                raise PathError(
                    "write_xpath_invalid", f"Opération refusée sur ce nœud XML : {exc}."
                ) from None
        except PathError as exc:
            exc.index = i
            raise
        namespaces.wrote(operation)
    return _rendered(root, text)


def _rendered(root: Any, source: str) -> str:
    """Le document entier : la déclaration XML de lxml, puis ce qui précède l'élément
    racine tel que le fichier l'écrit (DOCTYPE, commentaires, instructions de traitement ;
    aucune opération n'y touche), l'élément racine, et les commentaires et instructions
    placés après lui, chacun sur sa ligne."""
    declaration = etree.tostring(root.getroottree(), xml_declaration=True, encoding="UTF-8")
    declaration = declaration[: declaration.index(b"?>") + 2]
    # Le DOCTYPE est recopié du fichier : lxml ne l'écrit pas quand son nom porte un
    # préfixe (`<!DOCTYPE bpmn:definitions>`), et ses entités restent ainsi telles quelles.
    prolog = _prolog(source).encode("utf-8")
    parts = [
        etree.tostring(node, encoding="UTF-8", with_tail=False)
        for node in (root, *root.itersiblings())
    ]
    return b"\n".join([declaration, *([prolog] if prolog else []), *parts]).decode("utf-8") + "\n"


def _prolog(source: str) -> str:
    """Ce qui sépare la déclaration XML de l'élément racine, sans les blancs du début et
    de la fin. Le fichier a déjà été lu par lxml : il est bien formé."""
    text = source.removeprefix("\ufeff")
    position = 0
    if re.match(r"<\?xml[\s?]", text):
        position = text.index("?>") + 2
    begin = position
    while True:
        while position < len(text) and text[position].isspace():
            position += 1
        if text.startswith("<!--", position):
            position = text.index("-->", position + 4) + 3
        elif text.startswith("<?", position):
            position = text.index("?>", position + 2) + 2
        elif text.startswith("<!DOCTYPE", position):
            position = _doctype_end(text, position + 9)
        else:
            return text[begin:position].strip()


def _doctype_end(text: str, position: int) -> int:
    """La fin du DOCTYPE qui commence avant `position` : son `>` hors des guillemets, des
    commentaires, des instructions et des crochets du sous-ensemble interne."""
    depth = 0
    while True:
        char = text[position]
        if char in "\"'":
            position = text.index(char, position + 1) + 1
        elif text.startswith("<!--", position):
            position = text.index("-->", position + 4) + 3
        elif text.startswith("<?", position):
            position = text.index("?>", position + 2) + 2
        else:
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
            elif char == ">" and depth == 0:
                return position + 1
            position += 1


def _text_value(value: Any) -> str:
    """La valeur d'un attribut ou d'un texte : un texte, ou un nombre écrit tel quel. Une
    valeur absente, un booléen, une liste ou un objet sont refusés : rien n'est converti.
    Un caractère que XML n'admet pas est refusé, jamais retiré."""
    if isinstance(value, str):
        forbidden = _NOT_XML.search(value)
        if forbidden is not None:
            raise PathError(
                "write_xpath_value_invalid",
                "La valeur contient un caractère que XML n'admet pas "
                f"(U+{ord(forbidden.group()):04X}, position {forbidden.start() + 1}) : "
                "le retirer de la valeur.",
            )
        return value
    if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
        return str(value)
    raise PathError(
        "write_xpath_value_invalid",
        "La valeur d'un attribut ou d'un texte est un texte (un nombre est écrit tel quel) ; "
        f"reçu : {_kind(value)}.",
    )


def _kind(value: Any) -> str:
    if value is None:
        return "aucune valeur"
    if isinstance(value, bool):
        return "un booléen"
    if isinstance(value, list):
        return "une liste"
    if isinstance(value, dict):
        return "un objet"
    return "un nombre non fini" if isinstance(value, float) else type(value).__name__


def _qualified(name: str, namespaces: dict[str, str]) -> str:
    if ":" in name:
        prefix, local = name.split(":", 1)
        if prefix not in namespaces:
            raise PathError("write_xpath_invalid", f"Préfixe inconnu « {prefix} ».")
        return f"{{{namespaces[prefix]}}}{local}"
    return name


# Un commentaire, une instruction de traitement ou une référence d'entité : lxml les range
# parmi les éléments, mais ils n'ont ni enfant ni attribut.
_CONTENT_ONLY = (etree._Comment, etree._ProcessingInstruction, etree._Entity)


def _is_element(node: Any) -> bool:
    return isinstance(node, etree._Element) and not isinstance(node, _CONTENT_ONLY)


def _set_attribute(owner: Any, name: str, value: Any) -> None:
    text = _text_value(value)
    try:
        owner.set(name, text)
    except ValueError as exc:
        raise PathError("write_xpath_invalid", f"Nom d'attribut refusé : {exc}.") from None


def _apply_content_only(node: Any, operation: Operation) -> None:
    """Un commentaire ou une instruction de traitement se retire ; il ne reçoit pas
    d'enfant et ne se remplace pas. Hors de l'élément racine, il ne se modifie pas."""
    parent = node.getparent()
    if parent is None:
        raise PathError(
            "write_xpath_invalid",
            "Un commentaire ou une instruction placé hors de l'élément racine ne se modifie pas.",
        )
    if operation.op != "remove":
        raise PathError(
            "write_xpath_invalid",
            "Un commentaire ou une instruction de traitement n'a pas d'enfant et ne se "
            "remplace pas : « remove » seulement, ou désigner un élément.",
        )
    # lxml retire le texte qui suit le nœud avec lui : un texte qui n'est pas qu'un blanc
    # reste à sa place.
    tail = node.tail
    if tail and not tail.isspace():
        previous = node.getprevious()
        if previous is not None:
            previous.tail = (previous.tail or "") + tail
        else:
            parent.text = (parent.text or "") + tail
    parent.remove(node)


def _apply_xml_one(root: Any, operation: Operation, namespaces: _Scope) -> None:
    attribute = _ATTRIBUTE.match(operation.path.strip())
    if operation.op == "add" and attribute:
        owner = _single(_select(root, attribute.group(1), namespaces), attribute.group(1))
        name = _qualified(attribute.group(2), namespaces)
        if not _is_element(owner):
            raise PathError("write_path_not_single", "Un attribut s'ajoute à un élément.")
        if name in owner.attrib:
            raise PathError("write_path_not_single", "Cet attribut existe déjà : « set ».")
        _set_attribute(owner, name, operation.value)
        return
    node = _single(_select(root, operation.path, namespaces), operation.path)
    if isinstance(node, _CONTENT_ONLY):
        _apply_content_only(node, operation)
        return
    if isinstance(node, etree._Element):
        if operation.op == "remove":
            parent = node.getparent()
            if parent is None:
                raise PathError("write_path_not_single", "L'élément racine ne se retire pas.")
            parent.remove(node)
        elif operation.op == "add":
            node.append(_fragment(operation.value, namespaces))
        else:
            parent = node.getparent()
            if parent is None:
                raise PathError("write_path_not_single", "L'élément racine ne se remplace pas.")
            parent.replace(node, _fragment(operation.value, namespaces))
        return
    owner = node.getparent() if hasattr(node, "getparent") else None
    if owner is None:
        raise PathError(
            "write_xpath_invalid", "Le XPath doit désigner un élément, un attribut ou un texte."
        )
    if getattr(node, "is_attribute", False):
        if operation.op == "remove":
            del owner.attrib[node.attrname]
        elif operation.op == "set":
            _set_attribute(owner, node.attrname, operation.value)
        else:
            raise PathError("write_path_not_single", "Cet attribut existe déjà : « set ».")
        return
    if getattr(node, "is_text", False) or getattr(node, "is_tail", False):
        text = "" if operation.op == "remove" else _text_value(operation.value)
        if getattr(node, "is_tail", False):
            owner.tail = text
        else:
            owner.text = text
        return
    raise PathError(
        "write_xpath_invalid", "Le XPath doit désigner un élément, un attribut ou un texte."
    )
