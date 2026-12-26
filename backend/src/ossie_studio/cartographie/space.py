"""La cartographie d'une branche entière : lecture avec signalements, et écritures
(enabler f8167ae1).

À la lecture, sont signalés : un fichier illisible ; un objet rangé hors de
`cartographie/objets/<type>/` ou sous le dossier d'un autre type ; une clé qui ne
correspond pas au nom du fichier ; une clé en double **dans un même type** (aucune
écriture n'est acceptée tant qu'elle n'est pas corrigée) ; une relation dont la
source ou la cible n'existe pas, ou désignée par une clé seule présente dans
plusieurs types (`relation_endpoint_ambiguous`, sans bloquer le reste) ; une
relation que les règles d'ArchiMate ne permettent pas entre les types de ses
extrémités ; des propriétés hors du schéma du type, avec la propriété en cause ; un
trigramme de type (`x-trigram`) porté par deux types (ticket 68e9dbd1).

**Identité** (ticket 421832ee) : un objet est désigné par `(type, clé)`, écrit
`<type>/<CLÉ>` (`Cartographie.objects` est indexé ainsi). Deux types peuvent avoir
la même clé. Une extrémité de relation écrite en clé seule (forme d'avant) se lit
quand cette clé n'existe que dans un type (`Cartographie.resolve`) ; toute écriture
d'une relation la réécrit en `type/CLÉ`.

Les écritures opèrent sur une copie de travail (`root`), dans le brouillon de la
personne (`service`). Elles refusent de changer une clé, le slug ou le
`x-archimate` d'un type, de supprimer un objet encore utilisé par une relation,
d'écrire une relation que les règles d'ArchiMate ne permettent pas.

`allowed_between` et `relation_types_between` répondent à « entre ces deux objets,
quelles relations sont permises ? » (enabler 0e088eaa) : un type de l'espace suit
le type ArchiMate sur lequel il repose (`x-archimate`).

**Règle effective** (ticket 2643fd8f) : pour un type source de l'espace, les
couples (type de relation, type cible) permis sont ceux d'ArchiMate, moins ceux
qu'il désactive, plus ceux qu'il ajoute (`x-relations` de son fichier). Elle est
calculée ici seulement (`Cartographie.effective`) et sert partout : « + Relier… »,
le délégué du diagramme, la validation à l'écriture (écran et MCP) et le
signalement à la lecture. Un couple d'ArchiMate n'est jamais effacé : il se
désactive et se réactive.

**Liens vers les référentiels** (ticket 43478978) : le fichier d'extension d'un type
(`<slug>.extend.yaml`, `referentiel_links`) lie des propriétés à la clé d'un
référentiel. À la lecture sont signalés un lien cassé (sur le fichier d'extension)
et un objet dont la valeur manque au référentiel (`property_referentiel_unknown`,
sur sa fiche). `save_object` (écran, agent) refuse une valeur absente quand elle
est nouvelle ; un import passe par `save_objects`, qui ne la refuse pas (la ligne
est taguée avant, et la personne décide).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.categories import (
    PROPERTIES_KEY as CAT_PROPERTIES_KEY,
)
from ossie_studio.cartographie.categories import (
    TypeCategories,
    categories_sections,
    check_categories,
    cleaned,
    parse_categories,
    refuse_invalid,
)
from ossie_studio.cartographie.computed import (
    BASE_FIELDS,
    COMPUTED_KEY,
    OBJECT_COMPUTED_KEY,
    RELATION_COMPUTED_KEY,
    Computed,
    RelationComputed,
    apply_computed_many,
    check_computed,
    check_relation_computed,
    computed_section,
    forget_object_rules,
    object_computed_section,
    parse_computed,
    parse_object_computed,
    parse_relation_computed,
    relation_computed_section,
    renamed_computed,
    rules_for,
)
from ossie_studio.cartographie.constraints import (
    CONSTRAINTS_KEY,
    DOMAIN,
    Constraint,
    ConstraintIndex,
    absent_constraint_problems,
    check_constraints,
    constraints_section,
    parse_constraints,
    renamed_constraints,
)
from ossie_studio.cartographie.display import (
    DISPLAY_KEY,
    DisplayRule,
    display_section,
    kept_display,
    parse_display,
    read_icons,
)
from ossie_studio.cartographie.dmn_settings import DmnSettings, read_dmn_settings
from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.expression_renames import (
    followed_couple_rules,
    followed_relation_rules,
    refuse_reading_expressions,
    renamed_computed_templates,
    renamed_couple_rules,
)
from ossie_studio.cartographie.format import effective_details, is_migrated
from ossie_studio.cartographie.gabarits import (
    GABARITS_KEY,
    Gabarit,
    Seen,
    gabarits_section,
    normalized,
    parse_gabarits,
    with_seen,
)
from ossie_studio.cartographie.gabarits import check as check_gabarits
from ossie_studio.cartographie.gabarits import cleaned as cleaned_gabarit
from ossie_studio.cartographie.gabarits import problems as gabarit_problems
from ossie_studio.cartographie.key_generation import generate_key, needs_key
from ossie_studio.cartographie.key_rule_setting import (
    KEY_RULE_KEY,
    KeyRule,
    parse_key_rule,
    rule_problems,
)
from ossie_studio.cartographie.key_rule_setting import check as check_key_rule
from ossie_studio.cartographie.key_rule_setting import normalized as normalized_key_rule
from ossie_studio.cartographie.labels import (
    COMPONENT_KEY,
    LABELS_KEY,
    TypeLabel,
    check_labels,
    kept_labels,
    labels_section,
    parse_labels,
)
from ossie_studio.cartographie.model import (
    ADDED,
    DISABLED,
    FLOW_CONTRACTS,
    OBJECTS_DIR,
    RELATIONS_KEY,
    TYPE_SUFFIX,
    TYPES_DIR,
    CartoObject,
    CartoType,
    check_object,
    check_type,
    is_empty,
    object_location,
    object_path,
    parse_object,
    parse_type,
    properties_schema,
    property_renames,
    split_ref,
    type_keyword_problems,
    type_path,
)
from ossie_studio.cartographie.object_links import (
    ALLOWED_KEY,
    CONTRACT,
    LINKS_DIR,
    LinksIndex,
    ObjectLinks,
    allowed_section,
    delete_links_file,
    legacy_contracts,
    links_location,
    links_problems,
    parse_allowed,
    parse_links,
    with_legacy_contracts,
)
from ossie_studio.cartographie.presentations import (
    PRESENTATIONS_KEY,
    Presentation,
    check_presentations,
    is_numeric_schema,
    parse_presentations,
    presentations_section,
)
from ossie_studio.cartographie.referentiel_links import (
    EXTEND_SUFFIX,
    KeyIndex,
    ReferentielInfo,
    ReferentielLink,
    absent_problems,
    check_links,
    extend_path,
    parse_extend,
    read_extend_data,
    read_info,
    renamed,
    write_extend_sections,
    write_links,
)
from ossie_studio.cartographie.rules import allowed_relations
from ossie_studio.cartographie.trigram import (
    keep_type_trigram,
    type_duplicate_problems,
    type_trigram_problems,
)
from ossie_studio.cartographie.type_locks import LOCKS_KEY, TypeLocks, parse_locks
from ossie_studio.cartographie.views import (
    VIEWS_KEY,
    View,
    ViewContext,
    check_views,
    parse_views,
    views_section,
)
from ossie_studio.property_conditions import check_conditions, with_renamed_conditions
from ossie_studio.property_controls import (
    check_controls,
    check_units,
    with_renamed_templates,
    without_unfit_controls,
    without_unfit_units,
)
from ossie_studio.property_display import DISPLAY_KEY as SETTINGS_DISPLAY_KEY
from ossie_studio.property_display import (
    check_display,
    needs_icons,
    used_icons,
    with_legacy,
    without_stale_display,
)
from ossie_studio.property_help import check_help
from ossie_studio.referentiels.model import dump_model
from ossie_studio.roundtrip import write_document
from ossie_studio.schema_extend import (
    ExtendUnreadable,
    followed,
    properties_section,
    property_settings,
)


@dataclass
class Cartographie:
    """Ce que la branche contient : types (par slug), objets (par `type/CLÉ`, avec
    leur chemin), et les problèmes trouvés à la lecture."""

    types: dict[str, CartoType] = field(default_factory=dict)
    objects: dict[str, tuple[str, CartoObject]] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)
    duplicates: set[str] = field(default_factory=set)
    # Liens vers les référentiels, par slug de type (fichier d'extension, ticket 43478978).
    links: dict[str, list[ReferentielLink]] = field(default_factory=dict)
    # Les référentiels que ces liens visent, lus une fois (titre, clé, tags).
    referentiels: dict[str, ReferentielInfo] = field(default_factory=dict)
    # Catégories des propriétés, par slug de type (même fichier, ticket fc3d76ee).
    categories: dict[str, TypeCategories] = field(default_factory=dict)
    # Contraintes vers un type de la cartographie ou un domaine (même fichier,
    # ticket 1a0b1abb), par slug de type.
    constraints: dict[str, list[Constraint]] = field(default_factory=dict)
    # Champs calculés (même fichier, ticket 3846b80d), par slug de type.
    computed: dict[str, list[Computed]] = field(default_factory=dict)
    # Champs calculés des relations par couple, par slug du type source (ticket 692dcd89).
    relation_computed: dict[str, list[RelationComputed]] = field(default_factory=dict)
    # Règles propres à une relation, par slug de type puis clé (ticket 12892431).
    object_computed: dict[str, dict[str, list[Computed]]] = field(default_factory=dict)
    # Affichage par valeur des propriétés liées à un référentiel (ticket 65cacaec).
    display: dict[str, list[DisplayRule]] = field(default_factory=dict)
    # Étiquettes des liens d'un type de relation dans les diagrammes (ticket 159bdc09).
    labels: dict[str, list[TypeLabel]] = field(default_factory=dict)
    # Présentation des objets reliés dans la fiche d'un objet (ticket 2db5c355).
    presentations: dict[str, list[Presentation]] = field(default_factory=dict)
    # Vues des relations dans la fiche d'un objet (ticket 9dcdab3d), formats inconnus
    # compris (conservés à l'écriture).
    views: dict[str, list[View]] = field(default_factory=dict)
    # Gabarits des producteurs de contenu (epic bc81f597, ticket 47a22a91), par type : ce
    # qu'écrit la fiche Markdown de chaque objet du type.
    gabarits: dict[str, list[Gabarit]] = field(default_factory=dict)
    # Propriétés masquées dans les grilles des objets (ticket cfb749d4), par type.
    hidden: dict[str, list[str]] = field(default_factory=dict)
    # Identifiant généré (epic d7de066e, ticket 7734ac1c), par type : la règle qui calcule
    # la clé des objets créés, active ou non (une règle désactivée garde sa formule).
    key_rules: dict[str, KeyRule] = field(default_factory=dict)
    # Réglages d'affichage par propriété (section `proprietes` du fichier d'extension,
    # toutes clés comprises : catégorie, contrôle…), par type (tickets 675c2a5a, 2cdb871a).
    settings: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    # Les icônes du référentiel `icones` ({code: {label, svg}}), lues seulement quand un
    # affichage par valeur est réglé (tickets 65cacaec, 1341837e).
    icons: dict[str, dict[str, str]] = field(default_factory=dict)
    # Définition propre au type (ticket 46a0d9b1), à la place de celle d'ArchiMate dans
    # les fenêtres « Relier ».
    definitions: dict[str, str] = field(default_factory=dict)
    # Personnalisation des diagrammes DMN (ticket 78636c31) : types admis par élément DMN
    # et style des formes. Lue avec la cartographie pour que tous les points qui admettent
    # un objet (boîte à outils, « Rattacher », contrôle) voient le même réglage.
    dmn: DmnSettings = field(default_factory=DmnSettings)
    # Verrous du type (section `verrous`, ticket 77515264) : objets importés en lecture
    # seule, création bloquée.
    locks: dict[str, TypeLocks] = field(default_factory=dict)
    # Liens vers un contrat, un dataset ou une page de documentation (ticket 0318d40d) :
    # les sortes permises par type (section `liens_permis`, aucune par défaut), et les
    # liens effectifs de chaque objet (`type/CLÉ`), annexe et ancienne place réunies.
    allowed_links: dict[str, frozenset[str]] = field(default_factory=dict)
    object_links: dict[str, ObjectLinks] = field(default_factory=dict)
    # La vue porte le repère de format (ticket 2b16e67b) : seul `x-details` dit le
    # standard de détail d'un type ; sans repère, `BusinessProcess` vaut `bpmn`.
    migrated: bool = False
    # Clé seule -> identifiants `type/CLÉ` qui la portent (pour lire une clé seule).
    _keys: dict[str, list[str]] = field(default_factory=dict, init=False, repr=False)
    # Identifiant -> relations qui le désignent (calculé à la demande).
    _users: dict[str, list[str]] | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        for ref, (_path, obj) in self.objects.items():
            self._keys.setdefault(obj.key, []).append(ref)

    def put(self, path: str, obj: CartoObject) -> None:
        """Ajoute (ou remplace) un objet ; c'est la seule façon de modifier l'index."""
        if obj.ref not in self.objects:
            self._keys.setdefault(obj.key, []).append(obj.ref)
        self.objects[obj.ref] = (path, obj)
        self._users = None

    def resolve(self, value: str | None) -> str | None:
        """L'identifiant `type/CLÉ` de l'objet que désigne `value` : `type/CLÉ`
        existant, ou clé seule présente dans un seul type. None sinon (inconnu, ou
        clé seule ambiguë)."""
        if not value:
            return None
        type_slug, key = split_ref(value)
        if type_slug is not None:
            return value if value in self.objects else None
        refs = self._keys.get(key, [])
        return refs[0] if len(refs) == 1 else None

    def keys_of(self, key: str) -> list[str]:
        """Les identifiants `type/CLÉ` des objets qui portent cette clé seule, dans tous
        les types (une clé n'est unique que dans son type, ticket 421832ee)."""
        return list(self._keys.get(key, []))

    def find(self, value: str | None) -> tuple[str, CartoObject] | None:
        """(chemin, objet) que désigne `value` (voir `resolve`)."""
        ref = self.resolve(value)
        return self.objects[ref] if ref is not None else None

    def archimate_of(self, type_slug: str) -> str | None:
        """Le type ArchiMate d'un type de l'espace ; None s'il n'existe pas."""
        ctype = self.types.get(type_slug)
        return ctype.archimate if ctype is not None else None

    def effective_settings(self, type_slug: str) -> dict[str, dict[str, Any]]:
        """Les réglages par propriété d'un type, l'ancienne section `affichage` tenant
        lieu d'affichage aux propriétés qui n'en ont pas dans `proprietes` (ticket
        1341837e)."""
        return with_legacy(self.settings.get(type_slug, {}), self.display.get(type_slug, []))

    def display_icons(self, type_slug: str) -> dict[str, Any]:
        """Les icônes qu'emploient les affichages réglés d'un type ({code: {label, svg}})."""
        return used_icons(self.effective_settings(type_slug), self.icons)

    def details_of(self, type_slug: str) -> tuple[str, ...]:
        """Les standards de détail effectifs d'un type (`bpmn`, `dmn`, `sequence` ; vide :
        aucun, ou type inconnu)."""
        ctype = self.types.get(type_slug)
        if ctype is None:
            return ()
        return effective_details(ctype.archimate, ctype.details, self.migrated)

    def details(self, ref: str | None) -> tuple[str, ...]:
        """Les standards de détail effectifs du type de l'objet `ref` (vide : inconnu)."""
        found = self.find(ref)
        return self.details_of(found[1].type) if found is not None else ()

    def by_path(self) -> dict[str, CartoObject]:
        """Les objets, par chemin de leur fichier."""
        return {path: obj for path, obj in self.objects.values()}

    def end_problem(self, value: str) -> str:
        """Le code d'une extrémité introuvable : une clé seule présente dans plusieurs
        types est ambiguë ; sinon l'objet n'existe pas."""
        type_slug, key = split_ref(value)
        if type_slug is None and len(self._keys.get(key, [])) > 1:
            return "relation_endpoint_ambiguous"
        return "relation_endpoint_unknown"

    def ends(self, obj: CartoObject) -> tuple[str | None, str | None]:
        """Les identifiants de la source et de la cible d'une relation (None : pas
        d'extrémité, ou introuvable)."""
        return self.resolve(obj.source), self.resolve(obj.target)

    def users(self, ref: str) -> list[str]:
        """Les relations (identifiants) qui désignent cet objet comme source ou cible."""
        if self._users is None:
            index: dict[str, list[str]] = {}
            for other, (_p, obj) in self.objects.items():
                for end in set(self.ends(obj)):
                    if end is not None and end != other:
                        index.setdefault(end, []).append(other)
            self._users = {k: sorted(v) for k, v in index.items()}
        return list(self._users.get(ref, []))

    def objects_of(self, slug: str) -> list[tuple[str, CartoObject]]:
        """Les objets (chemin, objet) d'un type de l'espace."""
        return [(p, o) for p, o in self.objects.values() if o.type == slug]

    def type_properties(self, slug: str, cat: Catalog | None = None) -> dict[str, object]:
        """Les propriétés d'un objet de ce type : attributs ArchiMate et ajoutées."""
        ctype = self.types.get(slug)
        if ctype is None:
            return {}
        props = properties_schema(ctype, (cat or catalog()).get(ctype.archimate))["properties"]
        return dict(props)

    def property_usage(self, slug: str) -> dict[str, int]:
        """Pour chaque propriété ajoutée d'un type : le nombre de ses objets qui y
        ont une valeur (non vide)."""
        ctype = self.types.get(slug)
        objects = self.objects_of(slug)
        return {
            name: sum(1 for _p, o in objects if not is_empty(o.properties.get(name)))
            for name in (ctype.properties if ctype else {})
        }

    def relation_type_slugs(self, cat: Catalog) -> list[str]:
        """Les types de l'espace qui sont des relations, par libellé."""
        found = [
            t
            for t in self.types.values()
            if (base := cat.get(t.archimate)) is not None and base.is_relation
        ]
        return [t.slug for t in sorted(found, key=lambda t: (t.title.casefold(), t.slug))]

    def archimate_targets(self, source_slug: str, relation_slug: str, cat: Catalog) -> list[str]:
        """Les types de l'espace vers lesquels ArchiMate permet la relation
        `relation_slug` depuis `source_slug`, sans les écarts du type source."""
        source, relation = self.types.get(source_slug), self.types.get(relation_slug)
        if source is None or relation is None:
            return []
        return sorted(
            t.slug
            for t in self.types.values()
            if relation.archimate in allowed_relations(source.archimate, t.archimate, cat)
        )

    def effective(
        self, source_slug: str, target_slug: str, cat: Catalog | None = None
    ) -> list[str]:
        """**La** règle effective : les types de relation de l'espace (slugs, par
        libellé) permis du type `source_slug` vers le type `target_slug` —
        ArchiMate, moins les couples désactivés, plus les couples ajoutés."""
        cat = cat or catalog()
        source, target = self.types.get(source_slug), self.types.get(target_slug)
        if source is None or target is None:
            return []
        names = set(allowed_relations(source.archimate, target.archimate, cat))
        out = []
        for slug in self.relation_type_slugs(cat):
            permitted = self.types[slug].archimate in names
            if permitted and target_slug in source.disabled.get(slug, ()):
                permitted = False
            if not permitted and target_slug in source.added.get(slug, ()):
                permitted = True
            if permitted:
                out.append(slug)
        return out

    def target_types(self, source_slug: str, cat: Catalog | None = None) -> list[str]:
        """Les types (d'objet ou de relation) vers lesquels un objet du type
        `source_slug` peut être relié par au moins un type de relation de l'espace,
        selon la règle effective : la liste des cibles de « + Relier… » et les types
        qu'on peut créer à la volée depuis cette fenêtre (Gael, 01/12)."""
        cat = cat or catalog()
        return [slug for slug in self.types if self.effective(source_slug, slug, cat)]

    def _ends(self, source: str, target: str) -> tuple[str, str]:
        found = []
        for value in (source, target):
            end = self.find(value)
            if end is None:
                raise CartographieError("object_not_found", status=404, key=value)
            found.append(end[1].type)
        return found[0], found[1]

    def allowed(self, source_key: str, target_key: str, cat: Catalog | None = None) -> list[str]:
        """Les types de relation ArchiMate permis de l'objet `source_key` vers
        l'objet (ou la relation) `target_key` (`type/CLÉ`), dans l'ordre du
        catalogue : ceux des types de relation que la règle effective permet, et
        ceux qu'ArchiMate permet sans qu'aucun type de l'espace n'y repose encore
        (à créer). Refus nommé si l'un manque."""
        cat = cat or catalog()
        source_type, target_type = self._ends(source_key, target_key)
        source, target = self.archimate(source_key), self.archimate(target_key)
        if source is None or target is None:
            return []
        effective = {self.types[s].archimate for s in self.effective(source_type, target_type, cat)}
        typed = {self.types[s].archimate for s in self.relation_type_slugs(cat)}
        untyped = {n for n in allowed_relations(source, target, cat) if n not in typed}
        return [r.name for r in cat.relations() if r.name in effective | untyped]

    def relation_types(
        self, source_key: str, target_key: str, cat: Catalog | None = None
    ) -> list[CartoType]:
        """Les types de relation de l'espace permis entre ces deux objets, par
        libellé, selon la règle effective."""
        source_type, target_type = self._ends(source_key, target_key)
        return [self.types[s] for s in self.effective(source_type, target_type, cat)]

    def component_type(self, slug: str) -> dict[str, Any]:
        """Le schéma d'un type tel que le reçoit urban-archimate : son document, plus
        les étiquettes de ses liens (`x-etiquettes`, ticket 159bdc09), qui vivent dans
        le fichier d'extension et non dans le schéma écrit."""
        doc = self.types[slug].document()
        labels = self.labels.get(slug)
        if labels:
            doc[COMPONENT_KEY] = [label.payload() for label in labels]
        return doc

    def archimate(self, key: str | None) -> str | None:
        """Le type ArchiMate d'un objet (celui de son type) ; None s'il est inconnu."""
        found = self.find(key)
        ctype = self.types.get(found[1].type) if found else None
        return ctype.archimate if ctype else None


def _relation_not_allowed(
    space: Cartographie, obj: CartoObject, path: str, cat: Catalog
) -> Problem | None:
    """Une relation dont le type n'est pas permis entre les types de ses extrémités
    (rien n'est dit tant qu'un des types est inconnu : c'est signalé ailleurs)."""
    ctype = space.types.get(obj.type)
    base = cat.get(ctype.archimate) if ctype else None
    if base is None or not base.is_relation or not obj.source or not obj.target:
        return None
    ends = space.find(obj.source), space.find(obj.target)
    source, target = space.archimate(obj.source), space.archimate(obj.target)
    if ends[0] is None or ends[1] is None or source is None or target is None:
        return None
    if not cat.get(source) or not cat.get(target):
        return None
    source_type, target_type = ends[0][1].type, ends[1][1].type
    if obj.type in space.effective(source_type, target_type, cat):
        return None
    return Problem(path, "relation_not_allowed", f"{source} -> {target} : {base.name}")


def check_relations(space: Cartographie, ctype: CartoType, cat: Catalog) -> list[Problem]:
    """Les écarts `x-relations` d'un type : ils désignent des types de l'espace
    (une relation, des cibles) et ont un effet (on ne désactive que ce
    qu'ArchiMate permet, on n'ajoute que ce qu'il ne permet pas)."""
    where = type_path(ctype.slug)
    relation_slugs = set(space.relation_type_slugs(cat))
    problems: list[Problem] = []
    for kind, couples in ((DISABLED, ctype.disabled), (ADDED, ctype.added)):
        for relation, targets in couples.items():
            field_base = f"{RELATIONS_KEY}/{kind}/{relation}"
            if relation not in relation_slugs:
                problems.append(
                    Problem(where, "relations_relation_unknown", relation, field=field_base)
                )
                continue
            permitted = set(space.archimate_targets(ctype.slug, relation, cat))
            for target in targets:
                field_name = f"{field_base}/{target}"
                if target not in space.types:
                    problems.append(
                        Problem(where, "relations_target_unknown", target, field=field_name)
                    )
                elif (kind == DISABLED) != (target in permitted):
                    problems.append(Problem(where, "relations_no_effect", target, field=field_name))
    return problems


# Les écarts `x-relations` qu'on retire sans changer la règle effective (ticket
# 18f04aa8) : une relation ou une cible supprimée de l'espace (typiquement un type de
# relation supprimé alors qu'un type le citait encore) et une cible sans effet. Tant
# qu'ils restent, `save_type` refuse tout enregistrement du type.
REPAIRABLE_RELATION_CODES = frozenset(
    {"relations_relation_unknown", "relations_target_unknown", "relations_no_effect"}
)


def repair_relations(root: Path, slug: str, cat: Catalog | None = None) -> list[Problem]:
    """Retire du fichier du type les écarts `x-relations` caducs et rend les problèmes
    corrigés ; rien à corriger : aucune écriture (rejouable)."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    ctype = space.types.get(slug)
    if ctype is None:
        raise CartographieError("type_not_found", status=404, slug=slug)
    fixed = [p for p in check_relations(space, ctype, cat) if p.code in REPAIRABLE_RELATION_CODES]
    if not fixed:
        return []
    drop = {p.field for p in fixed}

    def kept(kind: str, couples: dict[str, list[str]]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for relation, targets in couples.items():
            base = f"{RELATIONS_KEY}/{kind}/{relation}"
            if base in drop:
                continue
            left = [t for t in targets if f"{base}/{t}" not in drop]
            if left:
                out[relation] = left
        return out

    repaired = replace(
        ctype, disabled=kept(DISABLED, ctype.disabled), added=kept(ADDED, ctype.added)
    )
    write_document(root / type_path(slug), repaired.document(), dump_model)
    return fixed


def read_cartographie(root: Path, cat: Catalog | None = None) -> Cartographie:
    cat = cat or catalog()
    space = Cartographie(migrated=is_migrated(root))
    types_dir = root / TYPES_DIR
    for file in sorted(types_dir.glob(f"*{TYPE_SUFFIX}")) if types_dir.is_dir() else []:
        rel = file.relative_to(root).as_posix()
        slug = file.name[: -len(TYPE_SUFFIX)]
        try:
            ctype = parse_type(slug, file.read_text(encoding="utf-8"))
        except (CartographieError, UnicodeDecodeError) as exc:
            space.problems.append(Problem(rel, "type_unreadable", str(exc)))
            continue
        space.types[slug] = ctype
        space.problems.extend(check_type(ctype, cat))
    # Un trigramme de type est unique parmi les types (ticket 68e9dbd1).
    space.problems.extend(type_duplicate_problems(space.types.values()))
    for ctype in space.types.values():
        space.problems.extend(check_relations(space, ctype, cat))
    for file in sorted(types_dir.glob(f"*{EXTEND_SUFFIX}")) if types_dir.is_dir() else []:
        rel = file.relative_to(root).as_posix()
        slug = file.name[: -len(EXTEND_SUFFIX)]
        if slug not in space.types:
            space.problems.append(Problem(rel, "type_extend_orphan", slug))
            continue
        try:
            text = file.read_text(encoding="utf-8")
            space.links[slug] = parse_extend(text)
            data = read_extend_data(root, slug)
            cats = parse_categories(data)
            constraints = parse_constraints(data)
            computed = parse_computed(data)
            relation_computed = parse_relation_computed(data)
            object_computed = parse_object_computed(data)
            display = parse_display(data)
            labels = parse_labels(data)
            presentations = parse_presentations(data)
            views = parse_views(data)
            gabarits = parse_gabarits(data)
            key_rule = parse_key_rule(data)
            hidden = parse_hidden(data)
            settings = property_settings(data)
            definition = parse_definition(data)
            locks = parse_locks(data)
            allowed = parse_allowed(data)
        except (CartographieError, UnicodeDecodeError) as exc:
            space.links.pop(slug, None)
            space.problems.append(Problem(rel, "type_extend_unreadable", str(exc)))
            continue
        if constraints:
            space.constraints[slug] = constraints
        if display:
            space.display[slug] = display
        if labels:
            space.labels[slug] = labels
        if presentations:
            space.presentations[slug] = presentations
        if views:
            space.views[slug] = views
        if gabarits:
            space.gabarits[slug] = gabarits
            space.problems.extend(gabarit_problems(rel, data))
        if key_rule != KeyRule():
            space.key_rules[slug] = key_rule
            # Une formule écrite à la main qui ne s'analyse pas : signalée sur le fichier.
            space.problems.extend(rule_problems(rel, key_rule))
        if hidden:
            space.hidden[slug] = hidden
        if settings:
            space.settings[slug] = settings
        if definition:
            space.definitions[slug] = definition
        if locks != TypeLocks():
            space.locks[slug] = locks
        if allowed:
            space.allowed_links[slug] = allowed
        if object_computed:
            space.object_computed[slug] = object_computed
            computable = set(space.type_properties(slug, cat)) | set(BASE_FIELDS)
            for key, rules in object_computed.items():
                space.problems.extend(
                    replace(p, field=f"{key}/{p.field}")
                    for p in check_computed(rel, computable, rules)
                )
        if relation_computed:
            space.relation_computed[slug] = relation_computed
            space.problems.extend(
                check_relation_computed(
                    rel, relation_computed, relation_properties(space, cat), space.types
                )
            )
        if computed:
            space.computed[slug] = computed
            space.problems.extend(check_computed(rel, space.type_properties(slug, cat), computed))
        if cats:
            space.categories[slug] = cats
            # Une propriété ou une catégorie inconnue est signalée ici, ignorée à
            # l'affichage, retirée au prochain enregistrement du type (critère 6).
            space.problems.extend(check_categories(rel, space.types[slug].properties, cats))
    space.referentiels = {
        link.referentiel: read_info(root, link.referentiel)
        for links in space.links.values()
        for link in links
    }
    for slug, links in space.links.items():
        props = space.type_properties(slug, cat)
        space.problems.extend(check_links(slug, props, links, space.referentiels))
    if space.constraints:
        domains = _domain_names(root) if _uses_domains(space.constraints.values()) else None
        for slug, constraints in space.constraints.items():
            taken = [p for link in space.links.get(slug, []) for p in link.properties]
            space.problems.extend(
                check_constraints(
                    extend_path(slug),
                    space.type_properties(slug, cat),
                    constraints,
                    space.types,
                    domains,
                    taken,
                )
            )

    seen: dict[str, list[str]] = {}
    objects_dir = root / OBJECTS_DIR
    for file in sorted(objects_dir.rglob("*")) if objects_dir.is_dir() else []:
        if not file.is_file():
            continue
        rel = file.relative_to(root).as_posix()
        location = object_location(rel)
        if location is None:
            space.problems.append(Problem(rel, "object_misplaced"))
            continue
        folder, stem = location
        try:
            obj = parse_object(file.read_text(encoding="utf-8"))
        except (CartographieError, UnicodeDecodeError) as exc:
            space.problems.append(Problem(rel, "object_unreadable", str(exc)))
            continue
        if stem != obj.key.lower():
            space.problems.append(Problem(rel, "object_key_mismatch", obj.key))
        if folder != obj.type:
            space.problems.append(Problem(rel, "object_wrong_folder", obj.type))
        space.problems.extend(_checked_with_legacy(obj, rel, space, cat))
        seen.setdefault(obj.ref, []).append(rel)
        if obj.ref not in space.objects:
            space.put(rel, obj)

    # Une clé en double est une clé vue deux fois **dans un même type** : deux types
    # peuvent porter la même clé (ticket 421832ee).
    for ref, paths in seen.items():
        if len(paths) > 1:
            space.duplicates.add(ref)
            space.problems.extend(Problem(p, "object_key_duplicate", ref) for p in paths)
    for ref, (rel, obj) in space.objects.items():
        for end, value in (("source", obj.source), ("cible", obj.target)):
            if value and space.resolve(value) is None:
                space.problems.append(Problem(rel, space.end_problem(value), value, field=end))
        if ref in space.ends(obj):
            space.problems.append(Problem(rel, "relation_self", ref))
        refused = _relation_not_allowed(space, obj, rel, cat)
        if refused:
            space.problems.append(refused)
    if space.links:
        index = KeyIndex(root)
        for _ref, (rel, obj) in space.objects.items():
            linked = space.links.get(obj.type)
            if linked:
                space.problems.extend(absent_problems(obj, rel, linked, index))
    if space.constraints:
        cindex = constraint_index(root, space)
        for _ref, (rel, obj) in space.objects.items():
            constrained = space.constraints.get(obj.type)
            if constrained:
                space.problems.extend(absent_constraint_problems(obj, rel, constrained, cindex))
    links = read_links_index(root, space)
    space.object_links = links.links
    # Gael, 14/12/2026 : A, la migration coche contrat sur les types de flux qui en portent
    # déjà. Tant qu'un flux du type n'est pas migré, « contrat » vaut déjà coché : sinon le
    # premier geste sur ce flux (ajouter un contrat) serait refusé, la migration ne passant
    # qu'après l'écriture (`contract_links_migration`).
    for slug in links.legacy_types:
        space.allowed_links[slug] = space.allowed_links.get(slug, frozenset()) | {CONTRACT}
    space.problems.extend(links.problems)
    space.problems.extend(_flow_contract_problems(root, space))
    space.dmn = read_dmn_settings(root)
    space.problems.extend(space.dmn.problems)
    space.problems = sorted(set(space.problems))
    # Les icônes ne se lisent que si un affichage par valeur les emploie.
    if space.display or any(needs_icons(s) for s in space.settings.values()):
        space.icons = read_icons(root) or {}
    return space


def _checked_with_legacy(
    obj: CartoObject, path: str, space: Cartographie, cat: Catalog
) -> list[Problem]:
    """`check_object` pour un objet lu sur le disque. Les contrats d'un flux restés à leur
    ancienne place (`proprietes.contrats`, avant la migration du ticket 0318d40d) ne sont
    plus une propriété du type : ils sont vérifiés à part, par le schéma des liens, au lieu
    d'être signalés « propriété inconnue » sur toutes les vues pas encore migrées."""
    legacy = legacy_contracts(obj.properties, space.archimate_of(obj.type))
    if legacy is None:
        return check_object(obj, path, space.types.get(obj.type), cat)
    rest = {k: v for k, v in obj.properties.items() if k != FLOW_CONTRACTS}
    problems = check_object(replace(obj, properties=rest), path, space.types.get(obj.type), cat)
    return problems + links_problems(path, with_legacy_contracts(ObjectLinks(), legacy))


def read_links_index(root: Path, space: Cartographie) -> LinksIndex:
    """Les liens effectifs de chaque objet (ticket 0318d40d) : son annexe sous
    `cartographie/liens/`, puis les contrats d'un flux restés dans son fichier. Une annexe
    sans objet est signalée, jamais supprimée : l'objet peut revenir par un import, ou le
    fichier a été posé à la main."""
    out = LinksIndex()
    by_path = {object_path(obj.type, obj.key): ref for ref, (_p, obj) in space.objects.items()}
    links_dir = root / LINKS_DIR
    for file in sorted(links_dir.rglob("*")) if links_dir.is_dir() else []:
        if not file.is_file():
            continue
        rel = file.relative_to(root).as_posix()
        location = links_location(rel)
        if location is None:
            out.problems.append(Problem(rel, "object_links_misplaced"))
            continue
        type_slug, stem = location
        ref = by_path.get(object_path(type_slug, stem))
        if ref is None:
            out.problems.append(Problem(rel, "object_links_orphan", f"{type_slug}/{stem}"))
            continue
        try:
            links = parse_links(file.read_text(encoding="utf-8"))
        except (CartographieError, UnicodeDecodeError) as exc:
            out.problems.append(Problem(rel, "object_links_unreadable", str(exc)))
            continue
        # Signalé sur l'objet : c'est sa fiche qui montre ses liens.
        out.problems.extend(links_problems(space.objects[ref][0], links))
        out.links[ref] = links
    for ref, (_path, obj) in space.objects.items():
        legacy = legacy_contracts(obj.properties, space.archimate_of(obj.type))
        if legacy is not None:
            out.links[ref] = with_legacy_contracts(out.links.get(ref, ObjectLinks()), legacy)
            out.legacy_types.add(obj.type)
    return out


def _flow_contract_problems(root: Path, space: Cartographie) -> list[Problem]:
    """Liens d'un objet vers un contrat (ticket 38b57b11, étendus à tout type par le
    ticket 0318d40d) : une référence vers un contrat inconnu, ou une opération absente
    de toutes ses versions, est **signalée** (jamais refusée) — à la lecture, donc sur
    la fiche, quand un contrat change et à la publication. Une version marquée depuis raw
    se vérifie sur le contenu en base (ticket fe9b62bd), pris dans la portée posée par
    l'appelant (`contrats.raw`) ; hors portée, elle n'est pas vérifiable et rien n'est
    déclaré cassé à cause d'elle. Les datasets et pages de documentation cités sont
    vérifiés de même (`object_link_targets`)."""
    citing = [
        (space.objects[ref][0], links)
        for ref, links in space.object_links.items()
        if links and ref in space.objects
    ]
    if not citing:
        return []
    # Import tardif : l'espace Contrats lit la cartographie (clés), pas l'inverse.
    from ossie_studio.cartographie.object_link_targets import broken_links

    return broken_links(root, citing)


def _uses_domains(groups: Iterable[list[Constraint]]) -> bool:
    return any(c.kind == DOMAIN for group in groups for c in group)


def _domain_names(root: Path) -> list[str]:
    # Import tardif : le module des domaines dépend de modules qui lisent la cartographie.
    from ossie_studio.domains.documents import list_domain_names

    return list_domain_names(root)


def save_object_rules(
    root: Path, ref: str, rules: list[Computed], cat: Catalog | None = None
) -> CartoObject:
    """Remplace la règle propre d'une relation (ticket 12892431) puis la réécrit, pour
    que ses valeurs suivent aussitôt. Refus : objet introuvable, objet qui n'est pas une
    relation, propriété inconnue ou template illisible."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    found = space.objects.get(ref)
    if found is None:
        raise CartographieError("object_not_found", status=404, key=ref)
    obj = found[1]
    if not obj.is_relation:
        raise CartographieError("computed_not_relation", status=400, key=ref)
    props = set(space.type_properties(obj.type, cat)) | set(BASE_FIELDS)
    problems = check_computed(extend_path(obj.type), props, rules)
    if problems:
        raise CartographieError("type_invalid", problems=problems)
    current = dict(space.object_computed.get(obj.type, {}))
    current[obj.key] = sorted(rules)
    write_extend_sections(root, obj.type, {OBJECT_COMPUTED_KEY: object_computed_section(current)})
    return save_object(root, obj, create=False, cat=cat)


def relation_properties(space: Cartographie, cat: Catalog) -> dict[str, set[str]]:
    """Les propriétés calculables de chaque type de relation de l'espace (ticket
    692dcd89) : ses propriétés et attributs ArchiMate, plus les propriétés de base."""
    return {
        slug: set(space.type_properties(slug, cat)) | set(BASE_FIELDS)
        for slug in space.relation_type_slugs(cat)
    }


def constraint_index(root: Path, space: Cartographie) -> ConstraintIndex:
    """Les valeurs admises par les contraintes (ticket 1a0b1abb) : clés des objets
    d'un type, lues dans la cartographie déjà lue ; datasets d'un domaine, à la demande."""
    keys: dict[str, set[str]] = {}
    for _p, obj in space.objects.values():
        keys.setdefault(obj.type, set()).add(obj.key)
    return ConstraintIndex(root, lambda slug: keys.get(slug, set()))


def _refuse_duplicates(space: Cartographie) -> None:
    if space.duplicates:
        problems = [p for p in space.problems if p.code == "object_key_duplicate"]
        raise CartographieError("object_keys_duplicate", status=409, problems=problems)


def _refuse_detached(root: Path, space: Cartographie, ctype: CartoType) -> None:
    """Refus « type_details_in_use » (ticket 2e089666) : un standard retiré du type a des
    documents rattachés à des objets du type ; `documents` les nomme (standard, clé,
    nom, objet détaillé), pour que l'écran mène à chacun."""
    # Import différé : les documents de détail lisent la cartographie de ce module.
    from ossie_studio.cartographie.detail_documents import attached_documents

    before = set(space.details_of(ctype.slug))
    after = set(effective_details(ctype.archimate, ctype.details, space.migrated))
    removed = before - after
    if not removed:
        return
    documents = [d for d in attached_documents(root, space, ctype.slug) if d.standard in removed]
    if documents:
        raise CartographieError(
            "type_details_in_use",
            status=409,
            slug=ctype.slug,
            documents=[d.payload() for d in documents],
        )


def save_type(
    root: Path,
    ctype: CartoType,
    *,
    create: bool,
    cat: Catalog | None = None,
    categories: TypeCategories | None = None,
    constraints: list[tuple[str, str, str]] | None = None,
    computed: list[Computed] | None = None,
    relation_computed: list[RelationComputed] | None = None,
    drop_removed: bool = False,
    hidden: list[str] | None = None,
    settings: Mapping[str, Mapping[str, Any]] | None = None,
    key_rule: KeyRule | None = None,
) -> CartoType:
    """Crée ou modifie un type de l'espace. Le slug et `x-archimate` d'un type
    existant sont figés ; le libellé, les propriétés ajoutées et les standards de détail
    (`x-details`, ticket 2e089666 : un standard qui a des documents rattachés ne se
    retire pas, « type_details_in_use ») changent.

    Les objets du type doivent rester valides : retirer une propriété qu'ils
    utilisent est refusé (« property_in_use », avec le nombre d'objets par
    propriété), et toute autre modification qui rendrait des objets invalides
    aussi (« type_objects_invalid », avec les problèmes).

    `categories` (ticket fc3d76ee) : les catégories envoyées par l'écran, qui
    remplacent celles du fichier d'extension ; None les garde. Dans les deux cas,
    une propriété renommée garde sa catégorie et l'entrée d'une propriété retirée
    (ou d'une catégorie inconnue) disparaît.

    `settings` (ticket 2cdb871a) : les réglages par propriété envoyés par l'écran
    (section `proprietes` du fichier d'extension, hors catégorie), qui remplacent ceux
    du fichier ; None les garde. Ils suivent les renommages et retraits ; un contrôle
    mal réglé est refusé avant toute écriture.

    `key_rule` (ticket 7734ac1c) : la règle de l'identifiant généré, qui remplace celle du
    fichier ; None la garde (un agent ou un import qui réécrit le type sans elle). Une
    formule qui ne s'analyse pas est refusée avant toute écriture. Aucune clé d'objet n'est
    touchée."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    current = space.types.get(ctype.slug)
    if create and (current is not None or (root / type_path(ctype.slug)).exists()):
        raise CartographieError("type_exists", status=409, slug=ctype.slug)
    if not create and current is None:
        raise CartographieError("type_not_found", status=404, slug=ctype.slug)
    if current is not None and current.archimate != ctype.archimate:
        raise CartographieError("type_archimate_frozen", status=409, slug=ctype.slug)
    # Trigramme (`x-trigram`, ticket 68e9dbd1) : omis, celui du type est gardé ; obligatoire à
    # la création, il ne se vide pas une fois donné, et un trigramme pris par un autre type
    # est refusé en nommant ce type. Ces refus vont avec ceux de `check_type` (sa forme),
    # plus bas, pour être montrés ensemble.
    ctype = keep_type_trigram(ctype, current)
    trigram_problems = type_trigram_problems(space.types, ctype, current, create=create)
    # `x-details` (ticket 2e089666, qui lève le gel du ticket 2b16e67b) : on ajoute ou on
    # retire des standards, mais retirer un standard dont des documents sont rattachés à
    # des objets du type est refusé, avec la liste de ces documents (ils resteraient
    # orphelins). L'omettre garde la valeur actuelle (un document lu avant la migration du
    # brouillon n'a pas la clé) ; une liste vide les retire tous.
    if current is not None and ctype.details is None:
        ctype = replace(ctype, details=current.details)
    if current is not None and current.details != ctype.details:
        _refuse_detached(root, space, ctype)
    links = space.links.get(ctype.slug, [])
    before_cats = space.categories.get(ctype.slug, TypeCategories())
    # Une propriété renommée l'est aussi dans les objets du type (ticket
    # 859579bb) : sa valeur passe sous le nouveau nom, au lieu du refus
    # « property_in_use » d'une propriété retirée.
    renames = property_renames(current, ctype) if current is not None else {}
    # Bug dbbb3d31 (Gael, 30/11 : « Retirer aussi les valeurs ») : une propriété retirée
    # sur demande (`drop_removed`, après confirmation à l'écran) perd ses valeurs dans
    # les objets, dans le même commit ; sans la demande, le refus « property_in_use »
    # reste (un agent ne perd jamais de valeurs sans l'avoir demandé).
    removed = (
        set(current.properties) - set(ctype.properties) - set(renames)
        if drop_removed and current is not None
        else set()
    )
    moved: dict[str, CartoObject] = {}
    if renames or removed:
        for path, obj in space.objects_of(ctype.slug):
            if any(k in renames or k in removed for k in obj.properties):
                props = {
                    renames.get(k, k): v for k, v in obj.properties.items() if k not in removed
                }
                moved[path] = replace(obj, properties=props)
        # `replace` garde le reste de la cartographie lue (contraintes, calculs, repère
        # de format) : une reconstruction les perdait.
        space = replace(
            space,
            objects={
                **space.objects,
                **{k: (p, moved[p]) for k, (p, _o) in space.objects.items() if p in moved},
            },
        )
    changed = replace(space, types={**space.types, ctype.slug: ctype})
    # Écriture du type : sa forme, et ses mots-clés (faille H5), que seule elle refuse.
    type_problems = check_type(ctype, cat) + type_keyword_problems(ctype)
    if any(p.code == "type_trigram_frozen" for p in trigram_problems):
        # Trigramme figé (ticket 590b2342) : la forme de la valeur reçue ne compte plus, le
        # seul refus utile est « il ne change plus ».
        type_problems = [p for p in type_problems if p.code != "type_trigram_invalid"]
    problems = trigram_problems + type_problems + check_relations(changed, ctype, cat)
    if problems:
        raise CartographieError("type_invalid", problems=problems)
    after_links = renamed(links, renames)
    before_constraints = space.constraints.get(ctype.slug, [])
    # Les contraintes réglées dans l'Inspecteur (ticket 1a0b1abb) remplacent celles du
    # fichier : liens à clé simple vers un référentiel et contraintes type/domaine ;
    # un lien à clé composée n'y est pas éditable, il est gardé. Sans elles (autres
    # écrivains), une contrainte suit le renommage et disparaît avec sa propriété.
    if constraints is not None:
        after_links, after_constraints = _from_inspector(root, constraints, after_links)
    else:
        after_constraints = [
            c
            for c in renamed_constraints(before_constraints, renames)
            if c.property in ctype.properties
        ]
    # Champs calculés (ticket 3846b80d) : ceux de l'Inspecteur remplacent ceux du
    # fichier ; sans eux, un calcul suit le renommage et disparaît avec sa propriété.
    before_computed = space.computed.get(ctype.slug, [])
    # Propriétés ajoutées et attributs ArchiMate du type, plus les propriétés de base.
    computable = set(properties_schema(ctype, cat.get(ctype.archimate))["properties"])
    computable.update(BASE_FIELDS)
    after_computed = [
        c
        for c in (computed if computed is not None else renamed_computed(before_computed, renames))
        if c.property in computable
    ]
    # Le template suit aussi (décision de Gael, ticket a8162553), qu'il vienne du fichier
    # ou de l'écran (qui renvoie les calculs tels qu'il les a lus) : sinon le calcul rend
    # `null` et efface la valeur au prochain enregistrement de chaque objet.
    after_computed = renamed_computed_templates(after_computed, renames)
    if computed is not None:
        computed_problems = check_computed(extend_path(ctype.slug), computable, computed)
        if computed_problems:
            raise CartographieError("type_invalid", problems=computed_problems)
    # Identifiant généré (ticket 7734ac1c) : refusé avant toute écriture s'il ne s'analyse pas.
    before_key_rule = space.key_rules.get(ctype.slug, KeyRule())
    after_key_rule = before_key_rule if key_rule is None else normalized_key_rule(key_rule)
    if key_rule is not None:
        check_key_rule(extend_path(ctype.slug), after_key_rule)
    # Règles par couple (ticket 692dcd89) : celles de la page Relations remplacent
    # celles du fichier ; sans elles, celles du fichier restent.
    before_relation_computed = space.relation_computed.get(ctype.slug, [])
    # Une règle dont le type de relation ou le type cible a disparu de l'espace
    # disparaît avec lui (critère du ticket) : retirée ici, jamais un refus.
    couple_props = relation_properties(space, cat)
    after_relation_computed = [
        r
        for r in (before_relation_computed if relation_computed is None else relation_computed)
        if r.relation in couple_props and r.target in space.types
    ]
    after_relation_computed.sort()
    if relation_computed is not None:
        couple_problems = check_relation_computed(
            extend_path(ctype.slug), after_relation_computed, couple_props, space.types
        )
        if couple_problems:
            raise CartographieError("type_invalid", problems=couple_problems)
    # Une cible ou une relation retirée du type emporte sa règle (critère 3) : seule
    # reste la règle d'un couple que la règle effective du type modifié permet encore.
    after_relation_computed = [
        r
        for r in after_relation_computed
        if r.relation in changed.effective(ctype.slug, r.target, cat)
    ]
    # Les règles par couple et par relation suivent le renommage, propriété calculée
    # comprise (décision de Gael, ticket a8162553) ; celles des autres types sont dans
    # leurs propres fichiers d'extension, réécrits plus bas dans le même enregistrement.
    after_relation_computed = renamed_couple_rules(
        ctype.slug, after_relation_computed, ctype.slug, renames
    )
    other_couples = followed_couple_rules(space, ctype.slug, renames)
    other_relation_rules = followed_relation_rules(space, ctype.slug, renames)
    if categories is not None:
        refuse_invalid(extend_path(ctype.slug), ctype.properties, categories)
    after_cats = cleaned(
        before_cats if categories is None else categories, ctype.properties, renames
    )
    if current is not None:
        _refuse_breaking_objects(space, current, ctype, cat)
        _refuse_breaking_relations(space, changed, ctype.slug, cat)
        if constraints is None:
            _refuse_breaking_links(root, space, ctype, links, renames, cat)
    if constraints is not None:
        _refuse_invalid_constraints(
            root, space, ctype, links, renames, after_links, after_constraints, cat
        )
    # Réglages par propriété (tickets 675c2a5a, 2cdb871a) : ceux d'une propriété renommée
    # la suivent, ceux d'une propriété retirée disparaissent, une propriété qui change de
    # type perd un contrôle qui ne lui convient plus ; la catégorie y est une clé parmi
    # d'autres. Un contrôle mal réglé est refusé ici, avant toute écriture.
    before_settings = _property_settings(root, ctype.slug)
    before_display = space.display.get(ctype.slug, [])
    # Propriétés liées à un référentiel à clé simple, avant et après : elles peuvent
    # avoir un affichage par valeur (ticket 65cacaec).
    single_before = {
        p for link in renamed(links, renames) if len(link.properties) == 1 for p in link.properties
    }
    single_after = {p for link in after_links if len(link.properties) == 1 for p in link.properties}
    # Ce qu'il y avait, sous les noms d'après (l'ancienne section `affichage` comprise) :
    # seul ce que l'enregistrement change est revérifié.
    renamed_settings = with_renamed_conditions(
        with_renamed_templates(
            followed(with_legacy(before_settings, before_display), renames, ctype.properties),
            renames,
        ),
        renames,
    )
    renamed_props = {renames.get(k, k): v for k, v in current.properties.items()} if current else {}
    # Un gabarit de lien suit le renommage des propriétés qu'il emploie (ticket 04b3b489),
    # une condition d'affichage aussi (décision de Gael, ticket a8162553 : sinon elle lit
    # une propriété disparue et masque le champ sur toutes les fiches). Des deux côtés :
    # `check_conditions` ne revérifie que ce qui change par rapport à `renamed_settings`.
    after_settings = with_renamed_conditions(
        with_renamed_templates(
            followed(before_settings if settings is None else settings, renames, ctype.properties),
            renames,
        ),
        renames,
    )
    after_settings = without_unfit_controls(after_settings, renamed_props, ctype.properties)
    after_settings = without_unfit_units(after_settings, renamed_props, ctype.properties)
    after_settings = without_stale_display(
        after_settings, renamed_props, ctype.properties, single_before, single_after
    )
    # Un gabarit de lien peut employer la clé, le nom et la documentation de l'objet.
    check_controls(ctype.properties, after_settings, renamed_props, renamed_settings, BASE_FIELDS)
    check_units(ctype.properties, after_settings, renamed_props, renamed_settings)
    # Aide d'une propriété (ticket 77e13556) : `description`, 300 caractères au plus.
    check_help(ctype.properties, renamed_props if current else None)
    # Condition d'affichage (ticket 10b654fa) : expression JSLT, jamais sur une propriété
    # obligatoire.
    check_conditions(after_settings, ctype.required, renamed_settings)
    # Affichage par valeur (ticket 1341837e) : icônes connues, couleurs, valeurs de
    # l'énumération ; les icônes ne se lisent que s'il y en a un.
    if needs_icons(after_settings):
        check_display(
            ctype.properties,
            after_settings,
            read_icons(root),
            single_after,
            renamed_props,
            renamed_settings,
        )
    # Décision de Gael (ticket a8162553) : une propriété qui disparaît (retirée, même avec
    # ses valeurs, ou renommée sans que la lecture ait pu suivre) ne doit plus être lue
    # par une expression. Refus nommé ici, avant la première écriture ; sur l'état
    # d'après, pour qu'on puisse corriger l'expression et retirer d'un même geste.
    gone = set(current.properties) - set(ctype.properties) - set(renames) if current else set()
    refuse_reading_expressions(
        space,
        ctype.slug,
        gone | (set(renames) - set(renames.values())),
        settings=after_settings,
        computed=after_computed,
        couples={
            **{s: other_couples.get(s, r) for s, r in space.relation_computed.items()},
            ctype.slug: after_relation_computed,
        },
        relation_rules={
            s: other_relation_rules.get(s, r) for s, r in space.object_computed.items()
        },
    )
    # Aller-retour (14bb8eb8) : sur un fichier existant, seules les lignes
    # changées bougent ; commentaires et mise en forme restent.
    write_document(root / type_path(ctype.slug), ctype.document(), dump_model)
    for path, obj in moved.items():
        write_document(root / path, obj.document(), dump_model)
    if after_links != links:
        write_links(root, ctype.slug, after_links)
    sections = categories_sections(after_cats, after_settings)
    if after_cats != before_cats or sections[CAT_PROPERTIES_KEY] != properties_section(
        before_settings
    ):
        write_extend_sections(root, ctype.slug, sections)
    if after_constraints != before_constraints:
        write_extend_sections(
            root, ctype.slug, {CONSTRAINTS_KEY: constraints_section(after_constraints)}
        )
    if after_computed != before_computed:
        write_extend_sections(root, ctype.slug, {COMPUTED_KEY: computed_section(after_computed)})
    # Affichage par valeur (ticket 65cacaec) : suit le renommage, disparaît avec la
    # propriété ou avec son lien à clé simple vers un référentiel.
    single = {p for link in after_links if len(link.properties) == 1 for p in link.properties}
    after_display = kept_display(before_display, renames, single & computable)
    # Une propriété dont l'affichage est dans `proprietes` est reprise de l'ancienne
    # section, sans perte (ticket 1341837e).
    after_display = [
        r for r in after_display if SETTINGS_DISPLAY_KEY not in after_settings.get(r.property, {})
    ]
    if after_display != before_display:
        write_extend_sections(root, ctype.slug, {DISPLAY_KEY: display_section(after_display)})
    if after_relation_computed != before_relation_computed:
        write_extend_sections(
            root,
            ctype.slug,
            {RELATION_COMPUTED_KEY: relation_computed_section(after_relation_computed)},
        )
    # Les règles des autres types qui lisent ou calculent une propriété renommée
    # (ticket a8162553) : seuls les fichiers dont une règle a changé sont réécrits.
    for source_slug, rules in other_couples.items():
        write_extend_sections(
            root, source_slug, {RELATION_COMPUTED_KEY: relation_computed_section(rules)}
        )
    for relation_slug, by_key in other_relation_rules.items():
        write_extend_sections(
            root, relation_slug, {OBJECT_COMPUTED_KEY: object_computed_section(by_key)}
        )
    # Propriétés masquées dans les grilles (ticket cfb749d4) : celles de l'écran
    # remplacent celles du fichier ; sans elles, le masquage suit le renommage et
    # disparaît avec la propriété.
    before_hidden = space.hidden.get(ctype.slug, [])
    wanted = hidden if hidden is not None else [renames.get(h, h) for h in before_hidden]
    after_hidden = [h for h in dict.fromkeys(wanted) if h in ctype.properties]
    for name in after_hidden:
        if name in ctype.required:
            # Masquée, une propriété obligatoire ne pourrait plus être renseignée.
            raise CartographieError("property_hidden_required", status=400, property=name)
    if after_hidden != before_hidden:
        write_extend_sections(root, ctype.slug, {HIDDEN_KEY: after_hidden or None})
    if after_key_rule != before_key_rule:
        write_extend_sections(root, ctype.slug, {KEY_RULE_KEY: after_key_rule.section()})
    # Étiquettes des liens (ticket 159bdc09) : suivent la propriété renommée,
    # disparaissent avec la propriété retirée.
    before_labels = space.labels.get(ctype.slug, [])
    after_labels = kept_labels(before_labels, renames, ctype.properties)
    if after_labels != before_labels:
        write_extend_sections(root, ctype.slug, {LABELS_KEY: labels_section(after_labels)})
    return ctype


def save_labels(root: Path, slug: str, labels: list[TypeLabel], cat: Catalog | None = None) -> None:
    """Remplace les étiquettes des liens d'un type de relation (liste vide : retirées,
    le composant revient au nom de la relation). Refus nommés."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    ctype = space.types.get(slug)
    if ctype is None:
        raise CartographieError("type_not_found", status=404, slug=slug)
    base = cat.get(ctype.archimate)
    if base is None or not base.is_relation:
        raise CartographieError("label_not_relation", status=400, slug=slug)
    check_labels(labels, ctype.properties)
    write_extend_sections(root, slug, {LABELS_KEY: labels_section(labels)})


def _from_inspector(
    root: Path, payload: list[tuple[str, str, str]], links: list[ReferentielLink]
) -> tuple[list[ReferentielLink], list[Constraint]]:
    """(propriété, genre, cible) → liens vers les référentiels et contraintes. Un lien
    à clé simple vise la clé du référentiel ; un référentiel à clé composée ou illisible
    donne un lien que `check_links` refusera, nommé."""
    composite = [link for link in links if len(link.properties) > 1]
    singles: list[ReferentielLink] = []
    others: list[Constraint] = []
    for prop, kind, target in payload:
        if kind == "referentiel":
            key = read_info(root, target).key
            singles.append(
                ReferentielLink(target, {prop: key[0] if len(key) == 1 else "+".join(key)})
            )
        else:
            others.append(Constraint(prop, kind, target))
    return composite + singles, sorted(others)


def _refuse_invalid_constraints(
    root: Path,
    space: Cartographie,
    ctype: CartoType,
    links: list[ReferentielLink],
    renames: dict[str, str],
    after_links: list[ReferentielLink],
    after_constraints: list[Constraint],
    cat: Catalog,
) -> None:
    """Refus nommé (« type_invalid », problèmes sous le fichier d'extension) d'une
    contrainte de l'Inspecteur qui ne tient pas. Un problème qu'un lien à clé composée
    avait déjà (référentiel disparu…) ne bloque pas : il reste signalé."""
    new_props = properties_schema(ctype, cat.get(ctype.archimate))["properties"]
    infos = {link.referentiel: read_info(root, link.referentiel) for link in [*links, *after_links]}
    old = check_links(ctype.slug, space.type_properties(ctype.slug, cat), links, infos)
    seen = {(p.code, renames.get(p.field, p.field)) for p in old}
    linked = [p for link in after_links for p in link.properties]
    domains = _domain_names(root) if _uses_domains([after_constraints]) else None
    problems = [
        p
        for p in check_links(ctype.slug, new_props, after_links, infos)
        if (p.code, p.field) not in seen
    ] + check_constraints(
        extend_path(ctype.slug), new_props, after_constraints, space.types, domains, linked
    )
    if problems:
        raise CartographieError("type_invalid", problems=problems)


def _refuse_breaking_links(
    root: Path,
    space: Cartographie,
    ctype: CartoType,
    links: list[ReferentielLink],
    renames: dict[str, str],
    cat: Catalog,
) -> None:
    """Un lien vers un référentiel suit le renommage d'une propriété (ticket
    43478978). Retirer une propriété liée est refusé (« property_linked », avec son
    référentiel) ; changer son type pour un type différent de la clé aussi. Un lien
    déjà cassé (référentiel disparu) ne bloque rien : il reste signalé."""
    if not links:
        return
    after = renamed(links, renames)
    new_props = properties_schema(ctype, cat.get(ctype.archimate))["properties"]
    removed = {
        prop: link.referentiel
        for link in after
        for prop in link.properties
        if prop not in new_props
    }
    if removed:
        raise CartographieError("property_linked", status=409, slug=ctype.slug, properties=removed)
    infos = {link.referentiel: read_info(root, link.referentiel) for link in after}
    old = check_links(ctype.slug, space.type_properties(ctype.slug, cat), links, infos)
    seen = {(p.code, renames.get(p.field, p.field)) for p in old}
    worse = [
        p for p in check_links(ctype.slug, new_props, after, infos) if (p.code, p.field) not in seen
    ]
    if worse:
        raise CartographieError("type_invalid", problems=worse)


def _refuse_breaking_objects(
    space: Cartographie, current: CartoType, ctype: CartoType, cat: Catalog
) -> None:
    usage = space.property_usage(current.slug)
    in_use = {name: usage[name] for name in sorted(set(current.properties) - set(ctype.properties))}
    in_use = {name: count for name, count in in_use.items() if count}
    if in_use:
        raise CartographieError("property_in_use", status=409, slug=current.slug, properties=in_use)
    broken = [
        p
        for path, obj in space.objects_of(current.slug)
        for p in check_object(obj, path, ctype, cat)
        if p.code.startswith("property_")
    ]
    if broken:
        raise CartographieError(
            "type_objects_invalid",
            status=409,
            problems=broken,
            slug=current.slug,
            objects=len({p.path for p in broken}),
        )


def _refuse_breaking_relations(
    before: Cartographie, after: Cartographie, slug: str, cat: Catalog
) -> None:
    """Désactiver un couple (ou retirer un couple ajouté) que des relations
    existantes utilisent est refusé, avec ces relations : rien n'est écrit."""
    broken = []
    for key, (_path, obj) in sorted(before.objects.items()):
        if not obj.source or not obj.target:
            continue
        ends = before.find(obj.source), before.find(obj.target)
        if ends[0] is None or ends[1] is None or ends[0][1].type != slug:
            continue
        target_type = ends[1][1].type
        was = obj.type in before.effective(slug, target_type, cat)
        if was and obj.type not in after.effective(slug, target_type, cat):
            broken.append({"key": obj.key, "ref": key, "source": obj.source, "target": obj.target})
    if broken:
        raise CartographieError(
            "type_relations_in_use",
            status=409,
            slug=slug,
            relations=broken,
            count=len(broken),
        )


def delete_type(root: Path, slug: str, cat: Catalog | None = None) -> None:
    """Supprime le fichier d'un type ; refusé tant qu'il a des objets."""
    space = read_cartographie(root, cat or catalog())
    if slug not in space.types:
        raise CartographieError("type_not_found", status=404, slug=slug)
    objects = len(space.objects_of(slug))
    if objects:
        raise CartographieError("type_in_use", status=409, slug=slug, objects=objects)
    (root / type_path(slug)).unlink()
    (root / extend_path(slug)).unlink(missing_ok=True)


def save_links(
    root: Path, slug: str, links: list[ReferentielLink], cat: Catalog | None = None
) -> list[ReferentielLink]:
    """Remplace les liens d'un type vers des référentiels (fichier d'extension,
    ticket 43478978). Chaque lien couvre toute la clé du référentiel, de même type ;
    une propriété n'est liée qu'une fois. Refus « type_links_invalid » avec les
    problèmes ; rien n'est écrit. Les objets dont la valeur manque au référentiel ne
    bloquent pas : ils sont signalés sur leur fiche."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    if slug not in space.types:
        raise CartographieError("type_not_found", status=404, slug=slug)
    infos = {link.referentiel: read_info(root, link.referentiel) for link in links}
    problems = check_links(slug, space.type_properties(slug, cat), links, infos)
    if problems:
        raise CartographieError("type_links_invalid", problems=problems)
    write_links(root, slug, links)
    return links


def _canonical_ends(
    space: Cartographie, obj: CartoObject, path: str
) -> tuple[CartoObject, list[Problem]]:
    """La relation telle qu'elle s'écrit : ses extrémités en `type/CLÉ` (une clé
    seule non ambiguë est réécrite ainsi), et les problèmes d'une extrémité
    introuvable, ambiguë ou qui est la relation elle-même."""
    problems: list[Problem] = []
    ends: list[str | None] = []
    for end, value in (("source", obj.source), ("cible", obj.target)):
        ref = space.resolve(value)
        if value and (ref is None or ref == obj.ref):
            code = space.end_problem(value) if ref is None else "relation_endpoint_unknown"
            problems.append(Problem(path, code, value, field=end))
            ends.append(value)
        else:
            ends.append(ref if value else value)
    return replace(obj, source=ends[0], target=ends[1]), problems


def keep_tags(obj: CartoObject, existing: CartoObject | None) -> CartoObject:
    """L'objet à écrire, avec les tags déjà posés quand l'écriture ne les donne pas
    (`tags` None : fiche, import, inspecteur du modèle, agent). Ticket 77a27410 : un import
    qui met à jour un objet ne lui retire pas ses tags. Seule la route des tags les
    remplace (liste explicite, vide comprise)."""
    if obj.tags is not None or existing is None or existing.tags is None:
        return obj
    return replace(obj, tags=existing.tags)


def keep_lock(obj: CartoObject, existing: CartoObject | None) -> CartoObject:
    """L'objet à écrire, avec le verrou de fiche déjà posé quand l'écriture ne le donne pas
    (ticket fb3e6ee5). L'import et l'agent passent outre le verrou (Gael : « la procédure
    d'import n'est pas impactée ») mais ne le lèvent pas : seule la route du verrou le
    change. Sans cela, un import qui réécrit l'objet effacerait la clé `locked`."""
    if obj.locked is not None or existing is None or existing.locked is None:
        return obj
    return replace(obj, locked=existing.locked)


def keep_marks(obj: CartoObject, existing: CartoObject | None) -> CartoObject:
    """Ce que la personne a posé sur l'objet hors de ses champs (tags, verrou), gardé."""
    return keep_lock(keep_tags(obj, existing), existing)


def keep_legacy_contracts(
    space: Cartographie, obj: CartoObject, before: CartoObject | None
) -> CartoObject:
    """Les contrats d'un flux pas encore migrés (`proprietes.contrats`, ticket 0318d40d)
    restent dans le fichier tant que la migration ne les a pas déplacés : la fiche ne les
    envoie plus (ils ont quitté le schéma du type), et l'agent ou l'import qui relisent le
    fichier les renvoient tels quels. Les perdre ici les effacerait avant que la migration
    d'après l'écriture (`contract_links_migration`) ne les range dans l'annexe. Une valeur
    **différente** de celle du fichier n'est pas gardée : elle est refusée comme propriété
    inconnue (`_check_written`), un contrat s'ajoute par les liens de l'objet."""
    if before is None:
        return obj
    old = legacy_contracts(before.properties, space.archimate_of(before.type))
    if old is None or obj.properties.get(FLOW_CONTRACTS, old) != old:
        return obj
    return replace(obj, properties={**obj.properties, FLOW_CONTRACTS: old})


def _check_written(
    obj: CartoObject, path: str, space: Cartographie, cat: Catalog, before: CartoObject | None
) -> list[Problem]:
    """`check_object` pour une écriture : l'ancienne place des contrats n'est tolérée que
    si elle est restée celle du fichier (`keep_legacy_contracts`)."""
    old = (
        legacy_contracts(before.properties, space.archimate_of(before.type))
        if before is not None
        else None
    )
    if old is not None and obj.properties.get(FLOW_CONTRACTS) == old:
        return _checked_with_legacy(obj, path, space, cat)
    return check_object(obj, path, space.types.get(obj.type), cat)


@dataclass(frozen=True)
class Settled:
    """Un objet à écrire, sa clé définitive connue (cause commune n° 5, ticket b9423b1a) :
    l'objet avec ses champs calculés, création ou modification, et les problèmes du calcul."""

    obj: CartoObject
    create: bool
    problems: list[Problem]


def settle_objects(
    space: Cartographie, items: Sequence[tuple[CartoObject, bool | None]]
) -> list[Settled]:
    """Le seul point qui calcule la clé d'un objet (ou d'une relation) à écrire : la clé peut
    être un champ calculé (ticket 3846b80d). Tout contrôle (clé déjà prise, clé non valide)
    et tout plan (création, mise à jour, suppression des absents) se font **après**, sur la
    clé rendue ici : décidés sur la clé envoyée, ils visaient une clé provisoire (un import
    qui vidait le type, une création par lot qui écrasait un objet, un diagramme refusé).

    `items` : (objet, création ?). Création dite (`True`, `False`) : la fiche, l'agent, un
    lot ; le contrôle de la clé prise reste à l'appelant. `None` (une ligne d'import, une
    validation de lot) : décidé ici. Une clé envoyée qui existe dans son type désigne cet
    objet (modification, comme avant) ; sinon l'objet est calculé comme une création, et
    si la clé calculée est celle d'un objet existant, l'objet **est** celui-là : il est
    recalculé comme sa modification (les champs « une fois » ne sont pas refaits). Tout le
    lot en un appel au processus d'évaluation (ticket f285aac7), deux au plus."""
    first = [
        (obj, create if create is not None else obj.ref not in space.objects)
        for obj, create in items
    ]
    computed = apply_computed_many(
        space,
        [(obj, rules_for(space, obj), new, object_path(obj.type, obj.key)) for obj, new in first],
    )
    settled = [
        Settled(obj, new, list(found))
        for (obj, found), (_sent, new) in zip(computed, first, strict=True)
    ]
    found_again = [
        index
        for index, ((sent, create), done) in enumerate(zip(items, settled, strict=True))
        if create is None
        and done.create
        and done.obj.key != sent.key
        and done.obj.ref in space.objects
    ]
    if found_again:
        redo = [(replace(items[i][0], key=settled[i].obj.key), settled[i].obj) for i in found_again]
        again = apply_computed_many(
            space,
            [
                (obj, rules_for(space, obj), False, object_path(obj.type, obj.key))
                for obj, _done in redo
            ],
        )
        for index, (obj, found) in zip(found_again, again, strict=True):
            settled[index] = Settled(obj, False, list(found))
    return settled


def save_object(
    root: Path, obj: CartoObject, *, create: bool, cat: Catalog | None = None
) -> CartoObject:
    """Crée ou modifie un objet (ou une relation). La clé est unique dans son type
    et figée ; l'identité d'un objet est `(type, clé)`. Les extrémités d'une
    relation sont écrites en `type/CLÉ`. Rend l'objet tel qu'il est écrit."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    _refuse_duplicates(space)
    # Champs calculés (ticket 3846b80d) : avant tout le reste, la clé peut en être un ;
    # tout contrôle se fait ensuite sur la clé définitive (`settle_objects`).
    [settled] = settle_objects(space, [(obj, create)])
    obj, computed_problems = settled.obj, settled.problems
    # Identifiant généré (ticket bf0709ed) : la création sans clé d'un type à règle active
    # reçoit la clé de la formule, libre dans le type ; calculée une fois, figée ensuite.
    if needs_key(space, obj, create=create):
        obj = replace(obj, key=generate_key(root, space, obj))
    path = object_path(obj.type, obj.key)
    existing = space.objects.get(obj.ref)
    if create and (existing is not None or (root / path).exists()):
        raise CartographieError("object_key_taken", status=409, key=obj.key, type=obj.type)
    if not create and existing is None:
        raise CartographieError("object_not_found", status=404, key=obj.ref)
    before = existing[1] if existing is not None else None
    obj = keep_legacy_contracts(space, keep_marks(obj, before), before)
    problems = computed_problems + _check_written(obj, path, space, cat, before)
    obj, end_problems = _canonical_ends(space, obj, path)
    problems += end_problems
    refused = _relation_not_allowed(space, obj, path, cat)
    if refused:
        problems.append(refused)
    # Une valeur absente du référentiel lié est refusée quand elle est nouvelle
    # (ticket 43478978) ; celle que l'objet avait déjà reste signalée, pas refusée.
    links = space.links.get(obj.type)
    if links:
        before = existing[1] if existing is not None else None
        problems += absent_problems(obj, path, links, KeyIndex(root), before)
    constrained = space.constraints.get(obj.type)
    if constrained:
        before = existing[1] if existing is not None else None
        problems += absent_constraint_problems(
            obj, path, constrained, constraint_index(root, space), before
        )
    if problems:
        raise CartographieError("object_invalid", problems=problems)
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    write_document(target, obj.document(), dump_model)
    return obj


def changed_ends(
    before: Cartographie, existing: CartoObject, after: Cartographie, obj: CartoObject
) -> list[tuple[str, str | None, str | None]]:
    """Les bouts d'une relation existante que l'écriture `obj` change : (bout — `source`
    ou `cible` —, valeur actuelle, valeur reçue). Comparés résolus (`type/CLÉ`), l'actuel
    dans `before`, le reçu dans `after` (l'espace et le lot) : `TRESO` écrit en clé seule
    vaut `application/TRESO`. Une valeur qui ne se résout pas est montrée telle qu'écrite.

    Une seule définition (ticket 91d9830f) : le refus de l'agent (la fiche n'envoie pas les
    bouts), le compte « remplacée(s) » de l'essai et le refus d'une relation encore
    utilisée à l'import disent tous le même bout, d'où à où."""
    found: list[tuple[str, str | None, str | None]] = []
    for end, old, new in (
        ("source", existing.source, obj.source),
        ("cible", existing.target, obj.target),
    ):
        old_ref, new_ref = before.resolve(old), after.resolve(new)
        if old_ref != new_ref:
            found.append((end, old_ref or old, new_ref or new))
    return found


def save_objects(
    root: Path,
    objects: list[tuple[CartoObject, bool]],
    cat: Catalog | None = None,
    *,
    replace_ends: bool = False,
    settled: bool = False,
) -> None:
    """Crée ou modifie un lot d'objets (un import, ticket eed2dd0d) par les règles
    de `save_object`, en lisant la cartographie **une seule fois** : `save_object`
    appelé par objet la relisait (et revalidait) à chaque fois, soit 44 s pour 204
    applications. `objects` : (objet, création ?). Tout ou rien : le premier refus
    remonte avant toute écriture. Les extrémités d'une relation peuvent être dans
    le lot (validé comme un tout par `check_batch`), quel que soit l'ordre.
    `replace_ends` : voir `check_batch`. `settled` : les objets portent déjà leur clé
    définitive et leurs champs calculés (`settle_objects`, appelé par l'import sur ses
    lignes) ; les recalculer referait un calcul « une fois » sur son propre résultat."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    _refuse_duplicates(space)
    # La clé définitive d'abord (ticket b9423b1a) : le contrôle « clé déjà prise » lisait la
    # clé envoyée, et une clé calculée déjà prise réécrivait l'objet existant (bug C3).
    batch = (
        [Settled(obj, create, []) for obj, create in objects]
        if settled
        else settle_objects(space, objects)
    )
    for item in batch:
        obj = item.obj
        existing = space.objects.get(obj.ref)
        if item.create and (
            existing is not None or (root / object_path(obj.type, obj.key)).exists()
        ):
            raise CartographieError("object_key_taken", status=409, key=obj.key, type=obj.type)
        if not item.create and existing is None:
            raise CartographieError("object_not_found", status=404, key=obj.ref)
    problems, written = _check_settled(space, batch, cat, replace_ends=replace_ends)
    if problems:
        # Les problèmes du premier objet refusé, comme `save_object` sur cet objet.
        first = min(p.index for p in problems)
        found = [replace(p, index=-1) for p in problems if p.index == first]
        raise CartographieError("object_invalid", problems=found)
    for obj in written:
        # Une relation remplacée (`replace_ends`) est réécrite au même chemin, sa clé ne
        # changeant pas : l'historique Git montre une modification du fichier, jamais une
        # suppression suivie d'une création (condition d'arrêt du ticket 91d9830f). Ne pas
        # passer par `delete_objects` pour remplacer : il oublierait aussi ses règles
        # propres (`forget_object_rules`) et ses marques (`keep_marks` lit l'existant).
        target = root / object_path(obj.type, obj.key)
        target.parent.mkdir(parents=True, exist_ok=True)
        write_document(target, obj.document(), dump_model)


def check_batch(
    space: Cartographie,
    objects: list[CartoObject],
    cat: Catalog | None = None,
    *,
    replace_ends: bool = False,
    settled: bool = False,
) -> list[Problem]:
    """Les problèmes d'un lot d'objets à créer ou modifier ensemble (un import,
    ticket 49952be0), par les règles de `save_object` : schéma du type, clé
    (forme, unicité dans son type au sein du lot), extrémités existantes (dans
    l'espace ou dans le lot, désignées par `type/CLÉ` ou par une clé seule non
    ambiguë) et figées, relation permise par la règle effective. Chaque problème
    porte le rang de l'objet dans le lot (`index`). Rien n'est écrit.

    `replace_ends` (l'import seulement, ticket 91d9830f) : les bouts d'une relation
    existante peuvent changer, la relation est remplacée sous la même clé. Ailleurs
    (agent, écriture commune), ils restent figés. `settled` : voir `save_objects`."""
    return _check_batch(space, objects, cat, replace_ends=replace_ends, settled=settled)[0]


def _check_batch(
    space: Cartographie,
    objects: list[CartoObject],
    cat: Catalog | None = None,
    *,
    replace_ends: bool = False,
    settled: bool = False,
) -> tuple[list[Problem], list[CartoObject]]:
    """`check_batch`, et les objets tels qu'ils s'écrivent (extrémités en `type/CLÉ`)."""
    batch = (
        [Settled(obj, obj.ref not in space.objects, []) for obj in objects]
        if settled
        else settle_objects(space, [(obj, None) for obj in objects])
    )
    return _check_settled(space, batch, cat, replace_ends=replace_ends)


def _check_settled(
    space: Cartographie,
    batch: list[Settled],
    cat: Catalog | None = None,
    *,
    replace_ends: bool = False,
) -> tuple[list[Problem], list[CartoObject]]:
    """`_check_batch` sur des objets dont la clé définitive est connue (`settle_objects`) :
    les problèmes du calcul, puis ceux des règles de `save_object`, au rang de l'objet."""
    cat = cat or catalog()
    merged = Cartographie(types=space.types, objects=dict(space.objects), migrated=space.migrated)
    problems: list[Problem] = [
        replace(p, index=index) for index, item in enumerate(batch) for p in item.problems
    ]
    objects = [item.obj for item in batch]
    first: dict[str, int] = {}
    for index, obj in enumerate(objects):
        if obj.ref in first:
            path = object_path(obj.type, obj.key)
            problems.append(Problem(path, "object_key_duplicate", obj.key, index=index))
            continue
        first[obj.ref] = index
        merged.put(object_path(obj.type, obj.key), obj)
    written: list[CartoObject] = []
    for index, obj in enumerate(objects):
        if first.get(obj.ref) != index:
            continue
        path = object_path(obj.type, obj.key)
        existing = space.objects.get(obj.ref)
        before = existing[1] if existing is not None else None
        obj = keep_legacy_contracts(space, keep_marks(obj, before), before)
        changes = changed_ends(space, existing[1], merged, obj) if existing is not None else []
        if changes and not replace_ends:
            # Un problème par bout changé, avec la valeur actuelle (`detail`) : le message
            # nomme le bout et dit d'où à où (ticket 91d9830f ; avant, il montrait toujours
            # la source reçue, même quand c'était la cible qui changeait).
            problems.extend(
                Problem(path, "relation_ends_frozen", old or "", index=index, field=end)
                for end, old, _new in changes
            )
            continue
        # Bouts remplacés (import, Gael 11/12/2026 : « Remplacer le flux ») : la relation
        # passe les mêmes vérifications qu'une création, nouveaux bouts compris
        # (existants, relation permise par la règle) ; le `continue` ci-dessus les
        # sauterait.
        found = _check_written(obj, path, space, cat, before)
        canonical, end_problems = _canonical_ends(merged, obj, path)
        found += end_problems
        refused = _relation_not_allowed(merged, canonical, path, cat)
        if refused:
            found.append(refused)
        problems.extend(replace(p, index=index) for p in found)
        written.append(canonical)
    return problems, written


def delete_object(root: Path, ref: str, cat: Catalog | None = None) -> None:
    """Supprime le fichier d'un objet (`type/CLÉ`) ; refusé tant qu'une relation
    l'utilise."""
    space = read_cartographie(root, cat or catalog())
    _refuse_duplicates(space)
    found = space.objects.get(ref)
    if found is None:
        raise CartographieError("object_not_found", status=404, key=ref)
    users = space.users(ref)
    if users:
        raise CartographieError("object_in_use", status=409, key=ref, relations=users)
    remove_object_files(root, found[0], found[1])


def remove_object_files(root: Path, path: str, obj: CartoObject) -> None:
    """Retire un objet supprimé et ce qui n'existe que pour lui : son fichier, sa règle propre
    de champ calculé (ticket 12892431) et son fichier de liens (ticket 0318d40d ; un objet
    recréé sous la même clé hériterait sinon des liens de l'ancien). Le seul geste de
    suppression d'un objet : la fiche, l'import et la suppression en masse l'appellent tous
    (bug C15 : la suppression en masse oubliait les liens). Ses tags et son verrou sont
    dans son fichier et partent avec lui."""
    (root / path).unlink()
    forget_object_rules(root, obj.type, obj.key)
    delete_links_file(root, obj.type, obj.key)


def delete_objects(root: Path, refs: list[str], cat: Catalog | None = None) -> None:
    """Supprime un lot d'objets (`type/CLÉ`, un import, ticket 6d36073b), par la règle
    de `delete_object` vue sur l'**état final** : un objet n'est refusé que si une
    relation qui reste le vise (une relation supprimée dans le même lot ne retient
    rien). Tout ou rien : le premier refus remonte avant toute suppression."""
    space = read_cartographie(root, cat or catalog())
    _refuse_duplicates(space)
    going = set(refs)
    for ref in refs:
        if ref not in space.objects:
            raise CartographieError("object_not_found", status=404, key=ref)
        users = [u for u in space.users(ref) if u not in going]
        if users:
            raise CartographieError("object_in_use", status=409, key=ref, relations=users)
    for ref in refs:
        remove_object_files(root, *space.objects[ref])


def allowed_between(
    root: Path, source_key: str, target_key: str, cat: Catalog | None = None
) -> list[str]:
    """Les types de relation ArchiMate permis de l'objet `source_key` vers l'objet
    (ou la relation) `target_key` (`type/CLÉ`). Refus nommé si l'un des deux
    n'existe pas."""
    cat = cat or catalog()
    return read_cartographie(root, cat).allowed(source_key, target_key, cat)


def relation_types_between(
    root: Path, source_key: str, target_key: str, cat: Catalog | None = None
) -> list[CartoType]:
    """Les types de relation **de l'espace** que l'on peut créer entre ces deux
    objets (ceux dont le `x-archimate` est permis), par libellé : ce que proposent
    « + Relier… » et le délégué des relations permises du diagramme."""
    cat = cat or catalog()
    return read_cartographie(root, cat).relation_types(source_key, target_key, cat)


def _property_settings(root: Path, slug: str) -> dict[str, dict[str, Any]]:
    """Les réglages par propriété du fichier d'extension d'un type, toutes clés
    comprises (ticket 675c2a5a)."""
    try:
        return property_settings(read_extend_data(root, slug))
    except ExtendUnreadable as exc:
        raise CartographieError("type_extend_unreadable", detail=exc.detail) from None


def save_presentations(
    root: Path, slug: str, items: list[Presentation], cat: Catalog | None = None
) -> None:
    """Remplace la présentation des objets reliés dans la fiche des objets d'un type
    d'élément (liste vide : retirée, la fiche revient à la liste des relations seule).
    Refus nommés."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    ctype = space.types.get(slug)
    if ctype is None:
        raise CartographieError("type_not_found", status=404, slug=slug)
    base = cat.get(ctype.archimate)
    if base is not None and base.is_relation:
        raise CartographieError("presentation_on_relation", status=400, slug=slug)
    relation_properties = {
        s: list(t.properties)
        for s, t in space.types.items()
        if (b := cat.get(t.archimate)) is not None and b.is_relation
    }
    object_properties = {
        s: list(t.properties) for s, t in space.types.items() if s not in relation_properties
    }
    numeric_properties = {
        s: [name for name, schema in space.types[s].properties.items() if is_numeric_schema(schema)]
        for s in object_properties
    }
    check_presentations(
        items,
        relation_properties,
        list(object_properties),
        object_properties,
        numeric_properties,
    )
    write_extend_sections(root, slug, {PRESENTATIONS_KEY: presentations_section(items)})


def save_views(root: Path, slug: str, items: list[View], cat: Catalog | None = None) -> None:
    """Remplace les vues des relations dans la fiche des objets d'un type d'élément
    (ticket 9dcdab3d ; liste vide : section retirée). Une entrée d'un format inconnu est
    conservée si elle est identique à celle du fichier. Refus nommés."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    ctype = space.types.get(slug)
    if ctype is None:
        raise CartographieError("type_not_found", status=404, slug=slug)
    base = cat.get(ctype.archimate)
    if base is not None and base.is_relation:
        raise CartographieError("view_on_relation", status=400, slug=slug)
    relations = {
        s
        for s, t in space.types.items()
        if (b := cat.get(t.archimate)) is not None and b.is_relation
    }
    context = ViewContext(
        relation_types=frozenset(relations),
        object_types=frozenset(s for s in space.types if s not in relations),
        properties={s: list(t.properties) for s, t in space.types.items()},
        numeric={
            s: [n for n, schema in t.properties.items() if is_numeric_schema(schema)]
            for s, t in space.types.items()
        },
    )
    check_views(items, space.views.get(slug, []), context)
    write_extend_sections(root, slug, {VIEWS_KEY: views_section(items)})


def save_gabarits(
    root: Path,
    slug: str,
    items: list[Gabarit],
    cat: Catalog | None = None,
    seen_of: Callable[[Cartographie], Seen] | None = None,
) -> None:
    """Remplace les gabarits des producteurs de contenu d'un type (epic bc81f597, ticket
    47a22a91 ; liste vide : section retirée), sur un type d'objet comme sur un type de
    relation. Refus nommés (`gabarits.check`) ; les entrées qui désignent une propriété ou
    un type de relation qui n'existe plus sont retirées.

    `seen_of` (l'onglet du type, ticket 28c8d16b) : l'arbre du type tel qu'il est, rangé
    dans `vus` de chaque gabarit réglé (créé, ou dont le réglage change) ; les autres
    gardent le leur (`gabarits.with_seen`)."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    if slug not in space.types:
        raise CartographieError("type_not_found", status=404, slug=slug)
    items = [normalized(item) for item in items]
    check_gabarits(items)
    properties = space.type_properties(slug, cat)
    # Avec les propriétés de chaque type de relation : une propriété de relation décochée
    # puis retirée de son type disparaît du gabarit à cette écriture (ticket 6991e1d8).
    relations = {r: space.type_properties(r, cat) for r in space.relation_type_slugs(cat)}
    items = [cleaned_gabarit(item, properties, relations) for item in items]
    if seen_of is not None:
        saved = [
            cleaned_gabarit(normalized(item), properties, relations)
            for item in space.gabarits.get(slug, [])
        ]
        items = with_seen(items, saved, seen_of(space))
    write_extend_sections(root, slug, {GABARITS_KEY: gabarits_section(items)})


# Section du fichier d'extension : les propriétés masquées dans les grilles des objets
# (ticket cfb749d4, Gael : « cacher le champ dans les propertyGrid »).
HIDDEN_KEY = "masquees"


def parse_hidden(data: dict[str, Any]) -> list[str]:
    """La section `masquees` (déjà lue). Illisible : « type_extend_unreadable »."""
    raw = data.get(HIDDEN_KEY)
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(h, str) for h in raw):
        raise CartographieError("type_extend_unreadable", detail=f"{HIDDEN_KEY} : liste de noms")
    return list(raw)


# Section du fichier d'extension : la définition propre au type (ticket 46a0d9b1, Gael :
# « je veux pouvoir personnaliser le message dans le paramétrage de la relation »).
# Sans elle, les fenêtres « Relier » montrent la définition du concept ArchiMate.
DEFINITION_KEY = "definition"
MAX_DEFINITION = 500


def parse_definition(data: dict[str, Any]) -> str:
    """La section `definition` (déjà lue) ; absente : chaîne vide."""
    raw = data.get(DEFINITION_KEY)
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise CartographieError("type_extend_unreadable", detail=f"{DEFINITION_KEY} : un texte")
    return raw.strip()


def save_locks(root: Path, slug: str, locks: TypeLocks, cat: Catalog | None = None) -> None:
    """Remplace les verrous du type (ticket 77515264) ; aucun : la section part."""
    space = read_cartographie(root, cat or catalog())
    if slug not in space.types:
        raise CartographieError("type_not_found", status=404, slug=slug)
    write_extend_sections(root, slug, {LOCKS_KEY: locks.section()})


def save_allowed_links(
    root: Path, slug: str, kinds: Iterable[str], cat: Catalog | None = None
) -> None:
    """Remplace les sortes de lien permises du type (ticket 0318d40d) ; aucune : la
    section part. Décocher ne touche à aucun lien déjà posé : ils restent lus et
    retirables, seul l'ajout est refusé (`object_link_writes`)."""
    space = read_cartographie(root, cat or catalog())
    if slug not in space.types:
        raise CartographieError("type_not_found", status=404, slug=slug)
    write_extend_sections(root, slug, {ALLOWED_KEY: allowed_section(kinds)})


def save_definition(root: Path, slug: str, text: str, cat: Catalog | None = None) -> None:
    """Remplace la définition propre au type ; vide : retirée (retour à celle d'ArchiMate)."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    if slug not in space.types:
        raise CartographieError("type_not_found", status=404, slug=slug)
    text = text.strip()
    if len(text) > MAX_DEFINITION:
        raise CartographieError("type_definition_too_long", status=400, max=MAX_DEFINITION)
    write_extend_sections(root, slug, {DEFINITION_KEY: text or None})
