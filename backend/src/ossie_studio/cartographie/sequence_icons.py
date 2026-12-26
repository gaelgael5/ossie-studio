"""Icônes des participants et écart entre participants d'une séquence (enabler 45ff9e2d,
epic 35d47731 « Séquences : icônes des participants et écart entre participants »).

Le composant `<urban-sequence>` dessine une icône au-dessus d'un participant quand l'hôte
lui donne un catalogue (`icons` : `{ nom: '<svg …>' }`) et que l'annexe porte
`items.<alias>.icon: <nom>` ; il règle l'écart minimal entre deux participants voisins par
`participantGap` (42 px par défaut). Ce module fixe **où Ossie range** ce qu'il lui donne,
et le service qui le lit et l'écrit dans la copie de travail du brouillon. Choix de Gael
du 18/12/2026 :

- **Catalogue** = un jeu de base livré par Ossie (`sequence_icons/`, dessins originaux du
  projet, sous sa licence) + les SVG ajoutés par l'espace, un fichier par icône sous
  `cartographie/sequences/icones/<nom>.svg`. Ceux de l'espace sont versionnés dans le dépôt
  et passent par le brouillon puis la publication (« Git source de vérité » : rien en base).
  À nom égal, l'icône de l'espace prime ; le catalogue le dit (`overrides`).
  Les noms du jeu de base sont **stables** : jamais renommés ni retirés, sinon une séquence
  qui les cite perd son icône.
- **Icône d'un type** : la clé `x-sequence-icon` du schéma du type (`CartoType.sequence_icon`),
  publiée avec lui. Rangée sur le type et non dans le catalogue (« Sur le type, ok ») : un
  seul propriétaire, pas deux icônes qui réclament le même type, et renommer ou supprimer le
  type emporte l'association.
- **Écart** : un réglage de l'espace, `cartographie/personnalisation/sequence.yaml`, à côté
  de celui des diagrammes DMN (`dmn.yaml`), clé `participant_gap` ; et une valeur propre à
  une séquence, la même clé à la racine de son annexe `.extend.yaml` (une clé de l'hôte que
  le composant conserve sans la lire, contrat `annexe.extensible`). La séquence prime sur
  l'espace, l'espace sur la valeur du composant (42, le dessin d'avant l'epic). Jamais dans
  le `.mmd`, qui reste du Mermaid pur. Clés en anglais : règle des fichiers écrits dans le
  dépôt.

Un SVG de l'espace est **refusé à l'écriture** (codes `sequence_icon_*`, rien d'écrit) s'il
porte ce que le composant retirerait au dessin : ce qui est rangé doit être ce qui est
dessiné. C'est aussi la règle de sécurité : un SVG envoyé par une personne est inséré dans
la page des autres, un script ou un gestionnaire d'événement y serait une faille XSS. Un
fichier déposé à la main qui ne passe pas ces règles, ou que rien ne reconnaît dans le
dossier, est signalé à la lecture et laissé en place (jamais supprimé), sans entrer au
catalogue.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element, ParseError

import yaml
from defusedxml import DefusedXmlException  # type: ignore[import-untyped]
from defusedxml import ElementTree as SafeET

from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.model import (
    CARTO_DIR,
    SEQUENCE_ICON_KEY,
    TYPE_SUFFIX,
    TYPES_DIR,
    CartoType,
    is_valid_icon_name,
    parse_type,
    type_path,
)
from ossie_studio.cartographie.sequence import SEQUENCES_DIR, annex_path, parse_annex
from ossie_studio.cartographie.space import read_cartographie, save_type
from ossie_studio.roundtrip import write_yaml
from ossie_studio.tree_guard import plain_path

ICONS_DIR = f"{SEQUENCES_DIR}/icones"
ICON_SUFFIX = ".svg"
BASE_DIR = Path(__file__).with_name("sequence_icons")
ORIGIN_OSSIE, ORIGIN_SPACE = "ossie", "espace"
# Une icône est un petit dessin : 50 Ko laissent de la marge à un SVG exporté d'un outil de
# dessin, sans laisser un fichier lourd alourdir chaque séquence qui le charge.
ICON_MAX_BYTES = 50 * 1024
SVG_NS = "http://www.w3.org/2000/svg"

SETTINGS_PATH = f"{CARTO_DIR}/personnalisation/sequence.yaml"
GAP_KEY = "participant_gap"
# La valeur par défaut du composant (`participantGap`) : sans réglage, le dessin d'avant.
DEFAULT_GAP = 42
# Au-delà, un diagramme de quelques participants ne tient plus à l'écran.
GAP_MAX = 400
GAP_SEQUENCE, GAP_SPACE, GAP_DEFAULT = "sequence", "espace", "defaut"

# Ce qu'un SVG de l'espace ne peut pas porter, par élément (nom local, en minuscules), avec
# un code qui dit pourquoi. `feImage` charge une image comme `<image>`.
_FORBIDDEN_ELEMENTS = {
    "script": "sequence_icon_script",
    "foreignobject": "sequence_icon_foreign_object",
    "image": "sequence_icon_image",
    "feimage": "sequence_icon_image",
}
# Ticket e57d2d63 : les éléments permis, par une liste de ce qui est permis et non plus de
# ce qui est interdit. Les éléments de dessin du SVG (ceux que garde le nettoyage de
# l'écran, `sanitizeSvg`), plus `<use>` et les animations, dont les liens sont contrôlés
# plus bas. Tout autre élément de l'espace de noms SVG (`<discard>`, `<handler>`, un nom
# inventé…) est refusé (`sequence_icon_element_forbidden`).
_SVG_ELEMENTS = frozenset(
    {
        "svg", "a", "altglyph", "altglyphdef", "altglyphitem", "animate", "animatecolor",
        "animatemotion", "animatetransform", "circle", "clippath", "defs", "desc", "ellipse",
        "filter", "font", "g", "glyph", "glyphref", "hkern", "line", "lineargradient",
        "marker", "mask", "metadata", "mpath", "path", "pattern", "polygon", "polyline",
        "radialgradient", "rect", "set", "stop", "style", "switch", "symbol", "text",
        "textpath", "title", "tref", "tspan", "use", "view", "vkern",
        "feblend", "fecolormatrix", "fecomponenttransfer", "fecomposite", "feconvolvematrix",
        "fediffuselighting", "fedisplacementmap", "fedistantlight", "fedropshadow",
        "feflood", "fefunca", "fefuncb", "fefuncg", "fefuncr", "fegaussianblur", "femerge",
        "femergenode", "femorphology", "feoffset", "fepointlight", "fespecularlighting",
        "fespotlight", "fetile", "feturbulence",
    }
)  # fmt: skip
# Les espaces de noms dont les éléments ont un comportement dans une page : HTML (une
# image, un cadre, un script…) et MathML. Refusés. Un élément d'un autre espace de noms
# (les métadonnées d'un outil de dessin, `sodipodi:namedview`, `rdf:RDF`…) n'est ni dessiné
# ni exécuté : il est gardé, ses attributs contrôlés comme les autres.
_ACTIVE_NAMESPACES = frozenset(
    {"http://www.w3.org/1999/xhtml", "http://www.w3.org/1998/Math/MathML"}
)
_HREF = frozenset({"href", "xlink:href"})
# Attributs qui chargent une ressource ou portent un document, quel que soit l'élément.
_LOADING_ATTRIBUTES = frozenset({"src", "srcdoc", "srcset", "data", "action", "formaction"})
# `url(…)` qui ne vise pas un fragment du même SVG, `@import`, `javascript:` : une
# ressource extérieure ou du code, que ce soit dans un attribut ou dans `<style>`. Comparés
# au texte CSS décodé (`_decode_css`), comme à l'écran (`decodeCss`, ticket d1ad464f).
# Quantificateurs possessifs : sans eux, `url( '#g')` reculerait jusqu'à voir `'` et non `#`.
_REMOTE_URL = re.compile(r"(?<![a-z0-9_-])url\(\s*+['\"]?+\s*+(?!#)")
# Les autres fonctions CSS qui chargent une ressource, préfixées ou non (`fetchesRemote`
# à l'écran) : `src(`, `image(`, `image-set(`, `cross-fade(`, `element(`.
_FETCHING_FUNCTION = re.compile(
    r"(?<![a-z0-9_-])(-[a-z]+-)?(src|image|image-set|cross-fade|element)\s*\("
)
_SCRIPT_URL = re.compile(r"j\s*a\s*v\s*a\s*s\s*c\s*r\s*i\s*p\s*t\s*:")
_IMPORT = re.compile(r"@import")
_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_NEWLINE_ESCAPE = re.compile(r"\\(?:\r\n|[\n\r\f])")
_CSS_HEX_ESCAPE = re.compile(r"\\([0-9a-fA-F]{1,6})[ \t\n\r\f]?")
_CSS_ESCAPE = re.compile(r"\\(.)", re.DOTALL)


def icon_path(name: str) -> str:
    return f"{ICONS_DIR}/{name}{ICON_SUFFIX}"


# --- Contrôle d'un SVG ------------------------------------------------------------------


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def _attribute_name(name: str) -> str:
    """Le nom d'un attribut tel qu'on l'écrit : `xlink:href` pour l'espace XLink."""
    if name.startswith("{http://www.w3.org/1999/xlink}"):
        return f"xlink:{_local(name)}"
    return _local(name)


def _hex_character(match: re.Match[str]) -> str:
    code = int(match.group(1), 16)
    return chr(code) if 0 < code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else "\ufffd"


def _decode_css(text: str) -> str:
    """Le texte CSS tel que le navigateur le lit : commentaires retirés, échappements
    décodés (`u\\72l(` est `url(`), en minuscules. Même règle que `decodeCss` à l'écran."""
    text = _CSS_COMMENT.sub("", text)
    text = _CSS_NEWLINE_ESCAPE.sub("", text)
    text = _CSS_HEX_ESCAPE.sub(_hex_character, text)
    text = _CSS_ESCAPE.sub(r"\1", text)
    return text.lower()


def _remote(text: str) -> bool:
    css = _decode_css(text)
    return bool(
        _REMOTE_URL.search(css)
        or _FETCHING_FUNCTION.search(css)
        or _SCRIPT_URL.search(css)
        or _IMPORT.search(css)
    )


def _namespace(name: str) -> str | None:
    return name[1:].split("}", 1)[0] if name.startswith("{") else None


def _element_problem(element: Element) -> tuple[str, str] | None:
    raw_tag = str(element.tag)
    shown = f"<{_local(raw_tag)}>"
    tag = _local(raw_tag).lower()
    namespace = _namespace(raw_tag)
    if namespace in (None, SVG_NS):
        if tag in _FORBIDDEN_ELEMENTS:
            return _FORBIDDEN_ELEMENTS[tag], shown
        if tag not in _SVG_ELEMENTS:
            return "sequence_icon_element_forbidden", shown
    elif namespace in _ACTIVE_NAMESPACES:
        return "sequence_icon_element_forbidden", shown
    # Tout le texte d'un `<style>`, y compris celui placé après un élément enfant.
    if tag == "style" and namespace in (None, SVG_NS) and _remote("".join(element.itertext())):
        return "sequence_icon_external_link", "<style>"
    for raw_name, value in element.attrib.items():
        name = _attribute_name(raw_name)
        lowered = name.lower()
        if lowered.startswith("on"):
            return "sequence_icon_event_handler", name
        if lowered in _HREF and not value.strip().startswith("#"):
            return "sequence_icon_external_link", f"{name}={value}"
        if lowered in _LOADING_ATTRIBUTES:
            return "sequence_icon_external_link", f"{name}={value}"
        # `<set>` ou `<animate>` qui changeraient un lien en cours d'animation : la parade
        # connue au contrôle des `href` écrits en dur.
        if lowered == "attributename" and value.strip().lower() in _HREF:
            return "sequence_icon_external_link", f"{name}={value}"
        if _remote(value):
            return "sequence_icon_external_link", f"{name}={value}"
    return None


def check_svg(content: str | bytes) -> str:
    """Le texte d'un SVG acceptable dans le catalogue, tel quel. Refus nommé
    (CartographieError, rien n'est écrit) : `sequence_icon_too_large`,
    `sequence_icon_unreadable` (pas de l'UTF-8, pas du XML, DTD ou entités, racine autre que
    `<svg>`), `sequence_icon_script`, `sequence_icon_event_handler`,
    `sequence_icon_external_link`, `sequence_icon_foreign_object`, `sequence_icon_image`,
    `sequence_icon_element_forbidden` (élément hors de la liste des éléments SVG permis, ou
    élément HTML), `sequence_icon_viewbox_missing`."""
    data = content.encode("utf-8") if isinstance(content, str) else content
    if len(data) > ICON_MAX_BYTES:
        raise CartographieError("sequence_icon_too_large", detail=str(len(data)))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CartographieError("sequence_icon_unreadable", detail=str(exc)) from None
    # Une feuille de style liée par instruction de traitement charge une ressource
    # extérieure ; l'analyseur XML ne la rend pas comme un élément.
    if "<?xml-stylesheet" in text:
        raise CartographieError("sequence_icon_external_link", detail="xml-stylesheet")
    try:
        # defusedxml : ni DTD, ni entité (expansion exponentielle, lecture d'un fichier local).
        root = SafeET.fromstring(text, forbid_dtd=True)
    except (ParseError, DefusedXmlException) as exc:
        raise CartographieError("sequence_icon_unreadable", detail=str(exc)) from None
    if str(root.tag) not in ("svg", f"{{{SVG_NS}}}svg"):
        raise CartographieError("sequence_icon_unreadable", detail=f"<{root.tag}>")
    for element in root.iter():
        found = _element_problem(element)
        if found is not None:
            raise CartographieError(found[0], detail=found[1])
    if not str(root.attrib.get("viewBox") or "").strip():
        raise CartographieError("sequence_icon_viewbox_missing")
    return text


# --- Catalogue -----------------------------------------------------------------------------


@dataclass(frozen=True)
class SequenceIcon:
    name: str
    origin: str  # ORIGIN_OSSIE ou ORIGIN_SPACE
    svg: str
    # Une icône de l'espace qui porte le nom d'une icône d'Ossie : elle la remplace, et la
    # retirer fait revenir celle d'Ossie.
    overrides: bool = False

    @property
    def path(self) -> str | None:
        return icon_path(self.name) if self.origin == ORIGIN_SPACE else None

    def payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "origin": self.origin,
            "overrides": self.overrides,
            "path": self.path,
            "svg": self.svg,
        }


@dataclass
class IconCatalog:
    icons: dict[str, SequenceIcon] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)

    def svgs(self) -> dict[str, str]:
        """Ce que reçoit la propriété `icons` du composant : `{ nom: '<svg …>' }`."""
        return {name: icon.svg for name, icon in self.icons.items()}


@cache
def base_icons() -> dict[str, str]:
    """Le jeu de base d'Ossie, nom → SVG. Lu une fois : il est livré avec le serveur."""
    return {
        file.stem: file.read_text(encoding="utf-8")
        for file in sorted(BASE_DIR.glob(f"*{ICON_SUFFIX}"))
    }


def _space_icons(root: Path) -> tuple[dict[str, str], list[Problem]]:
    """Les icônes de l'espace lisibles et conformes, et les problèmes des autres fichiers
    du dossier (signalés, jamais supprimés)."""
    folder = root / ICONS_DIR
    icons: dict[str, str] = {}
    problems: list[Problem] = []
    try:
        plain_path(root, folder)
    except OSError:
        # Un dossier des icônes lié ailleurs ferait lire hors du dépôt (ticket cfe61975).
        return {}, [Problem(ICONS_DIR, "sequence_icon_file_unknown", "lien")]
    if not folder.is_dir():
        return {}, []
    for entry in sorted(folder.iterdir()):
        rel = f"{ICONS_DIR}/{entry.name}"
        stem = entry.name.removesuffix(ICON_SUFFIX)
        if (
            entry.is_symlink()
            or not entry.is_file()
            or not entry.name.endswith(ICON_SUFFIX)
            or not is_valid_icon_name(stem)
        ):
            problems.append(Problem(rel, "sequence_icon_file_unknown", entry.name))
            continue
        try:
            icons[stem] = check_svg(entry.read_bytes())
        except CartographieError as exc:
            problems.append(Problem(rel, exc.code, str(exc.detail.get("detail", ""))))
    return icons, problems


def space_icon(root: Path, name: str) -> str | None:
    """Le SVG de l'icône de l'espace `name`, tel que le catalogue le donne au composant ;
    None si l'espace n'en a pas de conforme (absente, nom mal formé, lien, SVG refusé). Ne lit
    que ce fichier : l'empreinte d'un cliché de séquence suit le dessin des icônes qu'elle cite
    (ticket E5), sans relire tout le dossier."""
    if not is_valid_icon_name(name):
        return None
    file = root / icon_path(name)
    try:
        data = plain_path(root, file).read_bytes() if file.is_file() else None
    except OSError:
        return None
    if data is None:
        return None
    try:
        return check_svg(data)
    except CartographieError:
        return None


def is_space_icon_path(path: str) -> bool:
    """Le chemin d'une icône de l'espace (`cartographie/sequences/icones/<nom>.svg`)."""
    name = path.removeprefix(f"{ICONS_DIR}/")
    return (
        name != path
        and name.endswith(ICON_SUFFIX)
        and is_valid_icon_name(name[: -len(ICON_SUFFIX)])
    )


def read_icon_catalog(root: Path) -> IconCatalog:
    """Le catalogue résolu : le jeu de base, puis les icônes de l'espace qui s'y ajoutent ou
    remplacent celle d'Ossie de même nom ; triées par nom."""
    base = base_icons()
    space, problems = _space_icons(root)
    icons = {name: SequenceIcon(name, ORIGIN_OSSIE, svg) for name, svg in base.items()}
    for name, svg in space.items():
        icons[name] = SequenceIcon(name, ORIGIN_SPACE, svg, overrides=name in base)
    return IconCatalog(dict(sorted(icons.items())), problems)


def _check_name(name: str) -> None:
    if not is_valid_icon_name(name):
        raise CartographieError("sequence_icon_name_invalid", name=name)


def save_icon(root: Path, name: str, svg: str | bytes, *, create: bool) -> SequenceIcon:
    """Ajoute (`create`) ou remplace une icône de l'espace. Le SVG est écrit octet pour octet
    tel que reçu : relire puis réécrire sans changement redonne le même fichier. Refus nommés,
    rien d'écrit : nom invalide, SVG refusé (`check_svg`), icône de l'espace déjà présente
    (ajout) ou absente (remplacement). Une icône d'Ossie de même nom n'empêche pas l'ajout :
    l'icône de l'espace la remplace."""
    _check_name(name)
    text = check_svg(svg)
    target = plain_path(root, root / icon_path(name))
    exists = target.is_file()
    if create and exists:
        raise CartographieError("sequence_icon_exists", status=409, name=name)
    if not create and not exists:
        raise CartographieError("sequence_icon_not_found", status=404, name=name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("utf-8"))
    return SequenceIcon(name, ORIGIN_SPACE, text, overrides=name in base_icons())


def delete_icon(root: Path, name: str) -> bool:
    """Retire une icône de l'espace ; vrai si l'icône d'Ossie de même nom revient. Les
    annexes qui la citent ne sont pas touchées : leurs participants reprennent l'icône
    d'Ossie, ou une boîte ordinaire. Refus nommé `sequence_icon_not_found` : ce n'est pas
    une icône de l'espace (une icône d'Ossie ne se retire pas)."""
    _check_name(name)
    target = plain_path(root, root / icon_path(name))
    if not target.is_file():
        raise CartographieError("sequence_icon_not_found", status=404, name=name)
    target.unlink()
    return name in base_icons()


# --- Icône d'un type -----------------------------------------------------------------------


def type_icon(ctype: CartoType | None) -> str | None:
    """L'icône associée à un type, si elle est écrite et bien formée (une valeur mal formée
    est signalée par `check_type`, et ignorée ici)."""
    value = ctype.sequence_icon if ctype is not None else None
    return value if is_valid_icon_name(value) else None


def type_icons(types: dict[str, CartoType]) -> dict[str, str]:
    """Slug du type → icône, pour les types qui en portent une : ce que l'éditeur d'une
    séquence propose quand on lie un participant à un objet."""
    return {slug: icon for slug, ctype in sorted(types.items()) if (icon := type_icon(ctype))}


def read_type_icons(root: Path) -> dict[str, str]:
    """`type_icons`, en ne lisant que les fichiers des types (feature 2299a04a) : l'écran du
    catalogue montre quels types emploient chaque icône sans relire toute la cartographie.
    Un type illisible est signalé par la liste des types ; il est ignoré ici."""
    folder = root / TYPES_DIR
    types: dict[str, CartoType] = {}
    for file in sorted(folder.glob(f"*{TYPE_SUFFIX}")) if folder.is_dir() else []:
        slug = file.name[: -len(TYPE_SUFFIX)]
        try:
            types[slug] = parse_type(slug, plain_path(root, file).read_text(encoding="utf-8"))
        except (CartographieError, UnicodeDecodeError, OSError):
            continue
    return type_icons(types)


def set_type_icon(root: Path, slug: str, name: str | None) -> CartoType:
    """Associe une icône du catalogue à un type, ou retire l'association (None ou "").
    Refus nommés : `carto_type_not_found` (type absent), `sequence_icon_name_invalid`,
    `sequence_icon_unknown` (le nom n'est pas au catalogue). Écrit par `save_type`, comme
    tout réglage du type."""
    ctype = read_cartographie(root).types.get(slug)
    if ctype is None:
        raise CartographieError("type_not_found", status=404, slug=slug)
    if name:
        _check_name(name)
        if name not in read_icon_catalog(root).icons:
            raise CartographieError("sequence_icon_unknown", name=name)
    return save_type(root, replace(ctype, sequence_icon=name or None), create=False)


# --- Écart entre participants --------------------------------------------------------------


def parse_gap(value: object) -> int | None:
    """Un écart valide (entier de 0 à GAP_MAX), ou None. Un booléen n'en est pas un, même si
    Python le compte parmi les entiers."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value <= GAP_MAX else None


@dataclass(frozen=True)
class Gap:
    value: int
    source: str  # GAP_SEQUENCE, GAP_SPACE ou GAP_DEFAULT
    problems: tuple[Problem, ...] = ()


def read_space_gap(root: Path) -> tuple[int | None, list[Problem]]:
    """L'écart réglé pour l'espace (None : pas de réglage), et le problème d'une valeur
    invalide ou d'un fichier illisible (signalé ; l'écart retombe alors sur 42)."""
    path = root / SETTINGS_PATH
    if not path.is_file():
        return None, []
    try:
        data = yaml.safe_load(plain_path(root, path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        return None, [Problem(SETTINGS_PATH, "sequence_settings_unreadable", str(exc))]
    if data is None:
        return None, []
    if not isinstance(data, dict):
        return None, [Problem(SETTINGS_PATH, "sequence_settings_unreadable", "racine")]
    if GAP_KEY not in data:
        return None, []
    gap = parse_gap(data[GAP_KEY])
    if gap is None:
        return None, [
            Problem(SETTINGS_PATH, "sequence_gap_invalid", str(data[GAP_KEY]), field=GAP_KEY)
        ]
    return gap, []


def write_space_gap(root: Path, value: int | None) -> None:
    """Règle l'écart de l'espace, ou le retire (None : on revient à 42 ; le fichier disparaît
    s'il ne garde rien). Refus nommé `sequence_gap_invalid`. Les autres clés du fichier, et
    ses octets quand la valeur ne change pas, sont gardés (écriture à l'identique)."""
    if value is not None and parse_gap(value) is None:
        raise CartographieError("sequence_gap_invalid", detail=str(value))
    path = plain_path(root, root / SETTINGS_PATH)
    current: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, yaml.YAMLError) as exc:
            raise CartographieError("sequence_settings_unreadable", detail=str(exc)) from None
        if loaded is not None and not isinstance(loaded, dict):
            raise CartographieError("sequence_settings_unreadable", detail="racine")
        current = dict(loaded or {})
    if value is None:
        current.pop(GAP_KEY, None)
    else:
        current[GAP_KEY] = value
    if not current:
        path.unlink(missing_ok=True)
        return
    write_yaml(path, current)


def sequence_gap(annex: dict[str, Any], where: str = "") -> tuple[int | None, list[Problem]]:
    """L'écart propre à une séquence, lu à la racine de son annexe (None : pas de valeur),
    et le problème d'une valeur invalide."""
    if GAP_KEY not in annex:
        return None, []
    gap = parse_gap(annex[GAP_KEY])
    if gap is None:
        invalid = str(annex[GAP_KEY])
        return None, [Problem(where, "sequence_gap_invalid", invalid, field=GAP_KEY)]
    return gap, []


def resolve_gap(
    annex: dict[str, Any],
    space_gap: int | None,
    where: str = "",
    space_problems: list[Problem] | None = None,
) -> Gap:
    """L'écart effectif : celui de la séquence, sinon celui de l'espace, sinon 42. Une
    valeur invalide est signalée et l'écart retombe sur le niveau au-dessus."""
    own, problems = sequence_gap(annex, where)
    problems = [*(space_problems or []), *problems]
    if own is not None:
        return Gap(own, GAP_SEQUENCE, tuple(problems))
    if space_gap is not None:
        return Gap(space_gap, GAP_SPACE, tuple(problems))
    return Gap(DEFAULT_GAP, GAP_DEFAULT, tuple(problems))


def gap_payload(gap: Gap, space_gap: int | None, annex: dict[str, Any]) -> dict[str, Any]:
    """Ce que l'écran reçoit de l'écart d'une séquence (feature 150a1bcb) : l'effectif, d'où
    il vient, la valeur propre à la séquence (None : aucune, ou invalide), celle de l'espace
    (None : pas de réglage), la valeur par défaut et la borne haute du champ."""
    own, _ = sequence_gap(annex)
    return {
        "value": gap.value,
        "source": gap.source,
        "own": own,
        "space": space_gap,
        "default": DEFAULT_GAP,
        "max": GAP_MAX,
    }


# --- Rendu d'une séquence : icônes citées ------------------------------------------------

ICON_KEY = "icon"


def participant_icons(annex: dict[str, Any]) -> dict[str, str]:
    """Alias → nom de l'icône, pour les entrées de l'annexe qui portent `icon` (clé lue par
    le composant sous `items.<alias>`). Un nom mal formé n'est pas rendu : le composant ne le
    trouverait pas au catalogue et dessine la boîte ordinaire."""
    items = annex.get("items")
    if not isinstance(items, dict):
        return {}
    out: dict[str, str] = {}
    for alias, entry in items.items():
        name = entry.get(ICON_KEY) if isinstance(entry, dict) else None
        if is_valid_icon_name(name):
            out[str(alias)] = str(name)
    return out


def effective_gap(root: Path, key: str) -> Gap:
    """L'écart effectif de la séquence `key` dans la copie de travail. Une annexe illisible
    n'a pas d'écart propre (son problème est signalé par la lecture de la séquence)."""
    space_gap, space_problems = read_space_gap(root)
    file = root / annex_path(key)
    try:
        annex = parse_annex(
            plain_path(root, file).read_text(encoding="utf-8") if file.is_file() else None
        )
    except (CartographieError, OSError, UnicodeDecodeError):
        annex = {}
    return resolve_gap(annex, space_gap, annex_path(key), space_problems)


# --- Validation avant publication (feature b5d89076) -------------------------------------
#
# Tout est signalé sans bloquer (avertissements de la règle de la cartographie,
# `doc_index/rules.py`) : un participant dont l'icône manque est dessiné en boîte ordinaire,
# un écart invalide retombe sur le niveau au-dessus. Rien n'est corrigé ni supprimé d'office.
# Les refus d'un SVG sont ceux de `check_svg`, appliqués par la lecture du catalogue.

# Une icône citée qui n'est pas au catalogue : par un participant (alias en champ), par un type.
PARTICIPANT_ICON_UNKNOWN = "sequence_participant_icon_unknown"
TYPE_ICON_UNKNOWN = "type_sequence_icon_unknown"


def space_drawing_problems(
    root: Path, catalog: IconCatalog, types: dict[str, CartoType]
) -> list[Problem]:
    """Ce que l'espace a de cassé pour le dessin des séquences : les fichiers du dossier des
    icônes écartés du catalogue (SVG refusé, nom ou fichier inattendu), le réglage d'écart
    invalide ou illisible, et chaque type qui cite une icône absente du catalogue."""
    problems = list(catalog.problems)
    problems += read_space_gap(root)[1]
    for slug, ctype in sorted(types.items()):
        name = type_icon(ctype)
        if name is not None and name not in catalog.icons:
            problems.append(
                Problem(type_path(slug), TYPE_ICON_UNKNOWN, name, field=SEQUENCE_ICON_KEY)
            )
    return problems


def sequence_drawing_problems(
    key: str, annex: dict[str, Any], catalog: IconCatalog
) -> list[Problem]:
    """Ce qu'une séquence a de cassé pour son dessin : chaque participant dont l'icône n'est
    pas au catalogue (le nom en détail, l'alias en champ), et un écart propre invalide."""
    where = annex_path(key)
    problems = [
        Problem(where, PARTICIPANT_ICON_UNKNOWN, name, field=alias)
        for alias, name in sorted(participant_icons(annex).items())
        if name not in catalog.icons
    ]
    problems += sequence_gap(annex, where)[1]
    return problems
