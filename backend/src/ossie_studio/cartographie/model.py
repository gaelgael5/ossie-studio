"""Format d'un type et d'un objet de cartographie (enabler f8167ae1).

**Type de l'espace** — `cartographie/types/<slug>.schema.yaml` : un type
ArchiMate 3.2 (`x-archimate`) et un nom donné par la personne (`title`), sous la
forme d'un JSON Schema 2020-12 écrit en YAML. `properties` ne porte que les
propriétés **ajoutées** ; la base (clé, nom, documentation, attributs propres au
type ArchiMate) vient du catalogue et n'est pas réécrite. Le slug (nom du
fichier) et `x-archimate` sont figés ; renommer change le `title`. Un type porte un
**trigramme**, `x-trigram` (trois lettres A-Z, ticket 68e9dbd1) : obligatoire à la création,
modifiable, unique parmi les types ; un type d'avant ce ticket peut ne pas en avoir.

**Objet** — un fichier par objet, `cartographie/objets/<slug du type>/<clé en
minuscules>.yaml` : `cle`, `type`, `nom`, `documentation` (markdown), et
`proprietes` (attributs ArchiMate et propriétés ajoutées, validés par le schéma
du type). Une **relation** est un objet comme les autres, avec `source` et
`cible`. La clé fonctionnelle (majuscules, chiffres, tirets) est unique **dans son
type** et figée : l'identité d'un objet est `(type, clé)` (ticket 421832ee, Gael :
« On assure l'unicité uniquement dans un type »). Une relation désigne ses
extrémités par `<slug du type>/<CLÉ>` (`source: application-agent/APP-01`) ; une
clé seule (forme d'avant) se lit encore quand elle n'existe que dans un type, et
devient `type/CLÉ` à la prochaine écriture de la relation. Un objet ne porte pas de
trigramme : il porte sur les types (`x-trigram`) ; l'ancien `_key` des objets est retiré
(ticket cbd86bc0, `trigram_cleanup.py`).

Écriture : un fichier **neuf** suit l'ordre de `document()` (même contenu, mêmes
octets) ; un fichier existant est réécrit en aller-retour (`roundtrip.py`) — seules les
lignes qui changent bougent, une clé ajoutée va à la fin ou à sa place alphabétique.
Deux objets de même contenu n'ont donc pas forcément les mêmes octets (décision de Gael,
ticket 19102d5c : l'aller-retour l'emporte, pour des `git diff` lisibles).
"""

from __future__ import annotations

import math
import posixpath
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ossie_studio.cartographie.catalog import ArchimateType, Catalog
from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.referentiels.model import check_property, dump_model, property_keyword_problems
from ossie_studio.schema_extend import property_renames as schema_property_renames
from ossie_studio.schema_guard import guarded_validator
from ossie_studio.slugs import is_valid_slug

CARTO_DIR = "cartographie"
TYPES_DIR = f"{CARTO_DIR}/types"
OBJECTS_DIR = f"{CARTO_DIR}/objets"
TYPE_SUFFIX = ".schema.yaml"
OBJECT_SUFFIX = ".yaml"
ARCHIMATE_KEY = "x-archimate"
# Les standards des documents qui détaillent les objets du type (ticket 2b16e67b, epic
# DMN) : valeurs d'une liste fermée ; absente, le type n'a pas de document de détail.
# Chaque standard n'est permis que sur certains types ArchiMate (`DETAIL_BASES`). Un type
# peut en accepter plusieurs (ticket 2e089666) : `x-details` porte alors une liste ; une
# valeur seule reste écrite telle quelle (`x-details: dmn`). On en ajoute ou en retire
# après la création ; retirer un standard qui a des documents rattachés est refusé.
DETAILS_KEY = "x-details"
# Le trigramme d'un type (ticket 68e9dbd1, epic 2908ef8e, Gael 10/12/2026) : trois lettres
# A-Z, donné à la création du type, figé une fois enregistré (ticket 590b2342), unique parmi
# les types de la cartographie (`trigram.py`). Seuls les types en portent un (ticket cbd86bc0).
TYPE_TRIGRAM_KEY = "x-trigram"
# Le style du trait des relations d'un type (ticket 19e6b7fe, epic « Style des relations par
# type », Gael 15/12/2026 : « je voudrais avoir le choix de la mise en forme »). Les clés et
# les valeurs sont exactement celles du `RelationStyle` d'urban-archimate (et du
# `MessageStyle` d'urban-sequence) : l'écran transmet le réglage au composant sans le
# traduire. Il appartient au type (publié avec lui, dans son historique Git), jamais à un
# fichier de réglages à part. Seuls les types de relation en portent un.
STYLE_KEY = "x-style"
STYLE_PATTERN, STYLE_COLOR, STYLE_WIDTH = "motif", "couleur", "epaisseur"
STYLE_PATTERNS = ("plein", "tirets", "pointilles")
STYLE_WIDTH_MIN, STYLE_WIDTH_MAX = 1, 6
# Une couleur CSS `#rrggbb` seulement : la forme que rend un sélecteur de couleur, et la
# seule qu'on sait montrer et comparer partout (composant, aperçu, exports).
_STYLE_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
# Un type de relation « vu comme un objet » (ticket 09a64d56, Gael 16/12/2026 : « dans la fenêtre
# de recherche je voudrais que les flux soient vus comme des objets »). Booléen du schéma du type,
# donc publié avec lui et dans son historique Git, jamais gardé dans le navigateur. Seuls les types
# de relation en portent un ; décoché, la clé est absente (le fichier garde ses octets).
AS_OBJECT_KEY = "x-as-object"
# Un type « associable aux sources » (ticket de0043eb, epic 672f74a7) : ses objets peuvent être
# le propriétaire d'un contrat, et demain celui d'une source. Gael, 17/12/2026 : « c est dans la
# fiche du type que l'on coche que ce type peut être dans la liste des types associables aux
# sources. par contre c est forcement un objet de la catégorie composant ou service
# applicatif ». Booléen du schéma du type, comme `x-as-object` : décoché, la clé est absente.
SOURCE_OWNER_KEY = "x-source-owner"
SOURCE_OWNER_BASES = ("ApplicationComponent", "ApplicationService")
# L'icône des objets du type quand ils sont participants d'une séquence (enabler 45ff9e2d, epic
# 35d47731) : le nom d'une icône du catalogue (`sequence_icons.py`), proposée quand on lie un
# participant à un objet du type. Rangée sur le type (Gael, 18/12/2026 : « Sur le type, ok ») :
# un seul propriétaire, et renommer ou supprimer le type emporte l'association. Sans icône, la
# clé est absente (le fichier garde ses octets).
SEQUENCE_ICON_KEY = "x-sequence-icon"
# Un nom d'icône est un slug : il devient un nom de fichier et une valeur de l'annexe.
ICON_NAME_MAX = 64
_ICON_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def is_valid_icon_name(name: object) -> bool:
    """Un nom d'icône de séquence : minuscules, chiffres et tirets, 64 caractères au plus."""
    return isinstance(name, str) and len(name) <= ICON_NAME_MAX and bool(_ICON_NAME.fullmatch(name))


BPMN, DMN, SEQUENCE = "bpmn", "dmn", "sequence"
DETAIL_STANDARDS = (BPMN, DMN, SEQUENCE)
BUSINESS_PROCESS = "BusinessProcess"
# Les types ArchiMate sur lesquels chaque standard est permis. Une séquence montre qui
# échange avec qui pour obtenir un résultat : la définition de l'interaction ArchiMate
# (ticket 53812186, epic « Cartographie — diagrammes de séquence », Gael 2/12/2026).
DETAIL_BASES: dict[str, tuple[str, ...]] = {
    BPMN: (BUSINESS_PROCESS,),
    DMN: (BUSINESS_PROCESS,),
    SEQUENCE: ("BusinessInteraction", "ApplicationInteraction"),
}


def details_allowed(archimate: str) -> tuple[str, ...]:
    """Les standards de détail permis sur un type ArchiMate, dans l'ordre de la liste."""
    return tuple(s for s in DETAIL_STANDARDS if archimate in DETAIL_BASES[s])


def details_value(value: Any) -> tuple[str, ...] | None:
    """`x-details` tel qu'écrit, en liste : une valeur seule (`dmn`, forme d'avant le
    ticket 2e089666) ou une liste (`[bpmn, dmn]`). None : clé absente (ou vide). Une
    valeur écrite à la main est gardée telle quelle, pour être signalée si elle n'est pas
    attendue (jamais devinée)."""
    if value is None or value == "":
        return None
    if isinstance(value, list | tuple):
        return tuple(str(v) for v in value)
    return (str(value),)


def ordered_details(value: Any) -> tuple[str, ...]:
    """Des standards choisis (à l'écran, par l'API) : sans doublon, dans l'ordre de la
    liste fermée ; une valeur inconnue suit, telle quelle, pour être refusée."""
    given = [v.strip() for v in details_value(value) or ()]
    known = [s for s in DETAIL_STANDARDS if s in given]
    unknown = [v for v in dict.fromkeys(given) if v and v not in DETAIL_STANDARDS]
    return tuple(known + unknown)


# Écarts aux relations permises par ArchiMate, côté type source (ticket 2643fd8f) :
# `desactivees` et `ajoutees`, chacune une liste de { relation, cibles }.
RELATIONS_KEY = "x-relations"
DISABLED = "desactivees"
ADDED = "ajoutees"
# La base de tout objet, hors `proprietes` : (nom, type, requis).
BASE_PROPERTIES: tuple[tuple[str, str, bool], ...] = (
    ("cle", "string", True),
    ("nom", "string", True),
    ("documentation", "string", False),
)
_KEY = re.compile(r"^[A-Z0-9]+(?:-[A-Z0-9]+)*$")
# L'extrémité d'une relation : `<slug du type>/<CLÉ>`, ou une clé seule (forme d'avant
# le ticket 421832ee, lue tant qu'elle n'est pas ambiguë).
_END = re.compile(r"^(?:[a-z0-9]+(?:-[a-z0-9]+)*/)?[A-Z0-9]+(?:-[A-Z0-9]+)*$")
REF_SEPARATOR = "/"
_PROPERTY_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
# Clé du verrou de fiche dans le fichier d'un objet (ticket fb3e6ee5).
LOCKED_KEY = "locked"
# L'ancien trigramme des objets (ticket 77a0c330), retiré en phase 3 (ticket cbd86bc0, Gael
# 10/12/2026 : « dans la phase 3 on supprimera le champs x-trigram dans les objets ») : le
# trigramme porte sur les types. Gardé comme nom seulement, pour le refuser à l'écriture
# (Gael 11/12/2026 : refus clair plutôt que perte silencieuse) et le retirer des fichiers.
REMOVED_OBJECT_TRIGRAM_KEY = "_key"
_TRIGRAM = re.compile(r"^[A-Z]{3}$")
# La saisie avant mise en majuscules : la forme se vérifie AVANT `upper()`, sinon « mß »
# deviendrait le trigramme valide « MSS » (« ß ».upper() == « SS »).
_TRIGRAM_INPUT = re.compile(r"^[A-Za-z]{3}$")


def is_valid_key(key: str) -> bool:
    """Clé fonctionnelle : majuscules, chiffres et tirets simples."""
    return bool(_KEY.fullmatch(key))


def is_valid_trigram(value: str) -> bool:
    """Trigramme : exactement trois lettres majuscules A-Z."""
    return bool(_TRIGRAM.fullmatch(value))


def normalized_trigram(value: str) -> str:
    """La saisie d'un trigramme telle qu'elle s'écrit : blancs autour retirés, puis mise en
    majuscules si ce sont bien trois lettres A-Z (décision 2 du ticket 77a0c330). Toute autre
    saisie est rendue rognée, telle quelle, pour être refusée par `check_object` avec ce que
    la personne a tapé."""
    stripped = value.strip()
    return stripped.upper() if _TRIGRAM_INPUT.fullmatch(stripped) else stripped


def property_renames(before: CartoType, after: CartoType) -> dict[str, str]:
    """Les propriétés renommées entre deux versions d'un type (ticket 859579bb) : la
    règle commune à tous les schémas (`schema_extend.property_renames`)."""
    return schema_property_renames(before.properties, after.properties)


def object_ref(type_slug: str, key: str) -> str:
    """L'identifiant d'un objet dans l'espace : `<slug du type>/<CLÉ>`."""
    return f"{type_slug}{REF_SEPARATOR}{key}"


def split_ref(value: str) -> tuple[str | None, str]:
    """(type, clé) d'une désignation `type/CLÉ` ; (None, clé) pour une clé seule."""
    type_slug, separator, key = value.rpartition(REF_SEPARATOR)
    return (type_slug, key) if separator else (None, value)


def type_path(slug: str) -> str:
    return f"{TYPES_DIR}/{slug}{TYPE_SUFFIX}"


def object_path(type_slug: str, key: str) -> str:
    """Le chemin d'un objet, déduit de son type et de sa clé (jamais choisi)."""
    return f"{OBJECTS_DIR}/{type_slug}/{key.lower()}{OBJECT_SUFFIX}"


def is_empty(value: Any) -> bool:
    """Une valeur facultative vide : elle n'est pas écrite."""
    return value is None or value == "" or value == [] or value == {}


def non_finite_numbers(properties: Mapping[str, Any]) -> dict[str, float]:
    """Les nombres non finis (NaN, ±Infinity) des propriétés d'un objet, par chemin
    (`volume`, `mesures/1`, `bornes/min`), dans l'ordre des chemins."""
    found: dict[str, float] = {}
    # Parcours par pile, pas par récursion : la profondeur d'une valeur imbriquée ne dépend
    # que de l'appelant, et le schéma ne la borne pas là où il ne descend pas (objet libre).
    stack: list[tuple[tuple[str, ...], Any]] = [((), properties)]
    while stack:
        where, value = stack.pop()
        if isinstance(value, float):
            if not math.isfinite(value):
                found["/".join(where)] = value
        elif isinstance(value, Mapping):
            stack.extend(((*where, str(key)), item) for key, item in value.items())
        elif isinstance(value, list):
            stack.extend(((*where, str(index)), item) for index, item in enumerate(value))
    return dict(sorted(found.items()))


# --- Types --------------------------------------------------------------------------------


@dataclass
class CartoType:
    slug: str
    title: str
    archimate: str
    properties: dict[str, Any] = field(default_factory=dict)  # propriétés ajoutées
    required: list[str] = field(default_factory=list)
    # Écarts aux relations d'ArchiMate (ticket 2643fd8f) : slug d'un type de
    # relation de l'espace → slugs des types cibles. On ne stocke que les écarts,
    # pour qu'une mise à jour de la table d'ArchiMate s'applique aux couples non
    # touchés.
    disabled: dict[str, list[str]] = field(default_factory=dict)
    added: dict[str, list[str]] = field(default_factory=dict)
    # `x-details` tel qu'écrit, en liste (ticket 2e089666) : None, clé absente ; une valeur
    # hors liste est signalée.
    details: tuple[str, ...] | None = None
    # `x-trigram` (ticket 68e9dbd1) : None, clé absente (un écrivain qui ne l'envoie pas
    # garde celui du type, `trigram.keep_type_trigram`) ; "" : pas de trigramme ; sinon sa
    # valeur, telle qu'écrite (une forme invalide écrite à la main est signalée).
    trigram: str | None = None
    # La description du type (Gael, 13/12/2026 : « j'ai besoin d'un champ description sur
    # les types »), en mot-clé standard de JSON Schema plutôt qu'en extension `x-` : tout
    # lecteur de schéma la comprend. Vide : clé absente, un type existant garde ses octets.
    description: str = ""
    # `x-style` tel qu'écrit (ticket 19e6b7fe) : None, clé absente ; une valeur mal formée
    # écrite à la main est gardée telle quelle pour être signalée (`check_type`) ; ce qui
    # est transmis aux dessins passe par `relation_style`, champ par champ.
    style: Any = None
    # `x-as-object` tel qu'écrit (ticket 09a64d56) : None, clé absente ; une valeur qui n'est
    # pas un booléen, écrite à la main, est gardée telle quelle pour être signalée.
    as_object: Any = None
    # `x-source-owner` tel qu'écrit (ticket de0043eb), même règle que `as_object`.
    source_owner: Any = None
    # `x-sequence-icon` tel qu'écrit (enabler 45ff9e2d) : None, clé absente ; une valeur mal
    # formée écrite à la main est gardée pour être signalée (`sequence_icon_problems`).
    sequence_icon: Any = None

    def document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {"title": self.title}
        if self.description.strip():
            doc["description"] = self.description.strip()
        doc[ARCHIMATE_KEY] = self.archimate
        if self.trigram:
            doc[TYPE_TRIGRAM_KEY] = self.trigram
        if self.details:
            # Une valeur seule s'écrit comme avant (`x-details: bpmn`) : les types d'un
            # espace existant gardent leurs octets ; plusieurs, en liste.
            doc[DETAILS_KEY] = self.details[0] if len(self.details) == 1 else list(self.details)
        # Sans réglage, pas de clé (jamais `x-style: {}`) : un type sans style garde ses
        # octets, et revenir à la notation retire la clé (critère 2 du ticket 19e6b7fe).
        if not is_empty(self.style):
            doc[STYLE_KEY] = self.style
        # Décoché = clé absente, jamais `x-as-object: false` (critère 1 du ticket 09a64d56).
        if self.as_object is not None and self.as_object is not False:
            doc[AS_OBJECT_KEY] = self.as_object
        if self.source_owner is not None and self.source_owner is not False:
            doc[SOURCE_OWNER_KEY] = self.source_owner
        if self.sequence_icon is not None and self.sequence_icon != "":
            doc[SEQUENCE_ICON_KEY] = self.sequence_icon
        doc["type"] = "object"
        if self.properties:
            doc["properties"] = self.properties
        if self.required:
            doc["required"] = list(self.required)
        relations = _relations_document(self.disabled, self.added)
        if relations:
            doc[RELATIONS_KEY] = relations
        return doc


def _relations_document(
    disabled: dict[str, list[str]], added: dict[str, list[str]]
) -> dict[str, Any]:
    """Forme écrite des écarts, triée (même contenu, mêmes octets) ; vide si aucun."""
    out: dict[str, Any] = {}
    for key, couples in ((DISABLED, disabled), (ADDED, added)):
        entries = [
            {"relation": rel, "cibles": sorted(set(targets))}
            for rel, targets in sorted(couples.items())
            if targets
        ]
        if entries:
            out[key] = entries
    return out


def parse_relations(data: Any) -> tuple[dict[str, list[str]], dict[str, list[str]], list[str]]:
    """Lit `x-relations` : (désactivés, ajoutés, problèmes de forme). Une forme
    illisible est signalée (chemin dans `x-relations`), jamais devinée."""
    disabled: dict[str, list[str]] = {}
    added: dict[str, list[str]] = {}
    problems: list[str] = []
    if data is None:
        return disabled, added, problems
    if not isinstance(data, dict):
        return disabled, added, [RELATIONS_KEY]
    for key in sorted(set(data) - {DISABLED, ADDED}):
        problems.append(f"{RELATIONS_KEY}/{key}")
    for key, into in ((DISABLED, disabled), (ADDED, added)):
        entries = data.get(key) or []
        if not isinstance(entries, list):
            problems.append(f"{RELATIONS_KEY}/{key}")
            continue
        for i, entry in enumerate(entries):
            where = f"{RELATIONS_KEY}/{key}/{i}"
            relation = entry.get("relation") if isinstance(entry, dict) else None
            targets = entry.get("cibles") if isinstance(entry, dict) else None
            if (
                not isinstance(relation, str)
                or not isinstance(targets, list)
                or not all(isinstance(t, str) for t in targets)
                or set(entry) - {"relation", "cibles"}
            ):
                problems.append(where)
                continue
            into.setdefault(relation, [])
            into[relation] = sorted(set(into[relation]) | set(targets))
    return disabled, added, problems


def parse_type(slug: str, text: str) -> CartoType:
    """Lit `<slug>.schema.yaml`. Lève CartographieError « type_unreadable »."""
    try:
        data = load_schema(text)
    except SchemaReadError as exc:
        raise CartographieError("type_unreadable", detail=str(exc)) from None
    if not isinstance(data, dict):
        raise CartographieError("type_unreadable", detail="not a mapping")
    properties = data.get("properties")
    required = data.get("required")
    disabled, added, problems = parse_relations(data.get(RELATIONS_KEY))
    if problems:
        raise CartographieError("type_unreadable", detail=f"forme illisible : {problems[0]}")
    return CartoType(
        slug=slug,
        title=str(data.get("title") or ""),
        archimate=str(data.get(ARCHIMATE_KEY) or ""),
        properties=properties if isinstance(properties, dict) else {},
        required=[str(r) for r in required] if isinstance(required, list) else [],
        disabled=disabled,
        added=added,
        details=details_value(data.get(DETAILS_KEY)),
        trigram=_parse_trigram(data.get(TYPE_TRIGRAM_KEY)),
        description=_description(data.get("description")),
        style=data.get(STYLE_KEY),
        as_object=data.get(AS_OBJECT_KEY),
        source_owner=data.get(SOURCE_OWNER_KEY),
        sequence_icon=data.get(SEQUENCE_ICON_KEY),
    )


def _style_field_problem(name: str, value: Any) -> bool:
    """Vrai si ce champ de `x-style` n'a pas une valeur attendue (champ inconnu compris)."""
    if name == STYLE_PATTERN:
        return value not in STYLE_PATTERNS
    if name == STYLE_COLOR:
        return not isinstance(value, str) or not _STYLE_COLOR.fullmatch(value)
    if name == STYLE_WIDTH:
        # Un booléen YAML (`epaisseur: yes`) n'est pas un nombre, même si Python le compte.
        return (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not STYLE_WIDTH_MIN <= value <= STYLE_WIDTH_MAX
        )
    return True


def style_problems(ctype: CartoType, base: ArchimateType | None) -> list[Problem]:
    """Les problèmes de `x-style` (ticket 19e6b7fe, critères 3 et 4) : posé sur un type qui
    n'est pas une relation, forme qui n'est pas un objet, ou champ par champ (motif inconnu,
    couleur qui n'est pas `#rrggbb`, épaisseur hors de 1 à 6, champ inconnu)."""
    if is_empty(ctype.style):
        return []
    where = type_path(ctype.slug)
    if base is not None and not base.is_relation:
        return [Problem(where, "type_style_not_relation", ctype.archimate, field=STYLE_KEY)]
    if not isinstance(ctype.style, Mapping):
        return [Problem(where, "type_style_invalid", str(ctype.style), field=STYLE_KEY)]
    return [
        Problem(where, "type_style_invalid", str(value), field=f"{STYLE_KEY}/{name}")
        for name, value in ctype.style.items()
        if _style_field_problem(str(name), value)
    ]


def relation_style(ctype: CartoType, base: ArchimateType | None) -> dict[str, Any] | None:
    """Le style que les dessins reçoivent (`setRelationStyles` d'urban-archimate) : les seuls
    champs valides de `x-style`, sur un type de relation. Une valeur écrite à la main qui ne
    va pas est ignorée champ par champ (signalée par `style_problems`) : un motif inconnu ne
    fait pas perdre la couleur. None : rien à transmettre, le trait suit la notation."""
    if base is None or not base.is_relation or not isinstance(ctype.style, Mapping):
        return None
    kept = {
        name: value
        for name in (STYLE_PATTERN, STYLE_COLOR, STYLE_WIDTH)
        if name in ctype.style and not _style_field_problem(name, value := ctype.style[name])
    }
    return kept or None


def as_object_problems(ctype: CartoType, base: ArchimateType | None) -> list[Problem]:
    """Les problèmes de `x-as-object` (ticket 09a64d56, critère 2) : posé sur un type qui n'est
    pas une relation, ou avec une valeur qui n'est pas un booléen."""
    if ctype.as_object is None:
        return []
    where = type_path(ctype.slug)
    if base is not None and not base.is_relation:
        return [Problem(where, "type_as_object_not_relation", ctype.archimate, field=AS_OBJECT_KEY)]
    if not isinstance(ctype.as_object, bool):
        return [Problem(where, "type_as_object_invalid", str(ctype.as_object), field=AS_OBJECT_KEY)]
    return []


def seen_as_object(ctype: CartoType, base: ArchimateType | None) -> bool:
    """Vrai pour un type de relation coché « vu comme un objet » ; toute autre valeur (type
    d'élément, valeur qui n'est pas un booléen) est ignorée, et signalée par `as_object_problems`."""
    return base is not None and base.is_relation and ctype.as_object is True


def source_owner_problems(ctype: CartoType) -> list[Problem]:
    """Les problèmes de `x-source-owner` (ticket de0043eb, critère 2) : posé sur un type qui
    n'est ni un composant ni un service applicatif, ou avec une valeur qui n'est pas un
    booléen. Signalés, jamais effacés : le fichier garde ce que la personne a écrit."""
    if ctype.source_owner is None:
        return []
    where = type_path(ctype.slug)
    if ctype.archimate not in SOURCE_OWNER_BASES:
        return [
            Problem(where, "type_source_owner_not_allowed", ctype.archimate, field=SOURCE_OWNER_KEY)
        ]
    if not isinstance(ctype.source_owner, bool):
        return [
            Problem(
                where, "type_source_owner_invalid", str(ctype.source_owner), field=SOURCE_OWNER_KEY
            )
        ]
    return []


def sequence_icon_problems(ctype: CartoType) -> list[Problem]:
    """Le problème de `x-sequence-icon` (enabler 45ff9e2d) : une valeur qui n'est pas un nom
    d'icône. Signalé, jamais effacé. Une icône absente du catalogue se contrôle avec lui, à
    la publication (ticket b5d89076) : un type ne connaît pas les icônes de l'espace."""
    if ctype.sequence_icon is None or is_valid_icon_name(ctype.sequence_icon):
        return []
    return [
        Problem(
            type_path(ctype.slug),
            "type_sequence_icon_invalid",
            str(ctype.sequence_icon),
            field=SEQUENCE_ICON_KEY,
        )
    ]


def is_source_owner(ctype: CartoType | None) -> bool:
    """Vrai pour un type coché « associable aux sources » dont l'élément ArchiMate le permet ;
    toute autre valeur est ignorée (le type n'est pas associable), et signalée par
    `source_owner_problems`."""
    return (
        ctype is not None and ctype.archimate in SOURCE_OWNER_BASES and ctype.source_owner is True
    )


def _description(value: Any) -> str:
    """La description d'un type : un texte, sans espaces au bord ; autre chose (écrit à la
    main) n'en est pas une."""
    return value.strip() if isinstance(value, str) else ""


def dump_type(ctype: CartoType) -> str:
    return dump_model(ctype.document())


def check_type(ctype: CartoType, catalog: Catalog) -> list[Problem]:
    """Les problèmes d'un type (liste vide : type valide)."""
    where = type_path(ctype.slug)
    problems: list[Problem] = []
    if not is_valid_slug(ctype.slug):
        problems.append(Problem(where, "type_slug_invalid", ctype.slug))
    if not ctype.title.strip():
        problems.append(Problem(where, "type_title_missing"))
    # Seul un trigramme donné est contrôlé ici : l'absence (types d'avant le ticket 68e9dbd1)
    # n'est refusée qu'à la création, et le doublon dépend des autres types (`trigram.py`).
    if ctype.trigram and not is_valid_trigram(ctype.trigram):
        problems.append(
            Problem(where, "type_trigram_invalid", ctype.trigram, field=TYPE_TRIGRAM_KEY)
        )
    base = catalog.get(ctype.archimate)
    if base is None:
        problems.append(Problem(where, "type_archimate_unknown", ctype.archimate))
    reserved = {a.name for a in base.attributes} if base else set()
    for name, schema in ctype.properties.items():
        if not _PROPERTY_NAME.fullmatch(str(name)):
            problems.append(Problem(where, "property_name_invalid", field=str(name)))
        elif name in reserved:
            problems.append(Problem(where, "property_reserved", field=str(name)))
        problems.extend(
            Problem(where, p.code, p.detail, field=p.path)
            for p in check_property(schema, str(name))
        )
    for name in ctype.required:
        if name not in ctype.properties:
            problems.append(Problem(where, "required_unknown", field=name))
    # Chaque standard de la liste (ticket 2e089666) : inconnu, ou non permis sur le type
    # ArchiMate (signalé une fois, le type ArchiMate en cause).
    not_allowed = Problem(where, "type_details_not_allowed", ctype.archimate, field=DETAILS_KEY)
    for value in dict.fromkeys(ctype.details or ()):
        if value not in DETAIL_STANDARDS:
            problems.append(Problem(where, "type_details_unknown", value, field=DETAILS_KEY))
        elif ctype.archimate not in DETAIL_BASES[value] and not_allowed not in problems:
            problems.append(not_allowed)
    problems.extend(style_problems(ctype, base))
    problems.extend(as_object_problems(ctype, base))
    problems.extend(source_owner_problems(ctype))
    problems.extend(sequence_icon_problems(ctype))
    return problems


def type_keyword_problems(ctype: CartoType) -> list[Problem]:
    """Les problèmes des mots-clés des propriétés ajoutées (faille H5 : hors liste blanche,
    `$ref`, motif hors RE2, valeur hors du méta-schéma). Sans effet à la validation des
    objets, ils ne refusent que l'écriture du type ; la publication les signale sans
    bloquer. `check_type` n'en dit rien : la lecture de l'espace ne s'en soucie pas."""
    where = type_path(ctype.slug)
    return [
        Problem(where, p.code, p.detail, field=p.path)
        for name, schema in ctype.properties.items()
        for p in property_keyword_problems(schema, str(name))
    ]


# Relation Flux → contrats (ticket 38b57b11, epic « Contrats ») : une liste de
# { contrat, operation facultative } — ou { contrat, fichier facultatif } pour un contrat
# de fichiers (ticket 9d0054a7). Gael : « c'est un array » ; « le contrat + commande
# optionnelle ». Depuis le ticket 0318d40d, ce n'est plus une propriété du Flux : c'est la
# section `contrats` des liens de tout objet (`object_links`), rangés hors de son fichier ;
# `proprietes.contrats` n'est plus que l'ancienne place, lue jusqu'à la migration.
FLOW_ARCHIMATE = "Flow"
FLOW_CONTRACTS = "contrats"
# Clé d'un schéma complémentaire ou d'un fichier d'un contrat de fichiers (même règle que
# `contrats/schema_model.py` et `contrats/files_model.py`, recopiée : l'espace Contrats
# lit la cartographie, pas l'inverse).
_SCHEMA_KEY = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def flow_contracts_schema() -> dict[str, Any]:
    """Le schéma d'une liste de contrats liés (ticket 0318d40d : les entrées de la section
    `contrats` des liens d'un objet, et l'ancienne propriété d'un flux pas encore migré).
    `x-flow-contracts` servait à l'écran quand c'était une propriété ; la validation
    l'ignore."""
    return {
        "type": "array",
        "title": "Contrats",
        "x-archimate": True,
        "x-flow-contracts": True,
        "items": {
            "type": "object",
            "properties": {
                "contrat": {"type": "string", "title": "Contrat", "pattern": _KEY.pattern},
                "operation": {"type": "string", "title": "Opération", "minLength": 1},
                # Schéma complémentaire de cette opération et sa version (ticket 3d6e0c06) :
                # facultatifs ; version absente = la dernière.
                "schema": {"type": "string", "title": "Schéma", "pattern": _SCHEMA_KEY.pattern},
                "version": {"type": "string", "title": "Version du schéma", "minLength": 1},
                # Fichier d'un contrat de fichiers (ticket 9d0054a7) : sa clé, facultative,
                # au même niveau que l'opération d'un contrat d'API. Jamais une valeur de
                # la colonne qui commande (décision de Gael : le sens d'une valeur s'écrit
                # une fois, dans le contrat).
                "fichier": {"type": "string", "title": "Fichier", "pattern": _SCHEMA_KEY.pattern},
            },
            "required": ["contrat"],
            # Refusé à l'écriture : un schéma n'a de sens que sous une opération, une
            # version que sous un schéma (critère 2 du ticket 3d6e0c06).
            "dependentRequired": {"schema": ["operation"], "version": ["schema"]},
            # Une entrée cite une opération (contrat d'API) ou un fichier (contrat de
            # fichiers), pas les deux.
            "dependentSchemas": {"fichier": {"not": {"required": ["operation"]}}},
            "additionalProperties": False,
        },
    }


def properties_schema(ctype: CartoType, base: ArchimateType | None) -> dict[str, Any]:
    """Le schéma des `proprietes` d'un objet de ce type : attributs propres au type
    ArchiMate, puis propriétés ajoutées ; rien d'autre n'est accepté. Les contrats d'un
    flux n'en font plus partie (ticket 0318d40d) : ce sont des liens, rangés hors du
    fichier de l'objet (`object_links`)."""
    properties: dict[str, Any] = {a.name: a.schema() for a in (base.attributes if base else ())}
    properties.update(ctype.properties)
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if ctype.required:
        schema["required"] = list(ctype.required)
    return schema


def object_document_schema(ctype: CartoType, base: ArchimateType | None) -> dict[str, Any]:
    """Le schéma effectif d'un objet de ce type, tel que son fichier l'écrit : la
    base (clé, nom, documentation ; source et cible pour une relation) puis
    `proprietes` (attributs ArchiMate et propriétés ajoutées). Lu par l'agent
    (`read_schema`, ticket 06ef8679) ; les règles qui dépendent des autres objets
    (clé unique, relation permise) restent dans le service."""
    properties: dict[str, Any] = {
        "cle": {"type": "string", "pattern": _KEY.pattern},
        "type": {"const": ctype.slug},
    }
    required = ["cle", "type", "nom"]
    if base is not None and base.is_relation:
        properties["source"] = {"type": "string", "pattern": _END.pattern}
        properties["cible"] = {"type": "string", "pattern": _END.pattern}
        required += ["source", "cible"]
    properties["nom"] = {"type": "string", "minLength": 1}
    properties["documentation"] = {"type": "string"}
    properties["proprietes"] = properties_schema(ctype, base)
    # Tags gouvernés (ticket 77a27410) : leur appartenance au vocabulaire de la Gouvernance
    # est vérifiée par la route qui les pose (`object_tags`), pas par ce schéma.
    properties["tags"] = {"type": "array", "items": {"type": "string"}, "uniqueItems": True}
    # Verrou de fiche (ticket fb3e6ee5) : posé ou levé par sa route (`object_lock`).
    properties[LOCKED_KEY] = {"type": "boolean"}
    return {
        "title": ctype.title,
        ARCHIMATE_KEY: ctype.archimate,
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


# --- Objets -------------------------------------------------------------------------------


@dataclass
class CartoObject:
    key: str
    type: str  # slug d'un type de l'espace
    name: str
    documentation: str = ""
    properties: dict[str, Any] = field(default_factory=dict)
    source: str | None = None  # relation : `type/CLÉ` de l'objet (ou de la relation) source
    target: str | None = None  # relation : `type/CLÉ` de la cible
    # Tags gouvernés (ticket 77a27410, clé `tags` du fichier). None : la clé est absente du
    # fichier, ou l'auteur de l'écriture (import, fiche, modèle, agent) ne la donne pas — les
    # écritures (`space.save_object`, `save_objects`) gardent alors les tags déjà posés : un
    # import qui met à jour un objet ne doit pas effacer ceux posés à la main.
    tags: tuple[str, ...] | None = None
    # Verrou posé sur la fiche (ticket fb3e6ee5, clé `locked` du fichier). None : la clé est
    # absente, ou l'écriture ne le donne pas — gardé alors comme les tags (`space.keep_marks`) :
    # un import qui met à jour un objet verrouillé le laisse verrouillé (critère 6).
    locked: bool | None = None

    @property
    def ref(self) -> str:
        """Son identifiant dans l'espace : `<type>/<CLÉ>`."""
        return object_ref(self.type, self.key)

    @property
    def is_relation(self) -> bool:
        return self.source is not None or self.target is not None

    def document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {"cle": self.key}
        doc["type"] = self.type
        if self.source is not None:
            doc["source"] = self.source
        if self.target is not None:
            doc["cible"] = self.target
        doc["nom"] = self.name
        if self.documentation:
            doc["documentation"] = self.documentation
        properties = {k: v for k, v in self.properties.items() if not is_empty(v)}
        if properties:
            doc["proprietes"] = properties
        # Liste vide = clé absente (ticket 77a27410 : retirer le dernier tag fait disparaître
        # la clé, jamais `tags: []`).
        if self.tags:
            doc["tags"] = list(self.tags)
        # Déverrouillé = clé absente, jamais `locked: false` (même logique que les tags).
        if self.locked:
            doc[LOCKED_KEY] = True
        return doc


def _parse_tags(value: Any) -> tuple[str, ...] | None:
    # Une clé `tags` mal formée (écrite à la main) ne rend pas l'objet illisible, comme
    # pour un contrat (`contrats/format.py`) : un objet illisible disparaîtrait des listes
    # et des modèles pour un défaut de classement. Elle se lit comme absente.
    if not isinstance(value, list):
        return None
    return tuple(v for v in value if isinstance(v, str))


def _parse_trigram(value: Any) -> str | None:
    # Écrit à la main, il est lu tel quel, pour être signalé s'il n'a pas la forme attendue
    # (jamais corrigé à la lecture : le fichier ne change pas tant qu'on ne modifie pas
    # le type). Un booléen YAML 1.1 (`x-trigram: YES` sans guillemets) se lit comme un texte
    # invalide plutôt que de rendre le type illisible.
    if value is None:
        return None
    return value if isinstance(value, str) else str(value)


def parse_object(text: str) -> CartoObject:
    """Lit le fichier d'un objet. Lève CartographieError « object_unreadable »."""
    try:
        data = load_schema(text)
    except SchemaReadError as exc:
        raise CartographieError("object_unreadable", detail=str(exc)) from None
    if not isinstance(data, dict):
        raise CartographieError("object_unreadable", detail="not a mapping")
    properties = data.get("proprietes")
    source, target = data.get("source"), data.get("cible")
    return CartoObject(
        key=str(data.get("cle") or ""),
        type=str(data.get("type") or ""),
        name=str(data.get("nom") or ""),
        documentation=str(data.get("documentation") or ""),
        properties=properties if isinstance(properties, dict) else {},
        source=str(source) if source is not None else None,
        target=str(target) if target is not None else None,
        tags=_parse_tags(data.get("tags")),
        # Seul `true` verrouille : une valeur écrite à la main autrement (« oui », 1) se lit
        # comme absente plutôt que de rendre l'objet illisible.
        locked=True if data.get(LOCKED_KEY) is True else None,
    )


def dump_object(obj: CartoObject) -> str:
    return dump_model(obj.document())


def check_object(
    obj: CartoObject, path: str, ctype: CartoType | None, catalog: Catalog
) -> list[Problem]:
    """Les problèmes propres à un objet (clé, nom, forme de relation, propriétés
    contre le schéma de son type) ; ceux qui dépendent des autres objets (clé en
    double, extrémités d'une relation) sont vus à la lecture de l'espace."""
    problems: list[Problem] = []
    if not is_valid_key(obj.key):
        problems.append(Problem(path, "object_key_invalid", obj.key))
    if not obj.name.strip():
        problems.append(Problem(path, "object_name_missing"))
    if ctype is None:
        problems.append(Problem(path, "object_type_unknown", obj.type))
        return problems
    base = catalog.get(ctype.archimate)
    relation = base is not None and base.is_relation
    if relation and (not obj.source or not obj.target):
        problems.append(Problem(path, "relation_endpoint_missing"))
    if not relation and obj.is_relation:
        problems.append(Problem(path, "object_not_relation"))
    properties = {k: v for k, v in obj.properties.items() if not is_empty(v)}
    # Bug c2fd0ee1 : NaN et ±Infinity sont des nombres pour le schéma JSON (et une borne
    # `minimum`/`maximum` n'arrête pas NaN : toute comparaison avec lui est fausse), mais
    # ils ne s'écrivent pas en JSON : enregistrés, la fiche les rendait vides sans rien
    # dire. Refusés ici, où passent l'écran, l'agent et l'import ; dans un fichier venu de
    # Git, signalés. Le détail est en anglais comme ceux du schéma, pour ce même code.
    not_finite = non_finite_numbers(properties)
    problems.extend(
        Problem(path, "property_invalid", f"{value} is not a finite number", field=where)
        for where, value in not_finite.items()
    )
    # Sans récupération de référence, `pattern` par RE2, mots-clés hors liste sans effet
    # (faille H5) : le type vient du brouillon, donc de Git.
    validator = guarded_validator(properties_schema(ctype, base))
    for error in sorted(validator.iter_errors(properties), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in error.absolute_path)
        if error.validator == "additionalProperties":
            for name in sorted(set(properties) - set(error.schema.get("properties", {}))):
                problems.append(Problem(path, "property_unknown", field=name))
        elif error.validator == "required":
            missing = re.findall(r"'([^']+)'", error.message)
            problems.append(Problem(path, "property_required", field=missing[0] if missing else ""))
        elif where not in not_finite:
            # Une valeur déjà signalée comme non finie n'a pas un second problème (une
            # borne dépassée par ±Infinity) : un problème par valeur, celui qui dit la cause.
            problems.append(Problem(path, "property_invalid", error.message, field=where))
    return problems


def object_location(path: str) -> tuple[str, str] | None:
    """(slug du type, nom de fichier sans extension) d'un chemin
    `cartographie/objets/<type>/<fichier>.yaml` ; None s'il est rangé ailleurs."""
    rel = path.removeprefix(f"{OBJECTS_DIR}/")
    parts = rel.split("/")
    if rel == path or len(parts) != 2 or not parts[1].endswith(OBJECT_SUFFIX):
        return None
    return parts[0], posixpath.splitext(parts[1])[0]
