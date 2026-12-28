"""Registre des types de document (epic « Primitives MCP — écriture commune par type
de document », enabler 7b4b8f3a).

Les primitives communes (`write_documents`, `patch_document`, `read_document`,
`read_schema`, `list_document_types`) savent toutes, pour un type de document, la même chose :
quelle identité demander, où ranger, si un chemin peut être fourni, quel standard
suit le contenu, quelle syntaxe sert à le modifier et quelle capacité il faut. Cette
déclaration vit **ici, une seule fois** ; les primitives la lisent, aucune ne la
recopie.

Décision de Gael : l'agent ne choisit pas l'emplacement d'un document (« pour écrire un
objet Application Component, il y a une place dédiée dans le repo. L'agent n'a pas son
mot à dire »). Le chemin se déduit du type de document et de l'identité, par **les fonctions des
services** — celles qu'utilise l'écran : aucune constante d'emplacement n'est recopiée.
Le paramètre `path` reste possible, mais chaque type de document déclare s'il est interdit ou
autorisé ; il est interdit pour tous les types de document aujourd'hui (le premier cas autorisé
prévu : les datasets, le jour où les domaines deviendront des répertoires).

Une identité invalide (slug mal formé, type inconnu, clé vide…) est refusée avec une
erreur qui nomme le champ (`write_identity_invalid`).

Décisions de Gael (27 novembre) : un processus BPMN s'identifie par **sa** clé (celle de
son fichier ; un processus métier peut en avoir plusieurs) ; une certification par son
**slug** — son fichier porte un identifiant interne, retrouvé dans l'espace, et c'est le
service qui le nomme à la création, comme à l'écran (`Location.path` vaut alors None).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from ossie_studio.authz.diagram_types import ARCHIMATE, BPMN, DMN, SEQUENCE
from ossie_studio.authz.kind_rights import (
    ASSET,
    CREATE,
    DATASET,
    DELETE,
    DOMAIN,
    RULES,
    UPDATE,
    KindRights,
    carto_kind,
    diagram_kind,
)
from ossie_studio.cartographie.decision import DECISIONS_DIR, decision_path
from ossie_studio.cartographie.diagram import (
    MODELS_DIR,
    RULES_DIR,
    diagram_path,
    graphic_path,
    rules_path,
)
from ossie_studio.cartographie.indexed import IndexedCartographie
from ossie_studio.cartographie.model import (
    TYPES_DIR,
    is_valid_icon_name,
    is_valid_key,
    object_path,
    object_ref,
    type_path,
)
from ossie_studio.cartographie.object_links import links_path
from ossie_studio.cartographie.process import PROCESSES_DIR, process_path
from ossie_studio.cartographie.rights import is_relation_type
from ossie_studio.cartographie.sequence import SEQUENCES_DIR, sequence_path
from ossie_studio.cartographie.sequence_icons import SETTINGS_PATH as SEQUENCE_SETTINGS_PATH
from ossie_studio.cartographie.sequence_icons import icon_path
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.cartographie.visibility import CartoVisibility, space_lookup, visible_items
from ossie_studio.contrats.format import CONTRATS_DIR
from ossie_studio.doc_index.search import Snapshot
from ossie_studio.documentation.format import DOCUMENTATION_DIR
from ossie_studio.domains.documents import DOMAINS_DIR
from ossie_studio.errors import ApiError
from ossie_studio.governance import classification_rules as classification_rule_service
from ossie_studio.governance import tag_rules as tag_rule_service
from ossie_studio.governance.builtin_classification_rules import builtin_classification_rules
from ossie_studio.governance.builtin_tag_rules import builtin_rules
from ossie_studio.governance.relation_profiles import profile_path as relation_profile_path
from ossie_studio.governance.repo import (
    GOVERNANCE_DIR,
    InvalidGovernanceId,
    cert_path,
    path_or_none,
    read_certs,
    scheme_path,
    tag_path,
)
from ossie_studio.mcp_surface import (
    contrat_documents,
    contrat_schemas,
    documentation_documents,
    fiche_documents,
    raw_documents,
    source_files,
    theme_documents,
)
from ossie_studio.mcp_surface import document_type_domains as domains
from ossie_studio.mcp_surface import document_type_lists as lists
from ossie_studio.mcp_surface import document_type_stores as stores
from ossie_studio.mcp_surface.document_type_base import (
    DocumentError,
    IdentityField,
    IndexLister,
    IndexSnapshot,
    Item,
    ListComplement,
    Lister,
    ListFilter,
    ListTally,
    Location,
    RuleDeclaration,
    Store,
)
from ossie_studio.mcp_surface.raw_documents import RawReader
from ossie_studio.mcp_surface.suggest import did_you_mean
from ossie_studio.parsers.application import extend_file, key_of
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.model import load_model, model_key
from ossie_studio.referentiels.repo import REFERENTIELS_DIR, model_path, values_path
from ossie_studio.slugs import is_valid_slug
from ossie_studio.sources.asset_files import is_extend_name
from ossie_studio.sources.collect_core import RAW_DIR
from ossie_studio.sources.curation import is_schema_file
from ossie_studio.sources.module_views import module_view_path
from ossie_studio.sources.paths import (
    ASSETS_DIR,
    MANIFEST_FILENAME,
    SOURCES_DIR,
    is_valid_source_slug,
    source_rel_dir,
)
from ossie_studio.themes.format import THEMES_DIR

PathRule = Literal["forbidden", "allowed"]
Syntax = Literal["jsonpath", "xpath"]


Locator = Callable[[Path | None, Mapping[str, Any]], Location]


@dataclass(frozen=True)
class DocumentType:
    name: str
    description: str  # en anglais, pour l'agent
    label: str  # en français, pour l'écran et les messages
    identity: tuple[IdentityField, ...]
    standard: str  # l'identifiant à passer à describe_standard
    syntax: Syntax  # la syntaxe des chemins de patch_document
    capability: str  # pour écrire : la même que l'écran
    read_capability: str  # pour lire
    locator: Locator
    store: Store  # le validateur : le service de l'écran
    # La liste du type de document (list_documents), par le service de l'écran sur les
    # fichiers ; None quand elle ne se fait que par l'index (`index_lister`) : les types
    # qui lisent raw, en base (epic « Raw hors du dépôt de travail », ticket 1e5b3664).
    lister: Lister | None = None
    # Les champs du contenu qui portent l'identité : ils ne changent jamais (Gael :
    # « il faut recréer un objet et supprimer le précédent »).
    identity_paths: tuple[str, ...] = ()
    # Les autres champs figés (JSONPath dans le contenu).
    frozen: tuple[str, ...] = ()
    # Les filtres propres au type de document que list_documents accepte (en plus de l'identité
    # partielle et de la recherche texte, communes).
    list_filters: tuple[ListFilter, ...] = ()
    path_rule: PathRule = "forbidden"
    path_root: str = ""  # sous laquelle doit rester un chemin autorisé
    # Écriture permise, ou interdite (ticket 56f3784a) : un type de document en lecture seule est
    # produit par une action, que nomme le refus (`produced_by`).
    writable: bool = True
    produced_by: tuple[str, ...] = ()
    # Le message du refus d'écrire, quand nommer l'action ne suffit pas (une vue de module :
    # l'écran choisit les ancres, la collecte les liens — ticket 34bfd05b).
    read_only_reason: str = ""
    # Le document est lui-même un schéma : read_schema le lit par son identité.
    is_schema: bool = False
    # Le schéma du contenu, défini par le code (ticket b4aeae83) : read_schema(document_type) le
    # rend tel quel (un dataset : la part Ossie 0.1.1 officielle et la part extension).
    content_schema: Callable[[], dict[str, Any]] | None = None
    # Le champ d'identité qui donne le schéma exact du contenu (read_schema), et le
    # type de document du document qui porte ce schéma : son identité (un seul champ) prend la
    # valeur de ce champ (le type d'un objet → le document carto_type de ce slug).
    typed_by: str | None = None
    schema_document_type: str | None = None
    # Les règles de validation du type de document (ticket d7139b17) : ajouter une règle
    # revient à la déclarer ici, sans toucher à la publication (`doc_index/rules.py`).
    validation: tuple[RuleDeclaration, ...] = ()
    # La liste tirée de l'index des documents (ticket 06171fd3) : list_documents la
    # préfère au `lister`, qui parcourt le dépôt ; `index_types` : les types de document
    # qu'elle lit dans l'index.
    index_lister: IndexLister | None = None
    index_types: tuple[str, ...] = ()
    # Ce que la liste tirée de l'index lit quand une recherche n'en consulte qu'une partie
    # (ticket 35cfae90 : les relations d'un objet) ; sinon tous les documents des
    # `index_types`.
    index_snapshot: IndexSnapshot | None = None
    # Le préfixe des fichiers dont la liste lit les faits dans l'index (ticket
    # 4618ee38) : `sources/` pour les schémas raw, assets, extensions, points d'entrée ;
    # ou plusieurs préfixes (ticket 3ad04bfc : un modèle lit ses règles ailleurs).
    index_facts: str | tuple[str, ...] | None = None
    # La liste lit raw (epic « Raw hors du dépôt de travail », ticket 69c297b7) : les
    # fichiers de `sources/<source>/raw/` de l'instantané viennent de la base
    # (`raw_documents.with_space_raw`), plus du dépôt.
    index_raw: bool = False
    # Le document vit dans raw, en base (ticket 69c297b7) : read_document le lit par ce
    # lecteur, jamais dans le dépôt ; une identité partielle se complète par la liste.
    raw_reader: RawReader | None = None
    # La clé de genre du document pour les droits par genre (ticket e33f145d,
    # `authz/kind_rights.py`), contrôlée à chaque écriture comme l'API le fait : None, le
    # type de document ne se règle pas par genre. Le ticket 6aee9bd6 y branche les autres
    # genres (dataset, domaine, diagrammes) sans toucher à `document_writes`.
    kind_of: Callable[[Path, Mapping[str, Any]], str] | None = None
    # L'action contrôlée pour chaque geste du lot (créer / remplacer / supprimer), quand
    # ce n'est pas le même mot (ticket 6aee9bd6) : une relation de datasets, une référence
    # ou une métrique sont des parties du domaine (« modifier » sur Domaine, comme à
    # l'écran), les règles de tri se gèrent par « gérer les règles » sur Asset.
    kind_actions: Mapping[str, str] | None = None
    # Le pendant de `kind_of` pour la lecture (ticket 18ccd1a9) : le refus de consulter CE
    # document — (genre, action) — ou None. Appelé par `read_document` seulement, dans la
    # lecture même du document, pour la personne derrière une connexion : un agent ne lit
    # pas une fiche que l'écran refuse à la personne. Ni `list_documents` ni les autres
    # lectures ne l'appellent, volontairement : ce qui est fermé, c'est la fiche, pas la
    # présence dans une liste (décision de Gael, 06/12/2026). None : aucun droit « voir »
    # ne se règle pour ce type de document.
    view_refusal: Callable[[Path, Location, KindRights], tuple[str, str] | None] | None = None
    # Le pendant de `view_refusal` pour `list_documents` (décision de Gael du 11/12/2026,
    # ticket 8200bc31) : la liste telle que l'écran la montre à la personne derrière une
    # connexion, sur l'index (`Snapshot`) ou les fichiers (`Path`) de la vue listée. Un
    # document fermé reste listé (décision du 06/12/2026) ; la règle de l'écran peut en
    # marquer ou en retirer. None : la liste ne dépend d'aucun droit « voir ».
    list_view: (
        Callable[[Snapshot | None, Path | None, list[Item], KindRights], list[Item]] | None
    ) = None
    # Le décompte ajouté à la réponse de list_documents (ticket 59ccd341 : le voisinage d'un
    # objet de la cartographie) ; None : la réponse n'a que la page et son total.
    list_tally: ListTally | None = None
    # Le document est un fichier du code d'une source, lu dans son clone sur le volume des
    # sources (ticket 4a4d7d86, `source_files.py`) : ni dans le dépôt de l'espace ni en
    # base. `read_document` et `list_documents` passent alors par ce module, qui tient
    # les gardes propres à un contenu tiers (liens, `.git`, exclusions, binaires).
    reads_source_code: bool = False
    # Ce que la liste ajoute depuis la base, lu une fois par appel (ticket 1744d1c0) ;
    # None : la liste ne lit que les fichiers ou l'index.
    list_complement: ListComplement | None = None

    def kind_action(self, action: str) -> str:
        return (self.kind_actions or {}).get(action, action)

    def locate(
        self,
        root: Path | None,
        identity: Mapping[str, Any],
        path: str | None = None,
        *,
        creating: bool = False,
    ) -> Location:
        """L'emplacement d'un document de ce type de document, calculé depuis son identité ; un
        `path` fourni est soumis à la règle du type de document. `root` (l'espace) sert aux
        contrôles qui le lisent : type de cartographie connu, clé d'un référentiel.
        `creating` (write_documents) : un champ `generated` peut manquer, l'emplacement est
        alors sans chemin (le service le nomme en créant le document)."""
        self._check_fields(identity, creating=creating)
        location = self.locator(root, identity)
        given = (path or "").strip()
        if not given:
            return location
        if self.path_rule == "forbidden":
            raise DocumentError(
                "write_path_forbidden",
                "path",
                f"Le chemin est fixé par le système pour le type de document {self.name} ; ne pas "
                f"le fournir.",
                expected=location.path,
            )
        return Location(self.name, location.identity, self._allowed(given), location.entry)

    def missing_generated(self, identity: Mapping[str, Any]) -> list[str]:
        """Les champs `generated` absents de l'identité (le service les calculera)."""
        return [f.name for f in self.identity if f.generated and _blank(identity.get(f.name))]

    def _check_fields(self, identity: Mapping[str, Any], *, creating: bool = False) -> None:
        names = [f.name for f in self.identity]
        for f in self.identity:
            value = identity.get(f.name)
            if _blank(value) and not (creating and f.generated):
                raise DocumentError(
                    "write_identity_invalid",
                    f.name,
                    f"Le champ « {f.name} » est obligatoire pour le type de document {self.name} "
                    f"({f.format}).",
                )
        for name in identity:
            if name not in names:
                raise DocumentError(
                    "write_identity_invalid",
                    name,
                    f"Le type de document {self.name} ne connaît pas le champ « {name} » ; son "
                    f"identité "
                    f"est : {', '.join(names)}.",
                )

    def _allowed(self, given: str) -> str:
        pure = PurePosixPath(given)
        root = PurePosixPath(self.path_root)
        if pure.is_absolute() or ".." in pure.parts or not pure.is_relative_to(root):
            raise DocumentError(
                "write_path_outside_root",
                "path",
                f"Le chemin d'un document du type de document {self.name} reste sous "
                f"{self.path_root}/, "
                "sans « .. » ni chemin absolu.",
                received=given,
            )
        return pure.as_posix()


# --- Contrôles d'identité (ceux des services, jamais recopiés) ---------------------------


def _bad(doc_type: str, field: str, value: Any, expected: str) -> DocumentError:
    return DocumentError(
        "write_identity_invalid",
        field,
        f"« {field} » invalide pour le type de document {doc_type} : {expected} ; reçu « {value} "
        f"».",
        received=value,
    )


def _slug(doc_type: str, field: str, identity: Mapping[str, Any]) -> str:
    value = identity[field]
    if not isinstance(value, str) or not is_valid_slug(value):
        raise _bad(doc_type, field, value, "minuscules, chiffres et tirets (ex. « application »)")
    return value


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _key(doc_type: str, field: str, identity: Mapping[str, Any]) -> str:
    value = identity[field]
    if not isinstance(value, str) or not is_valid_key(value):
        raise _bad(doc_type, field, value, "majuscules, chiffres et tirets (ex. « APP-CAISSE »)")
    return value


def _ids(identity: Mapping[str, Any], *names: str) -> dict[str, Any]:
    return {name: identity[name] for name in names}


# --- Les types de document ------------------------------------------------------------------------


def _carto_type(root: Path | None, identity: Mapping[str, Any]) -> Location:
    slug = _slug("carto_type", "slug", identity)
    return Location("carto_type", _ids(identity, "slug"), type_path(slug))


def _carto_objet_kind(root: Path, identity: Mapping[str, Any]) -> str:
    """Objet ou relation selon le type ArchiMate du type de l'objet (ticket e33f145d)."""
    slug = str(identity.get("type") or "")
    return carto_kind(slug, is_relation_type(root, slug))


def _carto_objet_view(root: Path, location: Location, rights: KindRights) -> tuple[str, str] | None:
    """Le refus de consulter la fiche d'un objet ou d'une relation, s'il y en a un (ticket
    18ccd1a9). La règle n'est pas refaite ici : c'est celle de l'écran
    (`cartographie/visibility.py`), sur la cartographie de la vue lue — une relation se lit
    dès qu'une de ses extrémités est visible, et le refus porte le même genre et la même
    action que le 403 de la fiche."""
    read: list[Cartographie] = []

    def space() -> Cartographie:
        if not read:
            read.append(read_cartographie(root))
        return read[0]

    visibility = CartoVisibility(rights, lambda value: space_lookup(space())(value))
    # Sans réglage par type d'objet, rien n'est refusé et la cartographie n'est pas lue.
    if not visibility.active:
        return None
    # L'objet que la cartographie tient pour CE fichier : c'est le fichier qui est rendu,
    # quelle que soit la façon dont l'agent l'a désigné. Un fichier qu'elle ne connaît pas
    # (illisible pour elle) est refusé par défaut, comme une extrémité pendante.
    known = next((ref for ref, (path, _) in space().objects.items() if path == location.path), None)
    identity = location.identity
    try:
        visibility.require(known or object_ref(str(identity["type"]), str(identity["key"])))
    except ApiError as exc:
        return str(exc.args_dict["kind"]), str(exc.args_dict["action"])
    return None


def _carto_objets_listed(
    snap: Snapshot | None, root: Path | None, items: list[Item], rights: KindRights
) -> list[Item]:
    """La liste des objets pour la personne (décision de Gael du 11/12/2026, ticket
    8200bc31) : la règle de la liste de l'écran (`visible_items`), pas refaite ici. Chaque
    objet reste, marqué `viewable` (faux : `read_document` le refusera) ; une relation dont
    aucune extrémité n'est visible disparaît. Les extrémités se cherchent dans toute la
    cartographie de la vue, pas dans la seule page ou les seuls documents filtrés. Sans
    réglage par type d'objet : liste inchangée, sans `viewable`, cartographie non relue."""
    read: list[IndexedCartographie | Cartographie] = []

    def space() -> IndexedCartographie | Cartographie:
        if not read:
            if snap is not None:
                read.append(IndexedCartographie(snap))
            else:
                assert root is not None
                read.append(read_cartographie(root))
        return read[0]

    visibility = CartoVisibility(rights, lambda value: space_lookup(space())(value))
    if not visibility.active:
        return items
    rows = []
    for item in items:
        ref = object_ref(str(item.identity["type"]), str(item.identity["key"]))
        found = space().find(ref)
        rows.append({"ref": ref, "is_relation": bool(found and found[1].is_relation), "item": item})
    return [
        replace(row["item"], summary={**row["item"].summary, "viewable": row["viewable"]})
        for row in visible_items(rows, visibility)
    ]


def _fixed_kind(kind: str) -> Callable[[Path, Mapping[str, Any]], str]:
    """Un genre qui ne dépend pas du document (domaine, dataset, type de diagramme…)."""
    return lambda _root, _identity: kind


# Tout geste sur une partie d'un document se contrôle comme une seule action sur lui.
_AS_UPDATE = {CREATE: UPDATE, DELETE: UPDATE}
_AS_RULES = {CREATE: RULES, UPDATE: RULES, DELETE: RULES}


def _carto_objet(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Un objet par son type et sa clé. Sans clé (création, `locate(creating=True)`) : la clé
    sera calculée par la règle du type (ticket bf0709ed), l'emplacement est sans chemin."""
    type_slug = _slug("carto_objet", "type", identity)
    generated = _blank(identity.get("key"))
    key = "" if generated else _key("carto_objet", "key", identity)
    if root is not None and type_slug not in read_cartographie(root).types:
        raise DocumentError(
            "write_identity_invalid",
            "type",
            f"Le type « {type_slug} » n'existe pas dans la cartographie de l'espace ; un objet "
            "(ou une relation) prend un type existant (list_documents, type de document "
            "carto_type).",
            received=type_slug,
        )
    if generated:
        return Location("carto_objet", {"type": type_slug}, None)
    return Location("carto_objet", _ids(identity, "type", "key"), object_path(type_slug, key))


def _carto_liens(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Les liens d'un objet (ticket 0318d40d), désignés comme l'objet : son type et sa clé.
    L'objet doit exister : on ne lie pas un objet absent."""
    type_slug = _slug("carto_liens", "type", identity)
    key = _key("carto_liens", "key", identity)
    if root is not None and object_ref(type_slug, key) not in read_cartographie(root).objects:
        raise DocumentError(
            "write_identity_invalid",
            "key",
            f"L'objet « {object_ref(type_slug, key)} » n'existe pas dans la cartographie : "
            "ses liens se posent sur un objet existant (list_documents, type de document "
            "carto_objet).",
            received=object_ref(type_slug, key),
        )
    return Location("carto_liens", _ids(identity, "type", "key"), links_path(type_slug, key))


def _diagram_file(doc_type: str, path_of: Callable[[str], str]) -> Locator:
    def locate(root: Path | None, identity: Mapping[str, Any]) -> Location:
        return Location(
            doc_type, _ids(identity, "slug"), path_of(_slug(doc_type, "slug", identity))
        )

    return locate


def _processus(root: Path | None, identity: Mapping[str, Any]) -> Location:
    return Location(
        "processus", _ids(identity, "key"), process_path(_key("processus", "key", identity))
    )


def _decision(root: Path | None, identity: Mapping[str, Any]) -> Location:
    return Location(
        "decision", _ids(identity, "key"), decision_path(_key("decision", "key", identity))
    )


def _sequence(root: Path | None, identity: Mapping[str, Any]) -> Location:
    return Location(
        "sequence", _ids(identity, "key"), sequence_path(_key("sequence", "key", identity))
    )


def _referentiel(doc_type: str, identity: Mapping[str, Any]) -> str:
    name = identity["referentiel"]
    # Un texte, jamais converti (ticket 5dd1972e) : la garde des référentiels internes
    # (`internal.hidden`) ne reconnaît que des noms textuels ; le nombre 2026 converti
    # ici en « 2026 » lisait le modèle d'un référentiel interne qu'elle n'avait pas vu.
    # Garde et chemin décident ainsi sur la même valeur.
    if not isinstance(name, str):
        raise _bad(doc_type, "referentiel", name, "le slug d'un référentiel (ex. « pays »)")
    try:
        model_path(name)
    except ReferentielError:
        raise _bad(
            doc_type, "referentiel", name, "le slug d'un référentiel (ex. « pays »)"
        ) from None
    return name


def _referentiel_modele(root: Path | None, identity: Mapping[str, Any]) -> Location:
    name = _referentiel("referentiel_modele", identity)
    return Location("referentiel_modele", _ids(identity, "referentiel"), model_path(name))


def _referentiel_valeur(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Une valeur dans `valeurs.json` : sa clé suit le modèle du référentiel (un champ,
    ou plusieurs pour une clé composée)."""
    doc_type = "referentiel_valeur"
    name = _referentiel(doc_type, identity)
    given = identity["key"]
    fields: list[str] | None = None
    if root is not None:
        file = root / model_path(name)
        if not file.is_file():
            raise DocumentError(
                "write_identity_invalid",
                "referentiel",
                f"Le référentiel « {name} » n'existe pas dans l'espace (list_documents, "
                "type de document referentiel_modele).",
                received=name,
            )
        fields = model_key(load_model(file.read_bytes()))
    entry = _entry(doc_type, given, fields)
    return Location(doc_type, _ids(identity, "referentiel", "key"), values_path(name), entry)


def _entry(doc_type: str, given: Any, fields: list[str] | None) -> tuple[Any, ...]:
    """Les valeurs de la clé, dans l'ordre du modèle. Une clé d'un seul champ peut se
    donner seule ; une clé composée se donne en objet {champ: valeur}."""
    if isinstance(given, Mapping):
        if fields is None:
            return tuple(given.values())
        missing = [f for f in fields if f not in given]
        extra = [f for f in given if f not in fields]
        if missing or extra:
            raise DocumentError(
                "write_identity_invalid",
                "key",
                f"« key » : la clé d'une valeur de ce référentiel est faite de : "
                f"{', '.join(fields)}"
                + (f" ; manque : {', '.join(missing)}" if missing else "")
                + (f" ; en trop : {', '.join(extra)}" if extra else "")
                + ".",
                expected=fields,
                received=dict(given),
            )
        return tuple(given[f] for f in fields)
    if fields is not None and len(fields) != 1:
        raise DocumentError(
            "write_identity_invalid",
            "key",
            f"« key » : la clé de ce référentiel est composée ({', '.join(fields)}) : la donner "
            "en objet {champ: valeur}.",
            expected=fields,
            received=given,
        )
    return (given,)


_UNSAFE_GOVERNANCE_ID = re.compile(r"[\s\x00-\x1f\x7f]")


def _governance(doc_type: str, path_of: Callable[[str], str], example: str) -> Locator:
    def locate(root: Path | None, identity: Mapping[str, Any]) -> Location:
        value = identity["id"]
        # Refusé avant tout accès au disque (ticket 3378fc8e) : une valeur non textuelle
        # était convertie par `str()`, et un espace, une tabulation, un retour à la ligne
        # ou un caractère nul passaient dans le nom du fichier (un nul fait lever l'accès
        # au disque : erreur interne). `_safe_name` refuse aussi espaces et caractères de
        # contrôle depuis la décision de Gael (même ticket) ; ce contrôle reste pour la
        # valeur non textuelle, et pour refuser avant tout calcul de chemin.
        if not isinstance(value, str) or _UNSAFE_GOVERNANCE_ID.search(value):
            raise _bad(doc_type, "id", value, f"un identifiant sûr (ex. « {example} »)")
        try:
            path = path_of(value)
        except InvalidGovernanceId:
            raise _bad(doc_type, "id", value, f"un identifiant sûr (ex. « {example} »)") from None
        return Location(doc_type, _ids(identity, "id"), path)

    return locate


def _certification(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Une certification, par son slug : le fichier de celle qui le porte ; aucun
    pour une nouvelle (le service le nomme)."""
    slug = _slug("certification", "slug", identity)
    found = next((c for c in read_certs(root) if c.slug == slug), None) if root else None
    # Ticket 3378fc8e : un fichier écrit à la main dont l'identifiant ne fait pas un nom de
    # fichier (espace, contrôle, `/`) est écarté comme dans les listes, au lieu de lever une
    # erreur interne ; une création sur ce slug est refusée par `certification_slug_taken`.
    path = path_or_none(cert_path, found.id) if found else None
    return Location("certification", {"slug": slug}, path)


def _source(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Une source : son manifeste, `sources/<slug>/manifest.yaml`."""
    source = identity["source"]
    if not isinstance(source, str) or not is_valid_source_slug(source):
        raise _bad("source", "source", source, "le slug d'une source (list_documents)")
    return Location("source", {"source": source}, f"{source_rel_dir(source)}/{MANIFEST_FILENAME}")


def _source_file(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Un fichier du code d'une source (ticket 4a4d7d86) : son chemin est celui du dépôt
    de la source, contrôlé par `source_files.check_path` ; il ne vit pas dans l'espace."""
    source = identity["source"]
    if not isinstance(source, str) or not is_valid_source_slug(source):
        raise _bad("fichier_source", "source", source, "le slug d'une source")
    return Location("fichier_source", dict(identity), identity["path"])


def _raw_extension(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """L'extension d'un objet raw : `<source>/raw/<clé>.extend.yaml`, à côté du schéma
    que l'identité désigne (même identité que `schema_raw`)."""
    schema = _schema_file("extension_raw", RAW_DIR)(root, identity)
    assert schema.path is not None
    folder, _sep, name = schema.path.rpartition("/")
    return Location("extension_raw", schema.identity, f"{folder}/{extend_file(key_of(name))}")


def _entry_point(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Un point d'entrée : une entrée du `.extend.yaml` du schéma qui le porte (classe
    ou module) ; l'identité ne contient aucun chemin."""
    try:
        carrier = _schema_file("point_entree", RAW_DIR)(
            root, {**identity, "name": identity["owner"]}
        )
    except DocumentError as exc:
        if exc.field != "name":
            raise
        raise _bad(
            "point_entree", "owner", identity["owner"], "le schéma qui le porte (la liste le rend)"
        ) from None
    assert carrier.path is not None
    for name in ("method", "endpoint"):
        if not isinstance(identity[name], str):
            raise _bad("point_entree", name, identity[name], "le texte que la liste rend")
    folder, _sep, schema = carrier.path.rpartition("/")
    ids = _ids(identity, "source", "owner", "method", "endpoint")
    return Location(
        "point_entree",
        ids,
        f"{folder}/{extend_file(key_of(schema))}",
        (ids["method"], ids["endpoint"]),
    )


def _sequence_icon(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Une icône de séquence : `cartographie/sequences/icones/<nom>.svg`, le fichier de
    l'espace (celui qu'écrit l'écran), qu'il existe ou que l'icône soit celle d'Ossie."""
    name = identity["name"]
    if not is_valid_icon_name(name):
        raise _bad(
            "icone_sequence", "name", name, "minuscules, chiffres et tirets (ex. « serveur-acme »)"
        )
    return Location("icone_sequence", _ids(identity, "name"), icon_path(str(name)))


def _sequence_settings(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Le réglage des séquences de l'espace : un seul document, sans identité."""
    return Location("reglage_sequences", {}, SEQUENCE_SETTINGS_PATH)


def _relation_profile(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Un profil de relations : `governance/relation-profiles/<id>.yaml` (le chemin du
    service de l'écran)."""
    value = identity["id"]
    try:
        path = relation_profile_path(str(value))
    except ValueError:
        raise _bad("profil_relation", "id", value, "un identifiant sûr (ex. « etoile »)") from None
    return Location("profil_relation", _ids(identity, "id"), path)


_MODULE_KEY = re.compile(r"^module-[a-z0-9]+(?:-[a-z0-9]+)*$")


def _module_view(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """La vue d'un module : `<source>/views/<clé du module>.view.yaml` (ticket 34bfd05b ;
    hors de raw depuis le ticket 1e5b3664, `module_view_path`). Le module se donne par sa
    clé (`module-…`) ou par le nom de son schéma raw."""
    source = identity["source"]
    if not isinstance(source, str) or not is_valid_source_slug(source):
        raise _bad(
            "vue_module",
            "source",
            source,
            "le slug d'une source (list_documents, type de document « source »)",
        )
    module = identity["module"]
    key = key_of(module) if isinstance(module, str) else ""
    if not _MODULE_KEY.fullmatch(key):
        raise _bad(
            "vue_module",
            "module",
            module,
            "la clé d'un module (« module-… », list_documents de schema_raw avec "
            "filters {kind: 'module'})",
        )
    return Location("vue_module", {"source": source, "module": key}, module_view_path(source, key))


def _schema_file(doc_type: str, folder: str) -> Locator:
    """Un schéma d'une source : `<source>/<folder>/<nom>` (raw/ ou assets/). Le nom est
    celui que rend la liste (un fichier de schéma, jamais « .. »)."""

    def locate(root: Path | None, identity: Mapping[str, Any]) -> Location:
        source = identity["source"]
        if not isinstance(source, str) or not is_valid_source_slug(source):
            raise _bad(
                doc_type,
                "source",
                source,
                "le slug d'une source (list_documents, type de document « source »)",
            )
        name = identity["name"]
        pure = PurePosixPath(str(name))
        valid = (
            isinstance(name, str)
            and not pure.is_absolute()
            and ".." not in pure.parts
            and is_schema_file(pure.name)
            and not (folder == ASSETS_DIR and is_extend_name(name))
        )
        if not valid:
            raise _bad(doc_type, "name", name, "le nom d'un schéma, tel que la liste le rend")
        path = f"{source_rel_dir(source)}/{folder}/{pure.as_posix()}"
        return Location(doc_type, _ids(identity, "source", "name"), path)

    return locate


_SLUG = "lowercase letters, digits and dashes"
_SOURCE_SLUG = "Slug of the source (list_documents, document type 'source')."
_KEY = "uppercase letters, digits and dashes"


# --- Règles de validation par type de document (ticket d7139b17) -------------------------------
# Gael : « La validation dépend en premier du type de document. On valide le document,
# les références et les règles entre fichiers. » Le moteur est `doc_index/rules.py`.
_READABLE = RuleDeclaration("parseable", "document")
_REFERENCES = RuleDeclaration("references", "references")
# Le raw n'est plus validé (ticket 1e5b3664) : il vit en base, hors de l'index ; les
# types qui le lisent (schéma raw, extension raw, point d'entrée) ne déclarent aucune
# règle. Reste la vue d'un module, au plus une information.
_RAW_READABLE = RuleDeclaration("parseable", "document", "warning")
_CARTO = RuleDeclaration("carto", "cross_file")
# Les fiches des producteurs de contenu (epic bc81f597) : produites par la publication, jamais
# écrites à la main. Ce qu'une règle y trouverait est au plus une information : un défaut
# d'une fiche ne bloque pas la publication qui la réécrit.
_PRODUCED_READABLE = RuleDeclaration("parseable", "document", "warning")
_GOVERNANCE = RuleDeclaration("governance", "cross_file")
_DOMAIN = RuleDeclaration("domain", "cross_file")
_MANIFEST = RuleDeclaration("source_manifest", "cross_file")
_REFERENTIEL = RuleDeclaration("referentiel", "cross_file")
# L'espace Documentation (ticket e00feca5) : la règle donne elle-même le niveau de chaque
# constat (`documentation/rules.py`), déclarée ici au plus haut.
_DOCUMENTATION = RuleDeclaration("documentation", "cross_file")
# Les thèmes (ticket 12843b76) : de même, la règle donne le niveau de chaque constat
# (`themes/rules.py`) — une référence cassée avertit sans bloquer.
_THEMES = RuleDeclaration("themes", "cross_file")

DOCUMENT_TYPES: tuple[DocumentType, ...] = (
    DocumentType(
        name="carto_type",
        validation=(_READABLE, _CARTO, _REFERENCES),
        description="A type of the map: its ArchiMate type and its added properties.",
        label="type de cartographie",
        identity=(IdentityField("slug", "Slug of the type.", f"{_SLUG}, e.g. 'application'"),),
        standard="carto-type",
        syntax="jsonpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=_carto_type,
        store=stores.CartoTypeStore(),
        lister=lists.carto_types,
        index_lister=lists.carto_types_indexed,
        index_types=("carto_type", "carto_objet"),
        # Les fichiers d'extension des types : leurs liens permis (ticket 8349628a).
        index_facts=f"{TYPES_DIR}/",
        list_filters=(lists.NATURE, lists.ARCHIMATE),
    ),
    DocumentType(
        name="carto_objet",
        validation=(_READABLE, _CARTO, _REFERENCES),
        description=(
            "An object of the map, or a relationship (an object of a relationship type, "
            "with source and cible)."
        ),
        label="objet de cartographie",
        identity=(
            IdentityField("type", "Slug of an existing type of the map.", f"{_SLUG}"),
            IdentityField(
                "key",
                "Functional key of the object. Omit it to create an object of a type whose "
                "generated key is active (x-identifiant of the type): the type's formula "
                "computes it, and the written key is returned in the identity.",
                f"{_KEY}, e.g. 'APP-CAISSE'",
                generated=True,
            ),
        ),
        standard="carto-objet",
        syntax="jsonpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=_carto_objet,
        store=stores.CartoObjectStore(),
        lister=lists.carto_objects,
        index_lister=lists.carto_objects_indexed,
        index_types=("carto_type", "carto_objet"),
        index_snapshot=lists.carto_objects_snapshot,
        list_filters=(
            lists.NATURE,
            lists.ARCHIMATE,
            lists.SOURCE,
            lists.CIBLE,
            lists.VOISIN_DE,
            lists.PROFONDEUR,
            lists.VOISIN_TYPE,
        ),
        list_tally=lists.neighbourhood_tally,
        identity_paths=("$.cle", "$.type"),
        frozen=("$.source", "$.cible"),
        typed_by="type",
        schema_document_type="carto_type",
        kind_of=_carto_objet_kind,
        view_refusal=_carto_objet_view,
        list_view=_carto_objets_listed,
    ),
    DocumentType(
        name="carto_liens",
        validation=(_READABLE, _CARTO),
        description=(
            "The links of an object of the map to contracts, datasets and pages of the "
            "Documentation space, stored beside the object (never in its file): allowed "
            "per type (liens_permis of the type), and allowed on a locked object."
        ),
        label="liens d'un objet de cartographie",
        identity=(
            IdentityField("type", "Slug of the type of the object.", f"{_SLUG}"),
            IdentityField("key", "Functional key of the object.", f"{_KEY}, e.g. 'FLX-COMMANDE'"),
        ),
        standard="carto-liens",
        syntax="jsonpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=_carto_liens,
        store=stores.CartoLinksStore(),
        # La liste (ticket 7f7d3740) : sans elle, `list_documents` tombait en erreur serveur.
        lister=lists.carto_links,
        list_tally=lists.links_tally,
        # Par les bouts d'une relation et par contrat (ticket 2c2e642c).
        list_filters=(
            lists.LINKS_SOURCE,
            lists.LINKS_CIBLE,
            lists.LINKS_CONTRAT,
            lists.LINKS_RESUME,
        ),
        # Lier, c'est modifier ce que montre l'objet : le droit « modifier » sur son type,
        # quel que soit le geste sur le fichier des liens.
        kind_of=_carto_objet_kind,
        kind_actions=_AS_UPDATE,
        view_refusal=_carto_objet_view,
    ),
    DocumentType(
        name="carto_modele",
        # `carto` : les contrôles du modèle dans la publication (ticket 8b97e443).
        validation=(_READABLE, _CARTO, _REFERENCES),
        # Les tags (ticket ee5256c9) : dits ici pour que l'agent sache qu'il peut les écrire.
        description=(
            "A model of the map: the objects it keeps and its views. Optional `tags`: governed "
            "tags from the Governance vocabulary; omitted on write, the stored ones are kept."
        ),
        label="modèle de cartographie",
        identity=(IdentityField("slug", "Slug of the model.", _SLUG),),
        standard="carto-modele",
        syntax="jsonpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=_diagram_file("carto_modele", diagram_path),
        kind_of=_fixed_kind(diagram_kind(ARCHIMATE)),
        store=stores.CartoModelStore(),
        lister=lists.carto_models,
        index_lister=lists.carto_models_indexed,
        index_types=("carto_type", "carto_objet"),
        index_facts=(f"{MODELS_DIR}/", f"{RULES_DIR}/"),
        list_filters=(lists.CONTAINS,),
        identity_paths=("$.id",),
    ),
    DocumentType(
        name="carto_graphique",
        validation=(_READABLE, _CARTO),
        description="The drawing of a model: positions and sizes per view.",
        label="graphique d'un modèle",
        identity=(IdentityField("slug", "Slug of the model.", _SLUG),),
        standard="carto-graphique",
        syntax="jsonpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=_diagram_file("carto_graphique", graphic_path),
        # Le dessin fait partie du modèle : l'écrire, c'est modifier le modèle.
        kind_of=_fixed_kind(diagram_kind(ARCHIMATE)),
        kind_actions=_AS_UPDATE,
        store=stores.CartoGraphicStore(),
        lister=lists.carto_graphics,
        index_lister=lists.carto_graphics_indexed,
        index_facts=f"{MODELS_DIR}/",
    ),
    DocumentType(
        name="carto_regles",
        validation=(_READABLE, _CARTO),
        description="A rules file: how the types of the space translate to ArchiMate.",
        label="règles de cartographie",
        identity=(IdentityField("slug", "Slug of the rules file.", f"{_SLUG}, e.g. 'standard'"),),
        standard="carto-regles",
        syntax="jsonpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=_diagram_file("carto_regles", rules_path),
        store=stores.CartoRulesStore(),
        lister=lists.carto_rules,
        index_lister=lists.carto_rules_indexed,
        index_facts=f"{RULES_DIR}/",
    ),
    DocumentType(
        name="processus",
        validation=(_CARTO, _REFERENCES),
        description=(
            "A BPMN 2.0 process (XML, diagram included) detailing a business process of the map. "
            # Les tags (ticket 7658c23f) : dits ici pour que l'agent sache qu'il peut les écrire.
            "Optional governed tags (Governance vocabulary): <urban:tags><urban:tag>…</urban:tag>"
            "</urban:tags> in the extensionElements of the first bpmn:process; omitted on "
            "write, the stored ones are kept; an empty <urban:tags/> removes them."
        ),
        label="processus BPMN",
        identity=(
            IdentityField(
                "key", "Key of the BPMN process.", f"{_KEY}, e.g. 'PRC-PRISE-COMMANDE-DETAIL'"
            ),
        ),
        standard="bpmn",
        syntax="xpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=_processus,
        kind_of=_fixed_kind(diagram_kind(BPMN)),
        store=stores.ProcessStore(),
        lister=lists.processes,
        index_lister=lists.processes_indexed,
        index_facts=f"{PROCESSES_DIR}/",
        list_filters=(lists.DETAIL_OF,),
    ),
    DocumentType(
        name="decision",
        validation=(_CARTO, _REFERENCES),
        description=(
            "A DMN decision (XML, DMNDI diagram included) detailing an object of the map whose "
            "type is detailed in DMN. "
            # Les tags (ticket 7658c23f), comme pour un processus.
            "Optional governed tags (Governance vocabulary): <urban:tags><urban:tag>…</urban:tag>"
            "</urban:tags> in the extensionElements of dmn:definitions; omitted on write, the "
            "stored ones are kept; an empty <urban:tags/> removes them."
        ),
        label="décision DMN",
        identity=(IdentityField("key", "Key of the DMN decision.", f"{_KEY}, e.g. 'DMN-REMISE'"),),
        standard="dmn",
        syntax="xpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=_decision,
        kind_of=_fixed_kind(diagram_kind(DMN)),
        store=stores.DecisionStore(),
        lister=lists.decisions,
        index_lister=lists.decisions_indexed,
        index_facts=f"{DECISIONS_DIR}/",
        list_filters=(lists.DECISION_DETAIL_OF,),
    ),
    DocumentType(
        name="sequence",
        # Pas de `references` (ticket b81d7bf6) : l'annexe cite ses objets dans l'index, mais
        # la règle « carto » les contrôle déjà avec le diagramme (entrée orpheline, clé
        # seule retrouvée) ; une référence cassée n'est pas signalée deux fois.
        validation=(_CARTO,),
        description=(
            "A sequence diagram: pure Mermaid (sequenceDiagram) and its annex (description, "
            "governed `tags`, links to the map), detailing an object of the map whose type is "
            "detailed by sequences. Tags come from the Governance vocabulary; omitted from the "
            "annex on write, the stored ones are kept."
        ),
        label="diagramme de séquence",
        identity=(
            IdentityField("key", "Key of the sequence diagram.", f"{_KEY}, e.g. 'SEQ-COMMANDE'"),
        ),
        standard="sequence",
        syntax="jsonpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=_sequence,
        kind_of=_fixed_kind(diagram_kind(SEQUENCE)),
        store=stores.SequenceStore(),
        lister=lists.sequences,
        index_lister=lists.sequences_indexed,
        # Le filtre `detail_of` retrouve l'objet détaillé dans la cartographie de l'index.
        index_types=("carto_type", "carto_objet"),
        index_facts=f"{SEQUENCES_DIR}/",
        list_filters=(lists.SEQUENCE_DETAIL_OF,),
    ),
    # Icônes et écart des séquences (feature b5d89076, epic 35d47731) : listés sur les
    # fichiers (le SVG n'a pas de faits dans l'index, et le catalogue se lit en entier) ; la
    # règle « carto » signale une icône citée absente, un SVG refusé, un écart invalide.
    DocumentType(
        name="icone_sequence",
        validation=(_CARTO,),
        description=(
            "An icon drawn above sequence participants (SVG, as text). The catalog is Ossie's "
            "base set plus the space's SVGs; a space icon named like an Ossie icon replaces it. "
            "Ossie's icons are read, not written: writing under one of their names creates "
            "the space's icon that replaces it; deleting it brings Ossie's back."
        ),
        label="icône de séquence",
        identity=(
            IdentityField(
                "name", "Name of the icon.", "lowercase letters, digits and dashes, e.g. 'caisse'"
            ),
        ),
        standard="icone-sequence",
        syntax="xpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=_sequence_icon,
        store=stores.SequenceIconStore(),
        lister=lists.sequence_icons,
    ),
    DocumentType(
        name="reglage_sequences",
        validation=(_CARTO,),
        description=(
            "The space's sequence settings: participant_gap, the space between two "
            "participants (whole number of pixels, 0 to 400; 42 when absent). A sequence "
            "may set its own participant_gap at the root of its annex, which wins."
        ),
        label="réglage des séquences",
        identity=(),
        standard="reglage-sequences",
        syntax="jsonpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=_sequence_settings,
        store=stores.SequenceSettingsStore(),
        lister=lists.sequence_settings,
    ),
    # Les fiches des producteurs de contenu (epic bc81f597, ticket 47a22a91) : produites à la
    # publication d'après le gabarit du type, lues et listées par les primitives communes.
    DocumentType(
        name=fiche_documents.DOCUMENT_TYPE,
        validation=(_PRODUCED_READABLE,),
        description=(
            "The Markdown sheet produced for an object of the map and a template (gabarit) of "
            "its type, in the generated folder of the map (describe_standard): the name, "
            "documentation and properties of the object, then the objects related to it, each "
            "cited by its name with a link and the filled properties of the relationship that "
            "the template keeps. Content: the header of the sheet (type, cle, "
            "gabarit) and its body (markdown). Read-only: produced by the publication, from "
            "the templates of the type."
        ),
        label=fiche_documents.LABEL,
        identity=(
            IdentityField("type", "Slug of the type of the object.", f"{_SLUG}"),
            IdentityField("key", "Functional key of the object.", f"{_KEY}, e.g. 'APP-CAISSE'"),
            IdentityField(
                "gabarit",
                "Name of the template of the type that produced the sheet.",
                f"{_SLUG}, no dot, e.g. 'indexation'",
            ),
        ),
        standard=fiche_documents.STANDARD,
        syntax="jsonpath",
        capability="cartographie:write",
        read_capability="cartographie:read",
        locator=fiche_documents.locate,
        store=fiche_documents.FicheStore(),
        index_lister=fiche_documents.fiches_indexed,
        index_types=(fiche_documents.DOCUMENT_TYPE,),
        writable=False,
        produced_by=fiche_documents.PRODUCED_BY,
        read_only_reason=fiche_documents.READ_ONLY_REASON,
        # Lire la fiche d'un objet, c'est lire l'objet : même refus que sa fiche à l'écran.
        view_refusal=_carto_objet_view,
    ),
    DocumentType(
        name="referentiel_modele",
        validation=(_READABLE, _REFERENTIEL),
        description="The model (JSON Schema) of a reference list.",
        label="modèle de référentiel",
        identity=(IdentityField("referentiel", "Slug of the reference list.", _SLUG),),
        standard="referentiel-modele",
        syntax="jsonpath",
        capability="referentiels:write",
        read_capability="referentiels:read",
        locator=_referentiel_modele,
        store=stores.ReferentielModelStore(),
        lister=lists.referentiel_models,
        index_lister=lists.referentiel_models_indexed,
        index_facts=f"{REFERENTIELS_DIR}/",
    ),
    DocumentType(
        name="referentiel_valeur",
        validation=(_READABLE, _REFERENTIEL),
        description=(
            "One value of a reference list, designated by its key (never the whole values file)."
        ),
        label="valeur de référentiel",
        identity=(
            IdentityField("referentiel", "Slug of the reference list.", _SLUG),
            IdentityField(
                "key",
                "Key of the value, as the model defines it.",
                "the value of the key field, or {field: value} for a composite key",
            ),
        ),
        standard="referentiel-valeur",
        syntax="jsonpath",
        capability="referentiels:write",
        read_capability="referentiels:read",
        locator=_referentiel_valeur,
        store=stores.ReferentielValueStore(),
        lister=lists.referentiel_values,
        index_lister=lists.referentiel_values_indexed,
        index_facts=f"{REFERENTIELS_DIR}/",
        list_filters=(lists.EQUALS,),
        typed_by="referentiel",
        schema_document_type="referentiel_modele",
    ),
    DocumentType(
        name="tag",
        validation=(_READABLE, _GOVERNANCE),
        description="A governance tag (hierarchy by '/').",
        label="tag",
        identity=(IdentityField("id", "Id of the tag.", "segments [a-z0-9_-] joined by '/'"),),
        standard="tag",
        syntax="jsonpath",
        capability="governance:write",
        read_capability="governance:read",
        locator=_governance("tag", tag_path, "pii/email"),
        store=stores.TagStore(),
        lister=lists.tags,
        index_lister=lists.tags_indexed,
        index_facts=f"{GOVERNANCE_DIR}/",
        identity_paths=("$.id",),
    ),
    DocumentType(
        name="classification",
        validation=(_READABLE, _GOVERNANCE),
        description="A classification scheme with its ordered levels.",
        label="classification",
        identity=(IdentityField("id", "Id of the classification.", "a safe name"),),
        standard="classification",
        syntax="jsonpath",
        capability="governance:write",
        read_capability="governance:read",
        locator=_governance("classification", scheme_path, "confidentialite"),
        store=stores.ClassificationStore(),
        lister=lists.classifications,
        index_lister=lists.classifications_indexed,
        index_facts=f"{GOVERNANCE_DIR}/",
        identity_paths=("$.id",),
    ),
    DocumentType(
        name="certification",
        validation=(_READABLE, _GOVERNANCE),
        description="A certification that can be granted to assets.",
        label="certification",
        identity=(IdentityField("slug", "Slug of the certification.", f"{_SLUG}, e.g. 'or'"),),
        standard="certification",
        syntax="jsonpath",
        capability="governance:write",
        read_capability="governance:read",
        locator=_certification,
        store=stores.CertificationStore(),
        lister=lists.certifications,
        index_lister=lists.certifications_indexed,
        index_facts=f"{GOVERNANCE_DIR}/",
        identity_paths=("$.slug", "$.id"),
    ),
)

# --- Les règles (ticket 71347227) -----------------------------------------------------------


def _rule(doc_type: str, service: Any, builtin_ids: Callable[[], set[str]]) -> Locator:
    """Une règle de tags ou de classification, par son identifiant : son fichier, ou,
    pour une règle native (fournie par Ossie), le fichier d'état des natives."""

    def locate(root: Path | None, identity: Mapping[str, Any]) -> Location:
        rule_id = identity["id"]
        if not isinstance(rule_id, str) or not service.is_valid_rule_id(rule_id):
            raise _bad(doc_type, "id", rule_id, "minuscules, chiffres, « _ » et « - »")
        if rule_id in builtin_ids():
            return Location(doc_type, {"id": rule_id}, service.BUILTIN_STATE_FILE)
        return Location(doc_type, {"id": rule_id}, service.rule_path(rule_id))

    return locate


def _tri_rules(root: Path | None, identity: Mapping[str, Any]) -> Location:
    source = identity["source"]
    if not isinstance(source, str) or not is_valid_source_slug(source):
        raise _bad(
            "regles_tri",
            "source",
            source,
            "le slug d'une source (list_documents, type de document « source »)",
        )
    return Location(
        "regles_tri", {"source": source}, f"{source_rel_dir(source)}/{MANIFEST_FILENAME}"
    )


def _tag_rule_ids() -> set[str]:
    return {r.id for r in builtin_rules()}


def _classification_rule_ids() -> set[str]:
    return {r.id for r in builtin_classification_rules()}


_RULE_ID = IdentityField(
    "id", "Id of the rule.", "lowercase letters, digits, '_' and '-'; 'ossie-…' for native rules"
)
DOCUMENT_TYPES = (
    *DOCUMENT_TYPES,
    DocumentType(
        name="regle_tag",
        validation=(_READABLE, _GOVERNANCE),
        description=(
            "A tag rule: puts governed tags on raw objects from what the code says of them. "
            "Native rules (provided by Ossie) are listed too: only 'enabled' changes."
        ),
        label="règle de tags",
        identity=(_RULE_ID,),
        standard="regle-tag",
        syntax="jsonpath",
        capability="governance:write",
        read_capability="governance:read",
        locator=_rule("regle_tag", tag_rule_service, _tag_rule_ids),
        store=stores.TagRuleStore(),
        lister=lists.tag_rule_items,
        index_lister=lists.tag_rule_items_indexed,
        index_facts=f"{GOVERNANCE_DIR}/",
        identity_paths=("$.id",),
    ),
    DocumentType(
        name="regle_classification",
        validation=(_READABLE, _GOVERNANCE),
        description=(
            "A classification rule: gives a classification level to fields or objects. "
            "Native rules (provided by Ossie) are listed too: only 'enabled' changes."
        ),
        label="règle de classification",
        identity=(_RULE_ID,),
        standard="regle-classification",
        syntax="jsonpath",
        capability="governance:write",
        read_capability="governance:read",
        locator=_rule(
            "regle_classification", classification_rule_service, _classification_rule_ids
        ),
        store=stores.ClassificationRuleStore(),
        lister=lists.classification_rule_items,
        index_lister=lists.classification_rule_items_indexed,
        index_facts=f"{GOVERNANCE_DIR}/",
        identity_paths=("$.id",),
    ),
    DocumentType(
        name="regles_tri",
        validation=(_READABLE, _MANIFEST),
        description=(
            "The sorting rules of a source (they set noise aside in the curation): the "
            "whole list, in the source's manifest. Nothing else of the manifest is touched."
        ),
        label="règles de tri",
        identity=(IdentityField("source", _SOURCE_SLUG, _SLUG),),
        standard="regles-tri",
        syntax="jsonpath",
        capability="curation:rules",
        read_capability="curation:rules",
        locator=_tri_rules,
        kind_of=_fixed_kind(ASSET),
        kind_actions=_AS_RULES,
        store=stores.TriRulesStore(),
        lister=lists.tri_rules,
        index_lister=lists.tri_rules_indexed,
        index_facts=f"{SOURCES_DIR}/",
    ),
    DocumentType(
        name="profil_relation",
        validation=(_READABLE,),
        description=(
            "A relation profile: naming conventions that give the virtual relations of SQL "
            "sources without declared foreign keys (e.g. CUSTOMER_HK points to "
            "CUSTOMER_HUB.CUSTOMER_HK). The profile provided by Ossie ('Data Vault 2.0') is "
            "listed too: writing its id customizes it, deleting the customization restores it."
        ),
        label="profil de relations",
        identity=(
            IdentityField(
                "id", "Id of the profile.", "lowercase letters, digits, '_' and '-'; e.g. 'etoile'"
            ),
        ),
        standard="profil-relation",
        syntax="jsonpath",
        capability="governance:write",
        read_capability="governance:read",
        locator=_relation_profile,
        store=stores.RelationProfileStore(),
        lister=lists.relation_profile_items,
        index_lister=lists.relation_profile_items_indexed,
        index_facts=f"{GOVERNANCE_DIR}/",
        identity_paths=("$.id",),
    ),
)

# --- Le modèle sémantique Ossie (ticket b4aeae83) -------------------------------------------

_DOMAIN_FIELD = IdentityField(
    "domain", "Name of the domain (list_documents, document type 'domaine').", _SLUG
)
_MEMBER_NAME = IdentityField("name", "Name, unique in its domain.", "e.g. 'client'")
DOCUMENT_TYPES = (
    *DOCUMENT_TYPES,
    DocumentType(
        name="domaine",
        validation=(_READABLE, _DOMAIN),
        description=(
            "A domain: an Ossie semantic model (its datasets, relationships and references "
            "are document types of their own). Its label and description."
        ),
        label="domaine",
        identity=(IdentityField("name", "Name of the domain.", f"{_SLUG}, e.g. 'ventes'"),),
        standard="domaine",
        syntax="jsonpath",
        capability="curation:write",
        read_capability="curation:read",
        locator=domains.locate_domain,
        kind_of=_fixed_kind(DOMAIN),
        store=domains.DomainStore(),
        lister=domains.domain_items,
        index_lister=domains.domain_items_indexed,
        index_facts=f"{DOMAINS_DIR}/",
        identity_paths=("$.name",),
        content_schema=domains.domain_schema,
    ),
    DocumentType(
        name="dataset",
        validation=(
            _READABLE,
            _DOMAIN,
            RuleDeclaration("dataset_description", "document"),
            _REFERENCES,
        ),
        description=(
            "A dataset of a domain: its Ossie 0.1.1 part (as the Ossie document writes it) "
            "and its extension part. Ossie stores it in the right file. The name is its "
            "identity: a write never renames a dataset (another name is another dataset, and "
            "its links are not carried over). Renaming, links following, is done from the "
            "domain screen."
        ),
        label="dataset",
        identity=(_DOMAIN_FIELD, _MEMBER_NAME),
        standard="dataset",
        syntax="jsonpath",
        capability="curation:write",
        read_capability="curation:read",
        locator=domains.locate_dataset,
        kind_of=_fixed_kind(DATASET),
        store=domains.DatasetStore(),
        lister=domains.dataset_items,
        index_lister=domains.dataset_items_indexed,
        index_facts=f"{DOMAINS_DIR}/",
        content_schema=domains.dataset_schema,
    ),
    DocumentType(
        name="relation_dataset",
        validation=(_READABLE, _DOMAIN, _REFERENCES),
        description=(
            "An Ossie relationship (foreign key) between two datasets of a domain, "
            "consultable both or virtual both."
        ),
        label="relation de datasets",
        identity=(_DOMAIN_FIELD, _MEMBER_NAME),
        standard="relation-dataset",
        syntax="jsonpath",
        capability="curation:write",
        read_capability="curation:read",
        locator=domains.locate_relation,
        kind_of=_fixed_kind(DOMAIN),
        kind_actions=_AS_UPDATE,
        store=domains.RelationStore(),
        lister=domains.relation_items,
        index_lister=domains.relation_items_indexed,
        index_facts=f"{DOMAINS_DIR}/",
        identity_paths=("$.name",),
        content_schema=domains.relation_schema,
    ),
    DocumentType(
        name="reference_dataset",
        validation=(_READABLE, _DOMAIN, _REFERENCES),
        description=(
            "An object link between two datasets without key columns (a property pointing "
            "to another object): an extension, Ossie 0.1.1 cannot express it."
        ),
        label="référence de datasets",
        identity=(_DOMAIN_FIELD, _MEMBER_NAME),
        standard="reference-dataset",
        syntax="jsonpath",
        capability="curation:write",
        read_capability="curation:read",
        locator=domains.locate_reference,
        kind_of=_fixed_kind(DOMAIN),
        kind_actions=_AS_UPDATE,
        store=domains.ReferenceStore(),
        lister=domains.reference_items,
        index_lister=domains.reference_items_indexed,
        index_facts=f"{DOMAINS_DIR}/",
        identity_paths=("$.name",),
        content_schema=domains.reference_schema,
    ),
    DocumentType(
        name="metrique_dataset",
        validation=(_READABLE, _DOMAIN, _REFERENCES),
        description=(
            "A model metric of a domain (Ossie SemanticModel.metrics: name, SQL expression, "
            "description); the datasets it is computed on and its type are an extension."
        ),
        label="métrique de modèle",
        identity=(_DOMAIN_FIELD, _MEMBER_NAME),
        standard="metrique-dataset",
        syntax="jsonpath",
        capability="curation:write",
        read_capability="curation:read",
        locator=domains.locate_metric,
        kind_of=_fixed_kind(DOMAIN),
        kind_actions=_AS_UPDATE,
        store=domains.MetricStore(),
        lister=domains.metric_items,
        index_lister=domains.metric_items_indexed,
        index_facts=f"{DOMAINS_DIR}/",
        identity_paths=("$.ossie.name",),
        content_schema=domains.metric_schema,
    ),
)

# Les sources et leurs schémas, en lecture seule (tickets 56f3784a et 88fd2cc5).
_SOURCE_FIELD = IdentityField("source", _SOURCE_SLUG, _SLUG)
_SCHEMA_NAME = IdentityField(
    "name", "Name of the schema file, as list_documents gives it.", "the listed file name"
)
_SOURCE_ACTIONS = ("declare_source", "update_source", "delete_source")
DOCUMENT_TYPES = (
    *DOCUMENT_TYPES,
    DocumentType(
        name="source",
        validation=(_READABLE, _MANIFEST),
        description=(
            "A data source declared in the space: its manifest (label, type, connection name, "
            "parameters, relation profiles, sorting rules). Read-only: produced by "
            "declare_source, update_source and delete_source; the sorting rules are the "
            "document type 'regles_tri'. In list_documents, a readable source also carries "
            "'connection_problem': 'source_connection_not_in_space' when its connection is "
            "neither a connection of this space nor a personal connection declared in this "
            "space, for its type (another space's, another engine's, or unknown); "
            "'source_connection_print_mismatch' when it cites a personal connection and its "
            "access parameters were not saved through Ossie by the connection owner or an "
            "administrator (saving the source with update_source validates them); "
            "'source_connection_owner_lost_rights' when the owner of the personal connection "
            "can no longer declare sources in the space; null otherwise. The source cannot "
            "be collected while a problem is reported."
        ),
        label="source",
        identity=(_SOURCE_FIELD,),
        standard="source",
        syntax="jsonpath",
        capability="sources:declare",
        read_capability="sources:read",
        locator=_source,
        store=stores.ReadOnlyStore("source", _SOURCE_ACTIONS),
        lister=lists.sources,
        index_lister=lists.sources_indexed,
        index_facts=f"{SOURCES_DIR}/",
        list_filters=(lists.SOURCE_TYPE,),
        # La connexion hors de l'espace, signalée comme à l'écran (ticket 1744d1c0).
        list_complement=lists.SOURCES_COMPLEMENT,
        writable=False,
        produced_by=_SOURCE_ACTIONS,
    ),
    # L'espace Contrats (tickets e3ea0336, 118300dc) : Gael, « les MCP restent, juste ça
    # bouge l'endroit où ça les stocke ». Même validateur que l'écran (`contrats.format`).
    DocumentType(
        name="contrat",
        validation=(_READABLE,),
        description=(
            "A contract of the Contracts space (an API and its versions, one format: openapi, "
            "graphql, wsdl or avro — or a files contract, format 'fichiers', written in Ossie "
            "with write_files_contract — or a messages contract (MOM: Kafka, RabbitMQ, MQTT, "
            "other), format 'messages', written with write_messages_contract), filed in a "
            "domain: 'domaine' (a free label, slugified; required when creating; another "
            "domain on update moves the contract, its files "
            "are renamed). Its manifest — name, format, versions (deposited file, or a "
            "contract found in a Git source: 'source' + 'chemin', nothing is copied) and the "
            "list of its documents (key, subject, optional version; written here, or a "
            "collected markdown: 'source' + 'chemin'), and its additional schemas ('schemas': "
            "key, name, operation, format, optional recognition text, versions). A deposited "
            "version may keep the 'url' it was read from ('recupere_le': date). A version may "
            "carry a view ('vue': key of a view declared in the Settings for the contract's "
            "format, e.g. seen behind an API gateway); 'version' + 'vue' is unique, so '1.0' "
            "and '1.0' with a view coexist, and the version is then designated '1.0@<vue>'. A "
            "version rewritten without 'vue' keeps its current one. A file is "
            "deposited with the document type 'contrat_version' or deposit_contract (by URL: "
            "deposit_contract_from_url); a document is written with 'contrat_document'; a "
            "schema version with 'contrat_schema_version'."
        ),
        label="contrat",
        identity=(IdentityField("key", "Key of the contract.", f"{_KEY}, e.g. 'CTR-COMMANDES'"),),
        identity_paths=("$.cle",),
        frozen=("$.format",),
        standard="contrat",
        syntax="jsonpath",
        capability="contrats:write",
        read_capability="contrats:read",
        locator=contrat_documents.locate_contrat,
        store=contrat_documents.ContratStore(),
        lister=contrat_documents.contrats,
        # La recherche passe par l'index (ticket 050b96ea) : nom, sujets et texte des
        # documents rédigés ; un contrat déposé n'est pas collecté dans raw.
        index_lister=contrat_documents.contrats_indexed,
        index_facts=f"{CONTRATS_DIR}/",
        list_filters=(
            contrat_documents.FORMAT,
            contrat_documents.PROPRIETAIRE,
            contrat_documents.SANS_PROPRIETAIRE,
        ),
    ),
    DocumentType(
        name="contrat_version",
        validation=(_READABLE,),
        description=(
            "A version of a contract: the file as it is (deposited in the contract, or the copy "
            "the collection keeps in raw for a version exposed from a Git source). Writing "
            "deposits a file in the contract's format (same analysis and refusals as the "
            "screen; nothing is written to raw); a version exposed from raw is not replaced. "
            "Deleting removes the version (raw is untouched). A version of a files contract "
            "(format 'fichiers') reads structured — parties, files with their columns, "
            "controlling column and rules, value lists — in the shape write_files_contract "
            "writes; it is written with that action, not here. Likewise a version of a "
            "messages contract (format 'messages') reads structured — technology, channels "
            "with their envelope and messages, each payload schema as text — in the shape "
            "write_messages_contract writes."
        ),
        label="version de contrat",
        identity=(
            IdentityField("key", "Key of the contract.", f"{_KEY}, e.g. 'CTR-COMMANDES'"),
            IdentityField(
                "version",
                "Version name, followed by '@<view>' for a version that has a view.",
                "lowercase, digits, dots, hyphens: 'v1', '1.0@gateway'",
            ),
        ),
        standard="contrat",
        syntax="jsonpath",
        capability="contrats:write",
        read_capability="contrats:read",
        locator=contrat_documents.locate_version,
        store=contrat_documents.ContratVersionStore(),
        lister=contrat_documents.contrat_versions,
    ),
    DocumentType(
        name="contrat_document",
        validation=(_READABLE,),
        description=(
            "A document of a contract (markdown). A written document must first be listed in "
            "the contract's manifest (document type 'contrat'); a document marked from raw is "
            "read here but not written."
        ),
        label="document de contrat",
        identity=(
            IdentityField("key", "Key of the contract.", f"{_KEY}, e.g. 'CTR-COMMANDES'"),
            IdentityField("document", "Key of the document.", "lowercase, digits, hyphens"),
        ),
        standard="contrat",
        syntax="jsonpath",
        capability="contrats:write",
        read_capability="contrats:read",
        locator=contrat_documents.locate_document,
        store=contrat_documents.ContratDocumentStore(),
        lister=contrat_documents.contrat_documents,
        # Par l'index aussi (ticket 050b96ea) ; les sources pour leur manifeste (la source
        # d'un document marqué depuis raw est déclarée). La copie elle-même, sa présence et
        # sa version, se lisent en base dans la portée raw des primitives (ticket fe9b62bd) :
        # la liste n'a pas besoin de `index_raw`.
        index_lister=contrat_documents.contrat_documents_indexed,
        index_facts=(f"{CONTRATS_DIR}/", f"{SOURCES_DIR}/"),
    ),
    # Schémas complémentaires d'une opération (ticket 61508122) : le schéma se déclare dans
    # le manifeste (`contrat`), ses fichiers s'écrivent ici, même validateur que l'écran.
    DocumentType(
        name="contrat_schema_version",
        validation=(_READABLE,),
        description=(
            "A version of an additional schema of a contract operation (the schema is declared "
            "in the contract's manifest, 'schemas'): the file as it is. Writing deposits a file "
            "in the schema's format (JSON Schema is checked against its meta-schema; other "
            "formats are not analysed); deleting removes the version. By URL: "
            "deposit_contract_from_url with 'schema'."
        ),
        label="version de schéma complémentaire",
        identity=(
            IdentityField("key", "Key of the contract.", f"{_KEY}, e.g. 'CTR-COMMANDES'"),
            IdentityField("schema", "Key of the schema.", "lowercase, digits, hyphens"),
            IdentityField("version", "Version name.", "lowercase, digits, dots, hyphens: '1.0'"),
        ),
        standard="contrat",
        syntax="jsonpath",
        capability="contrats:write",
        read_capability="contrats:read",
        locator=contrat_schemas.locate_schema_version,
        store=contrat_schemas.ContratSchemaVersionStore(),
        lister=contrat_schemas.contrat_schema_versions,
    ),
    # L'espace Documentation (ticket e00feca5) : Gael, les trois natures sont exposées, une
    # copie de raw reste en lecture seule pour un agent comme pour un humain. Même
    # validateur que l'écran (`documentation.format`).
    DocumentType(
        name="documentation",
        # Pas de `references` : un document ne cite aucune identité de la vue. L'original
        # d'une copie de raw vit en base : la règle « documentation » le vérifie.
        validation=(_READABLE, _DOCUMENTATION),
        description=(
            "A document of the Documentation space, designated by its path in the tree. Three "
            "natures, given by the content: 'local' (a Markdown written here), 'link' (an "
            "external link: title and URL) and 'raw_copy' (the copy of a Markdown collected "
            "from a source, with its link to the original and the state of that original). An "
            "agent creates and modifies 'local' and 'link' documents; a 'raw_copy' is "
            "read-only (it is created and refreshed from the screen) and can only be deleted. "
            "The list gives each document's directory and the display names of the "
            "directories leading to it."
        ),
        label="document de l'espace Documentation",
        identity=(
            IdentityField(
                "path",
                "Path of the document in the tree of the Documentation space, without extension.",
                "slugs (lowercase, digits, hyphens) separated by '/': 'architecture/guide'",
            ),
        ),
        # La nature d'un document ne change pas : le supprimer et le recréer.
        frozen=("$.nature",),
        standard=documentation_documents.STANDARD,
        syntax="jsonpath",
        capability="documentation:write",
        read_capability="documentation:read",
        locator=documentation_documents.locate,
        store=documentation_documents.DocumentationStore(),
        lister=documentation_documents.documents,
        # Par l'index aussi : l'arborescence se reconstruit des faits de chaque fichier
        # (`documentation/indexed.py`), sans parcourir le dépôt.
        index_lister=documentation_documents.documents_indexed,
        index_facts=f"{DOCUMENTATION_DIR}/",
        list_filters=(documentation_documents.NATURE, documentation_documents.DIRECTORY),
    ),
    # Les thèmes (ticket 12843b76) : Gael, lecture et écriture comme pour les autres genres ;
    # retirer une référence ne supprime jamais l'original. Même validateur que l'écran
    # (`themes.format`).
    DocumentType(
        name="theme",
        # Pas de `references` : le manifeste cite ses éléments dans l'index (le supprimer
        # ailleurs fait revalider le thème), mais c'est la règle « themes » qui signale une
        # référence cassée, en avertissement — elle ne l'est pas deux fois.
        validation=(_READABLE, _THEMES),
        description=(
            "A theme: a thematic folder of shortcuts to elements that live at their usual "
            "place. Its content is its label, its description and its references; a reference "
            "{type, id} designates an object or relationship of the map (carto_objet), a model "
            "(carto_modele), a sequence diagram (sequence), a BPMN process (processus), a DMN "
            "decision (decision) or a document of the Documentation space (documentation) by "
            "its document type and its identity. Adding a reference needs an element that "
            "exists; removing a reference removes the link only, never the element. A "
            "reference whose element no longer exists is returned with 'broken: true'. The "
            "documents of its own are written with the document type 'theme_document'."
        ),
        label="thème",
        identity=(
            IdentityField(
                "slug",
                "Slug of the theme (the name of its folder; it never changes).",
                "lowercase, digits, hyphens: 'atelier-facturation'",
            ),
        ),
        standard=theme_documents.STANDARD,
        syntax="jsonpath",
        capability="themes:write",
        read_capability="themes:read",
        locator=theme_documents.locate_theme,
        store=theme_documents.ThemeStore(),
        lister=theme_documents.themes,
        # Par l'index aussi : les thèmes se reconstruisent des faits de chaque fichier
        # (`themes/indexed.py`), sans parcourir le dépôt.
        index_lister=theme_documents.themes_indexed,
        index_facts=f"{THEMES_DIR}/",
        list_filters=(theme_documents.CONTAINS,),
    ),
    DocumentType(
        name="theme_document",
        validation=(_READABLE, _THEMES),
        description=(
            "A document local to a theme: a Markdown kept in the folder of the theme (it is "
            "not shown in the Documentation space and it is deleted with the theme). Content: "
            "{title, markdown}; the title is the first level-1 heading of the Markdown. The "
            "theme must exist (document type 'theme')."
        ),
        label="document local à un thème",
        identity=(
            IdentityField("theme", "Slug of the theme.", "lowercase, digits, hyphens"),
            IdentityField(
                "document",
                "Slug of the document in the theme.",
                "lowercase, digits, hyphens: 'compte-rendu'",
            ),
        ),
        standard=theme_documents.STANDARD,
        syntax="jsonpath",
        capability="themes:write",
        read_capability="themes:read",
        locator=theme_documents.locate_document,
        store=theme_documents.ThemeDocumentStore(),
        lister=theme_documents.theme_documents,
        index_lister=theme_documents.theme_documents_indexed,
        index_facts=f"{THEMES_DIR}/",
    ),
    DocumentType(
        name="schema_raw",
        description=(
            "A raw schema collected from a source (one per object: table, entity, API "
            "schema). Read-only: produced by collect_source."
        ),
        label="schéma raw",
        identity=(_SOURCE_FIELD, _SCHEMA_NAME),
        standard="schema-raw",
        syntax="jsonpath",
        capability="sources:collect",
        read_capability="sources:read",
        locator=_schema_file("schema_raw", RAW_DIR),
        store=stores.ReadOnlyStore("schéma raw", ("collect_source",)),
        index_lister=lists.raw_schemas_indexed,
        index_facts=f"{SOURCES_DIR}/",
        index_raw=True,
        raw_reader=raw_documents.read_raw_file,
        list_filters=(lists.RAW_KIND, lists.RAW_MODULE),
        writable=False,
        produced_by=("collect_source",),
        is_schema=True,
    ),
    DocumentType(
        name="extension_raw",
        description=(
            "The extension of a raw object, written by the parser next to its schema: the "
            "methods of a class, the free functions of a module, their entry points (HTTP "
            "route, background task, message consumer) and their contract status. Same "
            "identity as the raw schema. Read-only: produced by collect_source."
        ),
        label="extension raw",
        identity=(_SOURCE_FIELD, _SCHEMA_NAME),
        standard="extension-raw",
        syntax="jsonpath",
        capability="sources:collect",
        read_capability="sources:read",
        locator=_raw_extension,
        store=stores.ReadOnlyStore("extension raw", ("collect_source",)),
        index_lister=lists.raw_extensions_indexed,
        index_facts=f"{SOURCES_DIR}/",
        index_raw=True,
        raw_reader=raw_documents.read_raw_file,
        list_filters=(lists.RAW_MODULE,),
        writable=False,
        produced_by=("collect_source",),
    ),
    DocumentType(
        name="fichier_source",
        description=(
            "A file of the code of a Git source, read in the copy of the repository that "
            "Ossie downloaded for the collection (never from the forge). Identity: the source "
            "and the path from the root of the repository, exactly the 'file' of "
            "x-ossie-source in a contract rebuilt from the code, or of 'source' in an "
            "extension_raw. read_document gives the text, its encoding, the number of lines "
            "and the commit read; line_start / line_end read a range (lines counted from 1, "
            "as x-ossie-source.line). list_documents needs identity.source and "
            "filters.directory; with filters.text or filters.pattern it searches the code "
            "instead (one source, or every Git source of the space without identity.source; "
            "at most 200 lines found, 'truncated' when more). Files excluded by the "
            "manifest of the source, '.git', binary files and paths through a symbolic "
            "link are refused. Read-only: the code is downloaded by collect_source."
        ),
        label="fichier source",
        identity=(
            _SOURCE_FIELD,
            IdentityField(
                "path",
                "Path of the file from the root of the repository (x-ossie-source.file).",
                "relative path: 'src/orders/service.py'",
            ),
        ),
        standard="fichier-source",
        syntax="jsonpath",
        capability="sources:collect",
        read_capability="sources:read",
        locator=_source_file,
        store=stores.ReadOnlyStore("fichier source", ("collect_source",)),
        list_filters=(
            source_files.DIRECTORY,
            source_files.TEXT,
            source_files.PATTERN,
            source_files.CASE,
        ),
        writable=False,
        produced_by=("collect_source",),
        reads_source_code=True,
    ),
    DocumentType(
        name="point_entree",
        description=(
            "An entry point of the code: an HTTP route (verb and route), a background task or "
            "a message consumer, with the method and the class or module that carries it, its "
            "module and its status against the OpenAPI contract of the source (linked, absent, "
            "not_compared). Read-only: produced by collect_source."
        ),
        label="point d'entrée",
        identity=(
            _SOURCE_FIELD,
            IdentityField(
                "owner",
                "Schema of the class or module that carries it (its schema_raw name).",
                "the listed value",
            ),
            IdentityField(
                "method",
                "Method or function name; '*' when the class itself is the entry point.",
                "the listed value",
            ),
            IdentityField(
                "endpoint",
                "'VERB /route' for an HTTP entry point; 'task' or 'message' otherwise.",
                "the listed value",
            ),
        ),
        standard="point-entree",
        syntax="jsonpath",
        capability="sources:collect",
        read_capability="sources:read",
        locator=_entry_point,
        store=stores.ReadOnlyStore("point d'entrée", ("collect_source",)),
        index_lister=lists.entry_points_indexed,
        index_facts=f"{SOURCES_DIR}/",
        index_raw=True,
        raw_reader=raw_documents.read_entry_point,
        list_filters=(lists.ENTRY_MODULE, lists.ENTRY_CONTRACT, lists.ENTRY_KIND),
        writable=False,
        produced_by=("collect_source",),
    ),
    DocumentType(
        name="vue_module",
        validation=(_RAW_READABLE,),
        description=(
            "The display settings of a module in the Explorer 'Application' view "
            "(its view file under sources/<source>/views/, which keeps only the anchors "
            "chosen by a user): for each link from the module to another module of "
            "the source, the anchors of the connector ('auto' or a side of the box with a "
            "position). read_document gives the effective content: the links of the module "
            "as collected, with the chosen anchors and 'auto' for a link without an entry or "
            "when the file is absent. Read-only: the anchors are chosen in the Explorer, the "
            "links come from collect_source."
        ),
        label="vue de module",
        identity=(
            _SOURCE_FIELD,
            IdentityField(
                "module",
                "Key of the module ('module-…'), or the name of its raw schema "
                "(list_documents(document_type='schema_raw', filters={kind: 'module'})).",
                "the module key",
            ),
        ),
        standard="vue-module",
        syntax="jsonpath",
        capability="sources:collect",
        read_capability="sources:read",
        locator=_module_view,
        store=stores.ModuleViewStore(),
        index_lister=lists.module_views_indexed,
        index_facts=f"{SOURCES_DIR}/",
        index_raw=True,
        raw_reader=raw_documents.read_module_view,
        writable=False,
        produced_by=("collect_source",),
        read_only_reason=stores.MODULE_VIEW_READ_ONLY,
    ),
    DocumentType(
        name="schema_asset",
        validation=(
            _READABLE,
            RuleDeclaration("broken_ref", "cross_file"),
            RuleDeclaration("orphan_asset", "cross_file", "warning"),
            # Classifications invalides, liens de référentiel cassés (ticket 108a4a81).
            RuleDeclaration("asset_checks", "cross_file", "warning"),
        ),
        description=(
            "The schema of an asset retained from a raw object for the semantic layer. "
            "Read-only: produced by retain_asset, enrich_asset and refresh_assets."
        ),
        label="schéma d'asset",
        identity=(_SOURCE_FIELD, _SCHEMA_NAME),
        standard="schema-asset",
        syntax="jsonpath",
        capability="curation:write",
        read_capability="curation:read",
        locator=_schema_file("schema_asset", ASSETS_DIR),
        store=stores.ReadOnlyStore(
            "schéma d'asset", ("retain_asset", "enrich_asset", "refresh_assets")
        ),
        index_lister=lists.asset_schemas_indexed,
        index_facts=f"{SOURCES_DIR}/",
        # Rétention et orphelin d'après raw en base, comme l'écran Curation (ticket
        # 8e38a05e) : un asset est orphelin quand son objet raw n'est plus en base.
        index_raw=True,
        writable=False,
        produced_by=("retain_asset", "enrich_asset", "refresh_assets"),
        is_schema=True,
    ),
)

_BY_NAME = {k.name: k for k in DOCUMENT_TYPES}


def get_document_type(name: str) -> DocumentType:
    """Le type de document de ce nom ; refus nommé s'il n'existe pas."""
    found = _BY_NAME.get(name)
    if found is None:
        # Le nom exact proposé (08/12/2026) : `modele` → `carto_modele`.
        hint, close = did_you_mean(name, _BY_NAME)
        raise DocumentError(
            "document_type_unknown",
            "document_type",
            f"Type de document inconnu « {name} ».{hint} Types possibles : {', '.join(_BY_NAME)}.",
            received=name,
            expected=list(_BY_NAME),
            **({"suggestions": close} if close else {}),
        )
    return found
