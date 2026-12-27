"""Les genres de diagramme exposables et l'empreinte de leur contenu (ticket 713ea657).

Un genre dit où vivent les fichiers d'un document (ceux dont l'image dépend), où se
tiennent ses pointeurs (`<document>.extend.yaml`, à côté de lui) et quelle capacité donne
le droit de le lire. Le socle est commun : un genre ajouté plus tard (séquences, BPMN,
DMN, classes) s'enregistre ici.

L'empreinte est calculée sur les fichiers du document eux-mêmes, jamais sur son fichier de
pointeurs : ajouter ou retirer un cliché ne change pas l'empreinte (ticket 417b9411,
« un changement du seul fichier extend ne déclenche pas de resynchronisation »). Une
séquence (ticket f67dbc4b) tient ses pointeurs dans son annexe, qui porte aussi du contenu
dessiné (références des items, objets liés) : l'annexe compte, sans sa clé `cliches`. Un
processus BPMN (ticket 59ac0d8d) ou une décision DMN (ticket acbc47fe) n'a qu'un fichier :
ses pointeurs vont à côté, dans un `<clé>.extend.yaml` qui n'est pas du contenu.

La clé d'un document de cartographie (séquence, processus, décision) est en majuscules et
ses fichiers en minuscules : `canonical` donne la clé sous laquelle un cliché est rangé,
quelle que soit la forme reçue de l'écran, pour que la publication retrouve ses clichés.

Un modèle, un processus et une décision dessinent aussi **les noms à jour des objets de la
cartographie** qu'ils désignent, lus dans les fichiers de ces objets (ticket 540dbded,
décision de Gael du 10 décembre 2026 : « oui ») : renommer un objet change l'image sans
toucher au document. L'empreinte compte donc ces noms (`shows`), et eux seuls : une autre
propriété d'un objet, que l'image ne montre pas, ne demande pas de recalcul. Les objets
désignés se lisent un par un, jamais toute la cartographie.

Le nom qu'un modèle écrit sur un nœud ou un trait est celui que désigne sa règle (`name`
du fichier de règles, `$.nom` par défaut), et les étiquettes d'un type de relation
(`x-etiquettes`) s'écrivent sur le trait : l'empreinte suit les valeurs de ces chemins,
pas le seul `nom`. Un processus et une décision montrent le `nom` de l'objet
(`referenced_objects`).

Tout ce qui change l'image redemande le recalcul (ticket 88dbc03a, principe posé par Gael
le 10 décembre 2026 : « une image exposée ne doit jamais devenir fausse en silence ») :
l'empreinte d'un modèle compte aussi le texte fixe d'une règle, tout ce que les étiquettes
d'un type dessinent et les attributs ArchiMate que le composant dessine
(`DRAWN_ATTRIBUTES`) ; celle d'une décision, le motif de trait réglé pour le type de chaque
nœud montré. Ces réglages vivent hors du document (`settings`) : une publication qui ne
touche qu'eux retrouve les documents exposés qui les lisent (`watches`).

L'empreinte est versionnée (décision de Gael du 11 décembre 2026 : pas de faux « à
resynchroniser » sur un cliché pris avant 88dbc03a). La version 1 est le calcul d'avant ce
ticket, la version courante (`FINGERPRINT_VERSION`) celui d'aujourd'hui ; chaque entrée
d'index dit avec laquelle son empreinte a été faite. Un cliché est comparé avec le calcul
de sa version, et prend la version courante au prochain enregistrement de son entrée
(image recalculée promue à la fusion, recadrage). Un calcul qui change ce qu'il compte
change de version, et garde l'ancien calcul pour les clichés faits avec lui.

Une séquence (ticket E5, version 3) : son image lit aussi le dessin des icônes de l'espace
que cite son annexe, et l'écart de l'espace quand elle n'a pas le sien
(`cartographie/sequences/icones/`, `cartographie/personnalisation/sequence.yaml`). Ils
entrent dans l'empreinte seulement s'ils dessinent quelque chose (`drawn_settings`), et leur
publication seule retrouve les séquences exposées qui les lisent.

Un diagramme de datasets (ticket 91a40b5e) n'est pas un fichier : son empreinte porte sur
le contenu généré (`content`, `snapshots/classes.py`), il dépend des domaines qu'il lit
(`domains`) et suit son fichier de mise en page quand il est renommé (`relocate`). Ce
contenu coûte à générer : son empreinte est mémorisée dans le processus (ticket 94ec5892),
sous une clé faite du contenu des fichiers lus (`content_inputs`), jamais pour une durée :
une entrée changée change la clé, une empreinte périmée ne peut pas être rendue. Plusieurs
processus serveur ont chacun leur mémoire ; aucun ne rend de résultat faux.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.authz import diagram_types
from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.decision import (
    DECISION_SUFFIX,
    DECISIONS_DIR,
    decision_path,
    parse_decision,
)
from ossie_studio.cartographie.diagram import (
    GRAPHIC_SUFFIX,
    MODEL_SUFFIX,
    MODELS_DIR,
    VALUE_PATH,
    Rules,
    diagram_path,
    graphic_path,
    is_valid_rules_path,
    parse_diagram,
    parse_rules,
)
from ossie_studio.cartographie.dmn_settings import (
    DMN_SETTINGS_PATH,
    DmnSettings,
    parse_dmn_settings,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.labels import COMPONENT_KEY, TypeLabel, parse_labels
from ossie_studio.cartographie.model import (
    OBJECTS_DIR,
    TYPES_DIR,
    is_valid_key,
    object_location,
    object_path,
    parse_object,
    parse_type,
    type_path,
)
from ossie_studio.cartographie.process import (
    PROCESS_SUFFIX,
    PROCESSES_DIR,
    parse_process,
    process_path,
)
from ossie_studio.cartographie.sequence import (
    ANNEX_SUFFIX,
    DESCRIPTION_KEY,
    DETAIL_KEY,
    NAME_KEY,
    ORIGIN_KEY,
    SEQUENCE_SUFFIX,
    SEQUENCES_DIR,
    annex_path,
    parse_annex,
    sequence_path,
)
from ossie_studio.cartographie.sequence_icons import (
    DEFAULT_GAP,
    GAP_SPACE,
    SETTINGS_PATH,
    icon_path,
    is_space_icon_path,
    participant_icons,
    read_space_gap,
    resolve_gap,
    sequence_gap,
    space_icon,
)
from ossie_studio.repo_files import DiskFiles
from ossie_studio.schema_extend import EXTEND_SUFFIX
from ossie_studio.slugs import is_valid_slug
from ossie_studio.snapshots import classes
from ossie_studio.snapshots.pointers import POINTERS_KEY, write_pointers
from ossie_studio.tree_guard import is_plain_dir, plain_path

# La version courante du calcul de l'empreinte (`fingerprint`) : 1 avant le ticket 88dbc03a,
# 2 jusqu'au ticket E5 (epic 0dcc66bc), 3 depuis. La version 1 ne compte ni l'attribut
# ArchiMate ni ce que les réglages dessinent d'un nœud ; la version 2 ne compte pas ce que les
# réglages de l'espace dessinent hors des objets (`drawn_settings` : icônes et écart d'une
# séquence). Toute version plus récente se calcule comme la courante.
FINGERPRINT_VERSION = 3
LEGACY_VERSION = 1
DRAWN_SETTINGS_VERSION = 3

# Le chemin du nom d'un objet : ce que montrent un processus, une décision, et la règle par
# défaut d'un modèle (`diagram.default_rule`).
NAME_PATH = "$.nom"


@dataclass(frozen=True, order=True)
class Shown:
    """Un objet de la cartographie dont l'image montre le nom, tel que le document le
    désigne (ticket 540dbded) : sa clé, et son type quand le document le donne. `by_key` :
    introuvable par son type, l'objet se cherche par sa clé seule, comme à l'ouverture d'un
    processus ou d'une décision (`resolve_reference`) ; un modèle cite le fichier même.
    `paths` : les valeurs de l'objet que l'image écrit (son nom, ou ce que désignent la
    règle du modèle et les étiquettes de son type). `style` : ce que les réglages de
    l'espace dessinent de lui sans le lire dans l'objet (texte fixe et attribut fixés par la
    règle, étiquettes de son type, motif de trait DMN, ticket 88dbc03a), en JSON stable ;
    vide quand ils n'en dessinent rien. `legacy` : les chemins que lisait le calcul d'avant
    88dbc03a (version 1), tous dans `paths` ; None quand ce sont les mêmes."""

    key: str
    type: str = ""
    by_key: bool = True
    paths: tuple[str, ...] = (NAME_PATH,)
    style: str = ""
    legacy: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Genre:
    slug: str
    # Capacité qui donne le droit de lire un document de ce genre.
    read_capability: str
    # Les fichiers dont dépend l'image, le premier étant le document lui-même.
    files: Callable[[str], tuple[str, ...]]
    # Le fichier qui tient les pointeurs (GUID) des clichés du document.
    pointers: Callable[[str], str]
    valid_key: Callable[[str], bool]
    # La clé du document dont un chemin est un fichier de contenu ; None sinon.
    key_of: Callable[[str], str | None]
    # Le document se dessine en plusieurs vues (un modèle ArchiMate) : la vue cadrée fait
    # partie des paramètres du cliché.
    has_views: bool = False
    # La clé sous laquelle un cliché est rangé (majuscules pour la cartographie).
    canonical: Callable[[str], str] = str
    # Quand le fichier des pointeurs est aussi un fichier du document (annexe d'une
    # séquence) : ses clés que le dessin ne lit pas, hors de l'empreinte.
    undrawn: frozenset[str] = frozenset({POINTERS_KEY})
    # Les objets de la cartographie dont l'image montre le nom à jour (ticket 540dbded),
    # lus dans le document sous la racine ; None : l'image n'en montre aucun.
    shows: Callable[[Path, str], list[Shown]] | None = None
    # Les fichiers de réglage de l'espace que l'image du document lit sous la racine, hors
    # de ses fichiers et des objets (ticket 88dbc03a : règles d'un modèle, étiquettes d'un
    # type, personnalisation DMN) ; None : aucun.
    settings: Callable[[Path, str], frozenset[str]] | None = None
    # Un fichier de réglage dont la publication seule peut changer l'image d'un document de
    # ce genre : les documents exposés du genre sont alors relus (`settings` garde ceux qui
    # le lisent).
    watches: Callable[[str], bool] | None = None
    # Ce que les réglages de l'espace dessinent du document, lus sous la racine, hors de ses
    # fichiers et des objets montrés (ticket E5 : le dessin des icônes de l'espace que cite
    # une séquence, et l'écart de l'espace qu'elle prend), en octets stables ; vide quand ils
    # n'en dessinent rien : l'empreinte du document ne change pas. None : aucun.
    drawn_settings: Callable[[Path, str], bytes] | None = None
    # Un document généré (ticket 91a40b5e) : ce que son image montre, lu sous la racine,
    # dont l'empreinte est tirée à la place de celle des fichiers ; None : absent.
    content: Callable[[Path, str], bytes | None] | None = None
    # Les domaines que lit un document généré : une publication qui touche l'un d'eux le
    # concerne.
    domains: Callable[[Path, str], frozenset[str]] | None = None
    # La clé sous laquelle l'empreinte d'un document généré est mémorisée (ticket
    # 94ec5892) : faite de tout ce que lit `content`, lu sous la racine ; None : ne pas
    # mémoriser.
    content_inputs: Callable[[Path, str], str | None] | None = None
    # La clé du document dont le fichier de pointeurs tient maintenant ce GUID (document
    # renommé, ses pointeurs l'ont suivi) ; None s'il n'a pas bougé.
    relocate: Callable[[Path, str, str], str | None] | None = None
    # L'écriture des GUID dans le fichier de pointeurs.
    write_pointers: Callable[[Path, str, list[str]], None] = write_pointers
    # La capacité qu'il faut en plus de « Diagrammes : exposer » pour prendre, recadrer ou
    # supprimer un cliché : celle qui écrit le fichier de son pointeur (tickets d3278ec4
    # et 61baa446) ; None : la lecture suffit.
    write_capability: str | None = None
    # Le type de diagramme du registre des droits par genre (`authz/diagram_types.py`) :
    # exposer écrit le pointeur dans le brouillon, c'est une modification du diagramme, qui
    # demande aussi le droit `diagramme:<type>` « modifier » (audit des droits du 16/12/2026,
    # ticket 7c2b2a5e) ; sans lui, un profil qui retire « modifier » sur un type pouvait
    # encore écrire dans ses fichiers par un cliché.
    diagram_type: str | None = None

    def document(self, key: str) -> str:
        return self.files(key)[0]


def _model_files(slug: str) -> tuple[str, ...]:
    return diagram_path(slug), graphic_path(slug)


def _model_pointers(slug: str) -> str:
    return f"{MODELS_DIR}/{slug}{EXTEND_SUFFIX}"


def _key_in(
    folder: str,
    suffixes: tuple[str, ...],
    valid: Callable[[str], bool],
    canonical: Callable[[str], str] = str,
) -> Callable[[str], str | None]:
    def key_of(path: str) -> str | None:
        name = path.removeprefix(f"{folder}/")
        if name == path or "/" in name:
            return None
        for suffix in suffixes:
            if name.endswith(suffix):
                key = canonical(name.removesuffix(suffix))
                return key if valid(key) else None
        return None

    return key_of


def _upper_key(key: str) -> bool:
    """Une clé de cartographie, reçue en majuscules ou en minuscules (nom de fichier)."""
    return is_valid_key(key.upper())


def _beside(folder: str) -> Callable[[str], str]:
    """Les pointeurs d'un document fait d'un seul fichier (BPMN, DMN) : un
    `<clé>.extend.yaml` à côté de lui, que rien d'autre n'écrit."""
    return lambda key: f"{folder}/{key.lower()}{EXTEND_SUFFIX}"


def _model_drawn(root: Path, slug: str) -> tuple[str, list[tuple[str, str, bool]]] | None:
    """Le fichier de règles d'un modèle et les objets que ses vues dessinent (nœuds et
    connexions), par le fichier que le modèle charge pour chacun (`documents`) : (type,
    nom du fichier, relation). Un objet chargé qu'aucune vue ne place n'est pas dessiné.
    None : modèle illisible."""
    files = DiskFiles(root)
    rel = diagram_path(slug)
    try:
        diagram = parse_diagram(files.read_text(rel), rel)
    except (OSError, UnicodeDecodeError, CartographieError):
        return None
    nodes: set[str] = set()
    lines: set[str] = set()
    for view in diagram.views:
        nodes.update(node.element.lower() for _where, node in view.walk() if node.element)
        # Un lien dessiné seulement (maquette, ticket 4a43e2d2) ne désigne aucune relation.
        lines.update(c.relationship.lower() for c in view.connections if c.relationship)
    drawn: list[tuple[str, str, bool]] = []
    for doc in dict.fromkeys(diagram.documents):
        place = object_location(doc)
        if place is None or object_path(*place) != doc:
            continue
        type_slug, stem = place
        if stem in nodes or stem in lines:
            drawn.append((type_slug, stem, stem not in nodes))
    return diagram.rules, drawn


def _model_shows(root: Path, slug: str) -> list[Shown]:
    """Les objets qu'une vue du modèle dessine, avec ce que le composant y lit pour écrire
    le nœud ou le trait et ce que les réglages y dessinent (`_ModelLabels`)."""
    found = _model_drawn(root, slug)
    if found is None:
        return []
    rules, drawn = found
    labels = _ModelLabels(DiskFiles(root), rules)
    shown: list[Shown] = []
    for type_slug, stem, relation in drawn:
        paths, legacy, style = labels.drawn(type_slug, relation=relation)
        shown.append(
            Shown(
                stem.upper(),
                type_slug,
                by_key=False,
                paths=paths,
                style=style,
                legacy=legacy if legacy != paths else None,
            )
        )
    return shown


def _model_settings(root: Path, slug: str) -> frozenset[str]:
    """Les fichiers de réglage que l'image d'un modèle lit (ticket 88dbc03a) : son fichier
    de règles, et le fichier d'extension de chaque type de relation qu'il dessine (ses
    étiquettes s'écrivent sur le trait)."""
    found = _model_drawn(root, slug)
    if found is None:
        return frozenset()
    rules, drawn = found
    read = {_type_extend(type_slug) for type_slug, _stem, relation in drawn if relation}
    if is_valid_rules_path(rules):
        read.add(rules)
    return frozenset(read)


def _type_extend(type_slug: str) -> str:
    return f"{TYPES_DIR}/{type_slug}{EXTEND_SUFFIX}"


def _sequence_annex(root: Path, key: str) -> dict[str, Any]:
    """L'annexe d'une séquence lue comme le dessin la lit ; vide si elle manque, est
    illisible ou passe par un lien (jamais suivi)."""
    file = root / annex_path(key)
    try:
        text = plain_path(root, file).read_text(encoding="utf-8") if file.is_file() else None
        return parse_annex(text)
    except (CartographieError, OSError, UnicodeDecodeError):
        return {}


def _sequence_drawn(root: Path, key: str) -> bytes:
    """Ce que les réglages de l'espace dessinent d'une séquence (ticket E5) : le SVG de
    chaque icône de l'espace que son annexe cite, et l'écart de l'espace quand c'est lui qui
    s'applique et qu'il n'est pas celui du composant (42). Une icône citée que l'espace n'a pas
    (absente, refusée, ou seulement livrée avec Ossie) n'y est pas : elle ne change qu'avec une
    version d'Ossie. Vide quand ils ne dessinent rien : l'empreinte est celle d'avant."""
    annex = _sequence_annex(root, key)
    drawn: dict[str, Any] = {}
    icons = {
        name: svg
        for name in sorted(set(participant_icons(annex).values()))
        if (svg := space_icon(root, name)) is not None
    }
    if icons:
        drawn["icons"] = icons
    gap = resolve_gap(annex, read_space_gap(root)[0])
    if gap.source == GAP_SPACE and gap.value != DEFAULT_GAP:
        drawn["participant_gap"] = gap.value
    return json.dumps(drawn, sort_keys=True, ensure_ascii=False).encode() if drawn else b""


def _sequence_settings(root: Path, key: str) -> frozenset[str]:
    """Les fichiers de réglage que l'image d'une séquence lit (ticket E5) : l'icône de
    l'espace de chaque nom que son annexe cite, et le réglage d'écart de l'espace quand la
    séquence n'a pas d'écart propre valide."""
    annex = _sequence_annex(root, key)
    read = {icon_path(name) for name in participant_icons(annex).values()}
    if sequence_gap(annex)[0] is None:
        read.add(SETTINGS_PATH)
    return frozenset(read)


def _sequence_watches(path: str) -> bool:
    """Un fichier dont la publication seule peut changer l'image d'une séquence : une icône
    de l'espace, ou le réglage d'écart de l'espace."""
    return path == SETTINGS_PATH or is_space_icon_path(path)


def _model_watches(path: str) -> bool:
    """Un fichier de réglage dont la publication seule peut changer l'image d'un modèle :
    un fichier de règles (celui qu'un modèle peut citer), ou le fichier d'extension d'un
    type (ses étiquettes)."""
    if is_valid_rules_path(path):
        return True
    stem = path.removeprefix(f"{TYPES_DIR}/").removesuffix(EXTEND_SUFFIX)
    return path == _type_extend(stem) and is_valid_slug(stem)


# Les attributs ArchiMate que urban-archimate 0.9.0 dessine, par type ArchiMate (ticket
# 88dbc03a), lus dans le code du composant : le sens d'un accès donne les flèches du trait
# (`typeOption` d'un `Access`), une association dirigée porte une flèche (`isDirected`), une
# jonction « ou » est un disque vide et « et » un disque plein (`junctionType`, sinon la
# propriété `jonction` de l'objet, `archimateTypeOf`). La force d'une influence
# (`modifier`) est transmise mais pas dessinée (« TODO » du composant) : elle n'y est pas.
# Un composant qui en dessine un de plus se suit ici.
DRAWN_ATTRIBUTES = {"Access": "accessType", "Association": "isDirected", "Junction": "junctionType"}
# Où le composant lit le genre d'une jonction quand sa règle ne le dit pas.
JUNCTION_PATH = "$.proprietes.jonction"


class _Bases:
    """Le type ArchiMate de chaque type de l'espace, lu une fois dans son schéma ("" :
    inconnu ou illisible)."""

    def __init__(self, files: DiskFiles) -> None:
        self.files = files
        self._found: dict[str, str] = {}

    def __call__(self, type_slug: str) -> str:
        if type_slug not in self._found:
            try:
                found = parse_type(type_slug, self.files.read_text(type_path(type_slug)))
                self._found[type_slug] = found.archimate
            except (OSError, UnicodeDecodeError, CartographieError):
                self._found[type_slug] = ""
        return self._found[type_slug]


class _ModelLabels:
    """Ce que le composant dessine d'un nœud ou d'un trait d'un modèle, objet par objet.

    - Le `name` de la règle de l'objet (bloc de son type, sinon de son type ArchiMate,
      sinon `defaut`, comme `diagram.rule_block` ; `$.nom` sans fichier de règles lisible
      ni bloc `defaut`) : un chemin se lit dans l'objet, un texte fixe s'écrit tel quel.
    - Pour une relation, les étiquettes de son type (`x-etiquettes`, ticket 159bdc09),
      écrites sur le trait avec leur rang, leur couleur, leur fond, leurs marges et leur
      largeur.
    - L'attribut ArchiMate dessiné de son type (`DRAWN_ATTRIBUTES`, ticket 88dbc03a), pris
      dans le bloc que retient le composant (le premier trouvé, sans repli sur le suivant ;
      la règle par défaut d'Ossie le lit dans la propriété de même nom que le catalogue,
      `diagram.default_rule`).

    `drawn` rend les chemins lus dans l'objet, ceux que lisait le calcul d'avant 88dbc03a
    (le `name` et les étiquettes, sans l'attribut : version 1 de l'empreinte) et, à part,
    ce que les réglages fixent (texte fixe, attribut fixé par la règle, étiquettes) : vide
    quand ils ne fixent rien, pour que l'empreinte d'un document qui ne dessine rien de tout
    cela ne change pas. Le fichier de règles et ceux d'un type se lisent une fois par
    modèle."""

    def __init__(self, files: DiskFiles, rules_rel: str) -> None:
        self.files = files
        self.rules = self._rules(rules_rel)
        self._archimate_of = _Bases(files)

    def _rules(self, rel: str) -> Rules:
        try:
            return parse_rules(self.files.read_text(rel), rel)
        except (OSError, UnicodeDecodeError, CartographieError):
            return Rules()

    def _section(self, relation: bool) -> dict[str, dict[str, Any]]:
        section = self.rules.relationships if relation else self.rules.elements
        return {str(b.get("type")): b for b in section if isinstance(b, dict)}

    def _name(self, type_slug: str, relation: bool) -> object:
        by_type = self._section(relation)
        for candidate in (type_slug, self._archimate_of(type_slug)):
            block = by_type.get(candidate) if candidate else None
            if block is not None and "name" in block:
                return block["name"]
        default = self.rules.default
        return default.get("name") if isinstance(default, dict) else NAME_PATH

    def _attribute(self, type_slug: str, relation: bool, attribute: str) -> object:
        """La valeur (chemin ou texte fixe) d'où le composant tire l'attribut ; None :
        aucune, rien n'est dessiné d'après l'objet."""
        by_type = self._section(relation)
        block: dict[str, Any] | None = None
        for candidate in (type_slug, self._archimate_of(type_slug)):
            if candidate and candidate in by_type:
                block = by_type[candidate]
                break
        if block is None:
            block = self.rules.default
        if block is None:
            block = {attribute: _default_attribute(attribute)}
        if attribute == "junctionType":
            return block.get(attribute, JUNCTION_PATH)
        return block.get(attribute)

    def _labels(self, type_slug: str) -> list[TypeLabel]:
        try:
            data = yaml.safe_load(self.files.read_text(_type_extend(type_slug)))
            return parse_labels(data) if isinstance(data, dict) else []
        except (OSError, UnicodeDecodeError, yaml.YAMLError, CartographieError):
            return []

    def drawn(
        self, type_slug: str, *, relation: bool
    ) -> tuple[tuple[str, ...], tuple[str, ...], str]:
        values: list[object] = []
        legacy: list[object] = []
        fixed: dict[str, Any] = {}
        name = self._name(type_slug, relation)
        values.append(name)
        legacy.append(name)
        if name is not None and not _is_path(name):
            fixed["name"] = name
        attribute = DRAWN_ATTRIBUTES.get(self._archimate_of(type_slug))
        if attribute is not None:
            source = self._attribute(type_slug, relation, attribute)
            values.append(source)
            if source is not None and not _is_path(source):
                fixed[attribute] = source
        if relation:
            labels = self._labels(type_slug)
            values += [label.value for label in labels]
            legacy += [label.value for label in labels]
            if labels:
                fixed[COMPONENT_KEY] = [label.payload() for label in labels]
        style = json.dumps(fixed, sort_keys=True, ensure_ascii=False, default=str) if fixed else ""
        return _paths(values), _paths(legacy), style


def _paths(values: list[object]) -> tuple[str, ...]:
    """Les chemins parmi ces valeurs, chacun une fois, dans l'ordre."""
    return tuple(dict.fromkeys(v for v in values if isinstance(v, str) and _is_path(v)))


def _is_path(value: object) -> bool:
    return isinstance(value, str) and VALUE_PATH.match(value) is not None


def _default_attribute(exchange: str) -> str | None:
    """Où la règle par défaut d'Ossie lit un attribut ArchiMate : la propriété que le
    catalogue lui associe (`diagram.default_rule`)."""
    for archimate_type in catalog().types.values():
        for attribute in archimate_type.attributes:
            if attribute.exchange == exchange:
                return f"$.proprietes.{attribute.name}"
    return None


class _DmnMotifs:
    """Le motif de trait que l'éditeur DMN réapplique à un nœud selon le type de l'objet
    rattaché (ticket 88dbc03a) : celui que règle `cartographie/personnalisation/dmn.yaml`
    pour son type ArchiMate (`decision_tools.dmn_type_styles`). Sa couleur, elle, est écrite
    dans le fichier de la décision à la pose : elle n'y est pas. Le réglage se lit une fois
    par document."""

    def __init__(self, files: DiskFiles) -> None:
        self._archimate_of = _Bases(files)
        try:
            settings = parse_dmn_settings(yaml.safe_load(files.read_text(DMN_SETTINGS_PATH)))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            settings = DmnSettings()
        self.motifs = {name: s.motif for name, s in settings.styles.items() if s.motif}

    def style(self, type_slug: str) -> str:
        motif = self.motifs.get(self._archimate_of(type_slug)) if type_slug else None
        return json.dumps({"motif": motif}) if motif else ""


def _references(
    parse: Callable[[str], Any],
    path: Callable[[str], str],
    undrawn: frozenset[str],
    *,
    motifs: bool = False,
) -> Callable[[Path, str], list[Shown]]:
    """Les objets rattachés aux éléments d'un fichier BPMN ou DMN, dont le composant remet
    le nom à jour (`references`). Les rattachements `undrawn` portent sur un élément que le
    dessin ne trace pas (processus métier détaillé, collaboration, objet détaillé d'une
    décision) : leur nom ne change pas l'image. `motifs` : le motif de trait réglé pour le
    type de chacun (`_DmnMotifs`)."""

    def shows(root: Path, key: str) -> list[Shown]:
        files = DiskFiles(root)
        try:
            found = parse(files.read_text(path(key)))
        except (OSError, UnicodeDecodeError, ValueError, CartographieError):
            return []
        refs = [r for r in found.references if r.kind not in undrawn]
        styles = _DmnMotifs(files) if motifs and refs else None
        return [Shown(r.key, r.type, style=styles.style(r.type) if styles else "") for r in refs]

    return shows


MODELS = "modeles"
SEQUENCES = "sequences"
PROCESSES = "processus"
DECISIONS = "decisions"
CLASSES = "classes"

# Les pointeurs des quatre genres de la cartographie vont dans `cartographie/`, qu'écrit
# cette capacité : sans elle, lire la cartographie ne permet plus d'y écrire un pointeur
# par un cliché (ticket 61baa446, décision de Gael du 11 décembre 2026 : aligner ces genres
# sur le diagramme de classes).
CARTOGRAPHIE_WRITE = "cartographie:write"

GENRES: dict[str, Genre] = {
    g.slug: g
    for g in (
        Genre(
            MODELS,
            "cartographie:read",
            _model_files,
            _model_pointers,
            is_valid_slug,
            _key_in(MODELS_DIR, (MODEL_SUFFIX, GRAPHIC_SUFFIX), is_valid_slug),
            has_views=True,
            shows=_model_shows,
            settings=_model_settings,
            watches=_model_watches,
            write_capability=CARTOGRAPHIE_WRITE,
            diagram_type=diagram_types.ARCHIMATE,
        ),
        # Ticket f67dbc4b : le Mermaid et son annexe ; les pointeurs vont dans l'annexe. Le
        # nom, la description (ticket 000d3a27), le rattachement et l'origine sont des clés
        # d'Ossie que le composant ne dessine pas : les changer ne demande pas de recalcul.
        Genre(
            SEQUENCES,
            "cartographie:read",
            lambda key: (sequence_path(key), annex_path(key)),
            annex_path,
            _upper_key,
            _key_in(SEQUENCES_DIR, (SEQUENCE_SUFFIX, ANNEX_SUFFIX), is_valid_key, str.upper),
            canonical=str.upper,
            undrawn=frozenset({POINTERS_KEY, NAME_KEY, DESCRIPTION_KEY, DETAIL_KEY, ORIGIN_KEY}),
            # Ticket E5 : les icônes de l'espace citées et l'écart de l'espace.
            settings=_sequence_settings,
            watches=_sequence_watches,
            drawn_settings=_sequence_drawn,
            write_capability=CARTOGRAPHIE_WRITE,
            diagram_type=diagram_types.SEQUENCE,
        ),
        # Ticket 59ac0d8d : le fichier BPMN seul ; ses pointeurs à côté.
        Genre(
            PROCESSES,
            "cartographie:read",
            lambda key: (process_path(key),),
            _beside(PROCESSES_DIR),
            _upper_key,
            _key_in(PROCESSES_DIR, (PROCESS_SUFFIX,), is_valid_key, str.upper),
            canonical=str.upper,
            shows=_references(parse_process, process_path, frozenset({"process", "collaboration"})),
            write_capability=CARTOGRAPHIE_WRITE,
            diagram_type=diagram_types.BPMN,
        ),
        # Ticket acbc47fe : le fichier DMN seul ; le cliché cadre le graphe des décisions.
        # Une table de décision attend un export d'image de urban-dmn (son ticket 884646c9).
        Genre(
            DECISIONS,
            "cartographie:read",
            lambda key: (decision_path(key),),
            _beside(DECISIONS_DIR),
            _upper_key,
            _key_in(DECISIONS_DIR, (DECISION_SUFFIX,), is_valid_key, str.upper),
            canonical=str.upper,
            shows=_references(
                parse_decision, decision_path, frozenset({"definitions"}), motifs=True
            ),
            settings=lambda _root, _key: frozenset({DMN_SETTINGS_PATH}),
            watches=lambda path: path == DMN_SETTINGS_PATH,
            write_capability=CARTOGRAPHIE_WRITE,
            diagram_type=diagram_types.DMN,
        ),
        # Ticket 91a40b5e : le diagramme d'un domaine, d'un dataset ou un diagramme ajouté.
        # Se lit avec les droits de ses écrans (`curation:read`) ; ses GUID vont dans sa
        # mise en page, un fichier du domaine : l'exposer demande de pouvoir modifier les
        # domaines (ticket d3278ec4, décision de Gael du 10 décembre 2026 : « ok »).
        Genre(
            CLASSES,
            "curation:read",
            classes.files,
            classes.pointers_path,
            classes.valid_key,
            lambda _path: None,
            content=classes.content,
            content_inputs=classes.inputs_digest,
            domains=classes.domains_of,
            relocate=classes.relocate,
            write_pointers=classes.write_pointers,
            write_capability="curation:write",
            diagram_type=diagram_types.CLASSES,
        ),
    )
}


def genre_of(slug: str) -> Genre | None:
    return GENRES.get(slug)


class _Memo:
    """Les empreintes de documents générés déjà calculées (ticket 94ec5892), par clé
    d'entrées, les plus anciennes oubliées au-delà de `size`. Partagée par les fils
    d'exécution du processus (`asyncio.to_thread`)."""

    def __init__(self, size: int) -> None:
        self.size = size
        self._found: OrderedDict[str, str | None] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> tuple[bool, str | None]:
        with self._lock:
            if key not in self._found:
                return False, None
            self._found.move_to_end(key)
            return True, self._found[key]

    def put(self, key: str, value: str | None) -> None:
        with self._lock:
            self._found[key] = value
            self._found.move_to_end(key)
            while len(self._found) > self.size:
                self._found.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._found.clear()


# Une entrée par diagramme et par état de ses fichiers : quelques centaines suffisent aux
# diagrammes exposés d'un serveur ; chacune ne pèse que deux empreintes.
_MEMO = _Memo(1024)


def clear_fingerprint_memo() -> None:
    _MEMO.clear()


def _generated(
    root: Path, genre: Genre, key: str, content: Callable[[Path, str], bytes | None]
) -> str | None:
    """L'empreinte d'un document généré, mémorisée sous la clé de ses entrées quand le
    genre en donne une."""
    inputs = genre.content_inputs(root, key) if genre.content_inputs is not None else None
    memo = f"{genre.slug}\0{inputs}" if inputs is not None else None
    if memo is not None:
        known, found = _MEMO.get(memo)
        if known:
            return found
    drawn = content(root, key)
    result = None
    if drawn is not None:
        result = hashlib.sha256(f"{genre.slug}\0".encode() + drawn).hexdigest()
    if memo is not None:
        _MEMO.put(memo, result)
    return result


def fingerprint(
    root: Path, genre: Genre, key: str, version: int = FINGERPRINT_VERSION
) -> str | None:
    """L'empreinte du contenu du document sous `root` ; None s'il n'y est pas. Un lien
    symbolique n'est jamais suivi (il pourrait viser un fichier du serveur). `version` :
    le calcul à faire, celui avec lequel l'empreinte comparée a été faite ; la version 1
    est le calcul d'avant 88dbc03a, sans ce que les réglages dessinent ni l'attribut
    ArchiMate (décision de Gael du 11 décembre 2026) ; la version 2, celui d'avant E5, sans ce
    que les réglages de l'espace dessinent d'une séquence (`drawn_settings`)."""
    legacy = version == LEGACY_VERSION
    if genre.content is not None:
        return _generated(root, genre, key, genre.content)
    files = genre.files(key)
    main = root / files[0]
    if main.is_symlink() or not main.is_file():
        return None
    pointers = genre.pointers(key)
    digest = hashlib.sha256()
    for rel in files:
        path = root / rel
        digest.update(rel.encode("utf-8") + b"\0")
        if path.is_symlink():
            digest.update(b"\x01link")
        else:
            data = path.read_bytes() if path.is_file() else None
            if data is not None and rel == pointers:
                data = _drawn(data, genre.undrawn) or None
            digest.update(b"\x01absent" if data is None else data)
        digest.update(b"\0")
    if genre.shows is not None:
        # Ticket 540dbded : ce que l'image écrit de chaque objet montré (son nom, ou les
        # valeurs que désignent la règle du modèle et les étiquettes), ou son absence ; et
        # ce que les réglages en dessinent (ticket 88dbc03a), seulement s'ils en dessinent
        # quelque chose : l'empreinte des autres documents ne change pas. La version 1
        # (`legacy`) n'y compte ni l'attribut ArchiMate ni ce que dessinent les réglages.
        digest.update(b"\x02noms\0")
        for spot, place, values in shown_names(root, genre, key):
            digest.update(f"{spot.type}/{spot.key}\0{place or ''}\0".encode())
            if place is None:
                digest.update(b"\x01absent")
            elif values is None:
                digest.update(b"\x01illisible")
            else:
                read = dict(zip(spot.paths, values, strict=True))
                kept = spot.legacy if legacy and spot.legacy is not None else spot.paths
                for shown_path in kept:
                    digest.update(f"{shown_path}\0{read[shown_path]}\0".encode())
            if spot.style and not legacy:
                digest.update(b"\x03" + spot.style.encode())
            digest.update(b"\0")
    if genre.drawn_settings is not None and version >= DRAWN_SETTINGS_VERSION:
        # Ticket E5 : seulement quand les réglages en dessinent quelque chose, comme pour
        # `style` ; les versions d'avant n'en comptent rien.
        drawn = genre.drawn_settings(root, key)
        if drawn:
            digest.update(b"\x04reglages\0" + drawn + b"\0")
    return digest.hexdigest()


class _Objects:
    """Les fichiers d'objets d'une vue, lus sans suivre aucun lien symbolique
    (`tree_guard`). Les dossiers des types ne se listent qu'au besoin (clé seule)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.files = DiskFiles(root)
        self._folders: list[str] | None = None

    def folders(self) -> list[str]:
        if self._folders is None:
            base = self.root / OBJECTS_DIR
            found = sorted(p.name for p in base.iterdir()) if is_plain_dir(self.root, base) else []
            self._folders = [f for f in found if is_valid_slug(f)]
        return self._folders

    def resolve(self, spot: Shown) -> str | None:
        """Le fichier de l'objet désigné : par son type et sa clé, sinon (`by_key`) par sa
        clé seule si un seul type la porte. Une clé ou un type mal formés (`..`) ne
        désignent aucun fichier."""
        if not is_valid_key(spot.key):
            return None
        if spot.type and is_valid_slug(spot.type):
            rel = object_path(spot.type, spot.key)
            if self.files.is_file(rel):
                return rel
        if not spot.by_key:
            return None
        found = [
            rel
            for rel in (object_path(folder, spot.key) for folder in self.folders())
            if self.files.is_file(rel)
        ]
        return found[0] if len(found) == 1 else None

    def values(self, rel: str, paths: tuple[str, ...]) -> tuple[str, ...] | None:
        """La valeur de chaque chemin dans l'objet, en JSON stable (`null` : absente) ;
        None si le fichier est illisible."""
        try:
            data = parse_object(self.files.read_text(rel)).document()
        except (OSError, UnicodeDecodeError, CartographieError):
            return None
        return tuple(_value_at(data, path) for path in paths)


def _value_at(data: dict[str, Any], path: str) -> str:
    """La valeur d'un chemin `$.a.b` (la grammaire du composant, `VALUE_PATH`)."""
    value: Any = data
    for part in path.split(".")[1:]:
        value = value.get(part) if isinstance(value, dict) else None
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def shown_objects(
    root: Path, genre: Genre, key: str, objects: _Objects | None = None
) -> list[tuple[Shown, str | None]]:
    """Les objets dont l'image du document montre le nom, chacun avec le fichier qui le
    porte sous `root` (None : introuvable, supprimé, ou clé ambiguë)."""
    if genre.shows is None:
        return []
    objects = objects or _Objects(root)
    return [(spot, objects.resolve(spot)) for spot in sorted(set(genre.shows(root, key)))]


def shown_names(
    root: Path, genre: Genre, key: str
) -> list[tuple[Shown, str | None, tuple[str, ...] | None]]:
    """`shown_objects`, avec les valeurs montrées lues dans chaque fichier (None :
    introuvable ou illisible)."""
    objects = _Objects(root)
    return [
        (spot, rel, objects.values(rel, spot.paths) if rel is not None else None)
        for spot, rel in shown_objects(root, genre, key, objects)
    ]


def _drawn(data: bytes, undrawn: frozenset[str]) -> bytes:
    """Ce que le dessin lit d'un fichier qui tient aussi les pointeurs (annexe d'une
    séquence) : sa forme lue sans les clés `undrawn`, en JSON stable ; vide s'il ne porte
    rien d'autre (le premier cliché d'une séquence sans annexe la crée : rien n'a changé).
    Illisible : tel quel."""
    try:
        value = yaml.safe_load(data.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError):
        return data
    if not isinstance(value, dict):
        return data
    rest = {k: v for k, v in value.items() if k not in undrawn}
    if not rest:
        return b""
    return json.dumps(rest, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")


def document_of(path: str) -> tuple[Genre, str] | None:
    """Le genre et la clé du document dont `path` est un fichier de contenu ; None pour
    un autre fichier (le fichier de pointeurs compris)."""
    for genre in GENRES.values():
        key = genre.key_of(path)
        if key is not None:
            return genre, key
    return None
