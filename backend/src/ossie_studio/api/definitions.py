"""La section « Définitions » : le glossaire métier de l'espace (ticket docflow 2b3be079,
epic « Définitions d'entreprise » b4ec4298).

Gael : « ajouter une section pour gérer les définitions d'entreprise ». Une définition est
une entrée de glossaire (terme, définition en Markdown, synonymes, domaine, responsable),
rangée dans `definitions/<clé>.yaml` (`definitions.format`). Les écritures vont dans le
brouillon de la personne, sur toute branche, et se publient avec le reste ; rien n'est
écrit en base. Capacités : `definitions:read` pour lire, `definitions:write` pour créer,
modifier et supprimer. Les routes servent l'écran comme une clé d'API, sur le modèle de
l'espace Contrats.

Liens (ticket 8b25f7c6) : une définition cite des objets de la cartographie (`objects`,
`type/CLÉ`) ; la fiche d'un objet retrouve les définitions qui le citent par le filtre
`object` de la liste. Les noms des objets ne sont montrés qu'à qui lit la cartographie.

Données (ticket 68678a0d) : des datasets de domaine (`datasets`) et des champs d'assets
(`fields`) ; le domaine et la curation retrouvent les définitions qui les citent par les
filtres `dataset_domain` et `asset_source` + `asset_path`. Leurs libellés ne sont montrés
qu'à qui lit les données (`curation:read`).

Propriétés des types (ticket 0a62d480) : une propriété d'un type de la cartographie renvoie
à une définition par un réglage de son fichier d'extension (`definitions.properties`) ; la
fiche de la définition liste ces propriétés (`properties`), pour qui lit la cartographie.

« Employé dans » (ticket c56a976a) : les objets de la cartographie dont la description, et
les documents rédigés des contrats dont le texte, emploient le terme ou un synonyme
(`/{key}/emplois`, `definitions.mentions`) ; calculé à la lecture depuis l'index des
documents, sans relire `cartographie/` ni `contrats/`, ni rien écrire dans les fichiers.

Langue et pluriels (ticket 071aa423) : chaque définition est rendue avec sa langue (choisie
ou détectée) et ses pluriels calculés (`plurals`), dans la liste comme dans la fiche — la
liste nourrit le surlignage de l'écran, qui repère ces pluriels sans les recalculer.
`/apercu` les calcule pendant la saisie, sans rien écrire.

Cultures (ticket 85b7abe2) : la fiche rend le mot, la définition et l'exemple de la
définition dans d'autres cultures (`cultures`), écrits avec le reste de la définition ; la
recherche `q` les parcourt aussi. La culture du terme (`culture`, à la place de la langue
`fr`/`en`) et celle des synonymes qui en précisent une (`synonym_cultures`) décident des
pluriels ; les termes des cultures et leurs pluriels (`culture_names`) sont repérés dans
les textes comme les autres noms. La définition a aussi son exemple (`example`).

Domaine (ticket 16148981) : un domaine de la cartographie, rangé par son slug ; son libellé
n'est montré qu'à qui lit la cartographie, comme le nom des objets. Une valeur inconnue
(écrite avant ce ticket) est gardée et montrée telle quelle (`definitions.domain`).

Propriétés ajoutées (ticket 9e8b6b9c) : la fiche rend et reçoit les valeurs des propriétés
du modèle des définitions (`added_properties`, modèle servi par `api.definitions_model`) ;
une valeur hors du modèle est refusée comme à la validation avant publication.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import DefinitionsRead, DefinitionsWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.domains import domain_labels
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.definitions.domain import DomainNames, resolve_domain
from ossie_studio.definitions.format import (
    CULTURE_INVALID,
    DEFINITIONS_DIR,
    LANGUAGE_INVALID,
    Culture,
    Definition,
    DefinitionError,
    DefinitionProblem,
    Glossary,
    culture_code,
    definition_path,
    delete_definition,
    fold,
    is_valid_key,
    read_definitions,
    save_definition,
    summary_excerpt,
)
from ossie_studio.definitions.language import definition_culture, detect_language
from ossie_studio.definitions.links import (
    DataReader,
    DatasetRef,
    FieldRef,
    ObjectReader,
    hidden_dataset,
    hidden_entry,
    hidden_field,
)
from ossie_studio.definitions.matching import build_glossary
from ossie_studio.definitions.mentions import document_usages, object_usages
from ossie_studio.definitions.plurals import glossary_culture_names, glossary_plurals
from ossie_studio.definitions.properties import referring_properties
from ossie_studio.deps import ConnDep
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/definitions")

# Une définition se lit en quelques lignes ; au-delà, c'est une erreur.
MAX_TEXT_CHARS = 100_000

# Code d'erreur → statut HTTP (les autres : 422).
_STATUS = {
    "definition_not_found": 404,
    "definition_key_duplicate": 409,
    "definition_term_duplicate": 409,
    "definition_term_is_synonym": 409,
    "definition_synonym_is_term": 409,
    # Lien vers un périmètre que la personne ne lit pas (ticket 518727da).
    "forbidden": 403,
    # Le modèle des définitions ne se lit pas (ticket 9e8b6b9c) : à réparer d'abord.
    "definitions_model_unreadable": 409,
}


class DatasetBody(BaseModel):
    """Un dataset de domaine : le domaine (slug) et le nom du dataset."""

    model_config = ConfigDict(extra="forbid")
    domain: str
    dataset: str


class FieldBody(BaseModel):
    """Un champ d'asset : la source, le fichier de l'asset et le nom de la propriété."""

    model_config = ConfigDict(extra="forbid")
    source: str
    asset: str
    field: str


class CultureBody(BaseModel):
    """La définition dans une autre culture (ticket 85b7abe2) : le code BCP 47 (`en-GB`),
    le mot, sa définition (Markdown) et un exemple."""

    model_config = ConfigDict(extra="forbid")
    culture: str
    term: str
    text: str = Field(default="", max_length=MAX_TEXT_CHARS)
    example: str = Field(default="", max_length=MAX_TEXT_CHARS)


class DefinitionFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    term: str
    text: str = Field(default="", max_length=MAX_TEXT_CHARS)
    synonyms: list[str] = Field(default_factory=list)
    domain: str = ""
    owner: str = ""
    # Objets de la cartographie concernés, `type/CLÉ` (ticket 8b25f7c6).
    objects: list[str] = Field(default_factory=list)
    # Datasets de domaine et champs d'assets (ticket 68678a0d).
    datasets: list[DatasetBody] = Field(default_factory=list)
    fields: list[FieldBody] = Field(default_factory=list)
    # Ticket 85b7abe2 : la culture du terme (code BCP 47, à la place de la langue du
    # ticket 071aa423) ; absente ou vide, la langue détectée s'applique et rien ne s'écrit.
    # Comme les autres champs, l'omettre à la modification retire une culture déjà
    # choisie (le corps remplace la définition).
    culture: str | None = None
    # La culture des synonymes qui en précisent une, par synonyme ; celle du terme est
    # ignorée (le synonyme la suit).
    synonym_cultures: dict[str, str] = Field(default_factory=dict)
    # Strict : « non » ou 0 ne valent pas faux, refusés (422) plutôt que devinés.
    plurals_enabled: StrictBool = True
    # Le mot dans d'autres cultures (ticket 85b7abe2) ; l'omettre retire celles qui existent.
    cultures: list[CultureBody] = Field(default_factory=list)
    # Un exemple d'emploi du terme (ticket 85b7abe2).
    example: str = Field(default="", max_length=MAX_TEXT_CHARS)
    # Les valeurs des propriétés ajoutées par le modèle des définitions (ticket 9e8b6b9c).
    # Divergence volontaire avec les autres champs : absentes (None), celles du fichier
    # sont gardées au lieu d'être retirées — un écrivain qui ignore le modèle n'efface pas
    # les valeurs des autres (critère du ticket).
    added_properties: dict[str, Any] | None = None


class CreateBody(DefinitionFields):
    key: str


class PreviewBody(BaseModel):
    """Ce qu'on saisit dans la fiche et qui décide des pluriels (ticket 071aa423)."""

    model_config = ConfigDict(extra="forbid")
    # La clé de la définition modifiée (vide pour une nouvelle) : elle ne se heurte pas
    # à elle-même.
    key: str = ""
    term: str = Field(max_length=MAX_TEXT_CHARS)
    synonyms: list[str] = Field(default_factory=list)
    culture: str | None = None
    synonym_cultures: dict[str, str] = Field(default_factory=dict)
    plurals_enabled: StrictBool = True


def _error(exc: DefinitionError) -> ApiError:
    return ApiError(exc.code, status_code=_STATUS.get(exc.code, 422), **exc.args_dict)


async def _target(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
) -> CartographieTarget:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    return replace(target, scope="definitions")


async def _states(conn: ConnDep, workdir: DraftWorkdirDep, branch_id: uuid.UUID) -> dict[str, str]:
    """État dans le brouillon (« created », « modified », « deleted ») des fichiers de
    définition, par chemin."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None:
        return {}
    prefix = f"{DEFINITIONS_DIR}/"
    return {
        path: state
        for path, state in await db_list_object_states(conn, draft.id)
        if path.startswith(prefix)
    }


# --- Ce que l'écran reçoit -------------------------------------------------------------------


@dataclass(frozen=True)
class Computed:
    """Les noms calculés de tout le glossaire, une fois par lecture — un pluriel ne
    s'écarte qu'au vu des noms des autres définitions : les pluriels
    (`glossary_plurals`) et les noms des cultures (`glossary_culture_names`)."""

    plurals: dict[str, tuple[str, ...]]
    culture_names: dict[str, tuple[str, ...]]

    @classmethod
    def of(cls, definitions: list[Definition]) -> Computed:
        return cls(glossary_plurals(definitions), glossary_culture_names(definitions))


def _own_names(definition: Definition) -> tuple[str, ...]:
    """Le terme et les synonymes dans la culture du terme : ce sur quoi la langue se
    détecte."""
    return (definition.term, *(s for s in definition.synonyms if not definition.synonym_culture(s)))


def _summary(
    found: Glossary, definition: Definition, computed: Computed, domains: DomainNames
) -> dict[str, Any]:
    return {
        "key": definition.key,
        "term": definition.term,
        "synonyms": list(definition.synonyms),
        # Ticket 16148981 : le domaine est un domaine de la cartographie (`domain_slug`) ;
        # `domain` garde la valeur du fichier, `domain_label` ce qui s'affiche.
        **domains.payload(definition.domain),
        "owner": definition.owner,
        "excerpt": summary_excerpt(definition),
        "path": found.paths[definition.key],
        "problems": [p.payload() for p in found.problems_of(definition.key)],
        # Ticket 85b7abe2 : la culture du terme (choisie, sinon la langue détectée), la
        # choisie (None tant que rien n'est choisi), la langue détectée, et la culture
        # des synonymes qui en précisent une.
        "culture": definition_culture(definition),
        "culture_chosen": definition.culture or None,
        "culture_detected": detect_language(_own_names(definition)),
        "synonym_cultures": dict(definition.synonym_cultures),
        "plurals_enabled": definition.plurals,
        "plurals": list(computed.plurals.get(definition.key, ())),
        "culture_names": list(computed.culture_names.get(definition.key, ())),
    }


@dataclass(frozen=True)
class Sight:
    """Ce que la personne voit des cibles citées : le nom des objets avec
    `cartographie:read`, les libellés des datasets et des champs avec `curation:read`."""

    objects: bool = True
    data: bool = True


async def _sight(conn: ConnDep, user: User, space_id: uuid.UUID) -> Sight:
    capabilities = await load_capabilities(conn, user, space_id)
    return Sight("cartographie:read" in capabilities, "curation:read" in capabilities)


def _domains(root: Path, sight: Sight) -> DomainNames:
    """Les domaines de la cartographie, libellés montrés à qui lit la cartographie."""
    return DomainNames(domain_labels(root), sight.objects)


def _detail(root: Path, key: str, sight: Sight = Sight()) -> dict[str, Any]:
    found = read_definitions(root)
    definition = found.get(key)
    if definition is None:
        # Un fichier présent mais pas lu comme une définition (illisible, clé d'un
        # autre fichier) : le refus dit pourquoi.
        path = definition_path(key)
        if not is_valid_key(key) or not (root / path).is_file():
            raise DefinitionError("definition_not_found", key=key)
        problem = next((p for p in found.problems if p.path == path), None)
        if problem is None:
            raise DefinitionError("definition_unreadable", key=key)
        raise DefinitionError(problem.code, **problem.args)
    reader = ObjectReader(root)
    objects = [reader.entry(r) if sight.objects else hidden_entry(r) for r in definition.objects]
    data = DataReader(root)
    datasets = [
        data.dataset_entry(d) if sight.data else hidden_dataset(d) for d in definition.datasets
    ]
    fields = [data.field_entry(f) if sight.data else hidden_field(f) for f in definition.fields]
    # Les propriétés des types de la cartographie qui y renvoient (ticket 0a62d480) :
    # types et propriétés relèvent de la cartographie (`cartographie:read`).
    properties = referring_properties(root, key) if sight.objects else []
    return {
        **_summary(found, definition, Computed.of(found.definitions), _domains(root, sight)),
        "text": definition.text,
        "example": definition.example,
        "objects": objects,
        "datasets": datasets,
        "fields": fields,
        "properties": properties,
        "cultures": [
            {"culture": c.culture, "term": c.term, "text": c.text, "example": c.example}
            for c in definition.cultures
        ],
        # Les valeurs des propriétés ajoutées (ticket 9e8b6b9c) ; `properties` désigne
        # déjà les propriétés des types qui renvoient à la définition (ticket 0a62d480).
        "added_properties": dict(definition.properties),
    }


def _with_state(item: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
    state = states.get(str(item["path"]))
    return {**item, "state": state if state in ("created", "modified") else None}


async def _read[T](
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    fn: Callable[[Path], T],
) -> T:
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return await target.read(fn)
    except DefinitionError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


async def _write(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    intent: str,
    key: str,
    fn: Callable[[Path, Sight], object],
) -> dict[str, object]:
    """Écrit dans le brouillon, puis rend la fiche relue et la révision du brouillon.
    `fn` reçoit ce que la personne lit : la fiche le cache, l'écriture le respecte."""
    sight = await _sight(conn, user, space_id)

    def write(root: Path) -> dict[str, Any]:
        fn(root, sight)
        return _detail(root, key, sight)

    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        detail, revision = await target.write(intent, write)
    except DefinitionError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**_with_state(detail, await _states(conn, workdir, branch_id)), "revision": revision}


def _definition(key: str, body: DefinitionFields) -> Definition:
    return Definition(
        key=key,
        term=body.term,
        text=body.text,
        synonyms=tuple(body.synonyms),
        domain=body.domain,
        owner=body.owner,
        objects=tuple(body.objects),
        datasets=tuple(DatasetRef(d.domain, d.dataset) for d in body.datasets),
        fields=tuple(FieldRef(f.source, f.asset, f.field) for f in body.fields),
        culture=body.culture or "",
        plurals=body.plurals_enabled,
        cultures=tuple(Culture(c.culture, c.term, c.text, c.example) for c in body.cultures),
        synonym_cultures=tuple(body.synonym_cultures.items()),
        example=body.example,
        properties=dict(body.added_properties or {}),
    )


# --- Routes ----------------------------------------------------------------------------------


@router.get("")
async def list_definitions(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    q: str = "",
    domain: str = "",
    object_ref: Annotated[str, Query(alias="object")] = "",
    dataset_domain: str = "",
    asset_source: str = "",
    asset_path: str = "",
) -> dict[str, object]:
    """Les définitions de l'espace (vue de la personne), triées par terme, avec les
    problèmes vus à la lecture (dont ceux des fichiers illisibles) et les domaines
    utilisés. `q` cherche dans le terme, les synonymes, le texte et les cultures (mot,
    définition, exemple), sans casse ni accents ; `domain` ne garde que ce domaine de la
    cartographie (son slug ; une valeur inconnue, par son texte) ;
    `object` (`type/CLÉ`) ne garde que les définitions qui citent cet objet de la
    cartographie (fiche de l'objet).

    Côté données (ticket 68678a0d) : `dataset_domain` ne garde que les définitions qui
    citent un dataset de ce domaine de données, et dit lesquels (`cited_datasets`) ;
    `asset_source` et `asset_path` ne gardent que celles qui citent un champ de cet asset,
    et disent lesquels (`cited_fields`)."""
    by_asset = bool(asset_source or asset_path)
    sight = await _sight(conn, user, space_id)

    def cited_datasets(d: Definition) -> list[str]:
        return [r.dataset for r in d.datasets if r.domain == dataset_domain]

    def cited_fields(d: Definition) -> list[str]:
        return [r.field for r in d.fields if (r.source, r.asset) == (asset_source, asset_path)]

    def in_domain(d: Definition, names: DomainNames) -> bool:
        slug = resolve_domain(d.domain, names.labels)
        return slug == domain if slug is not None else fold(d.domain) == fold(domain)

    def kept(d: Definition, needle: str, names: DomainNames) -> bool:
        return (
            (not needle or d.matches(needle))
            and (not domain or in_domain(d, names))
            and (not object_ref or object_ref in d.objects)
            and (not dataset_domain or bool(cited_datasets(d)))
            and (not by_asset or bool(cited_fields(d)))
        )

    def item(
        found: Glossary, d: Definition, computed: Computed, names: DomainNames
    ) -> dict[str, Any]:
        out = _summary(found, d, computed, names)
        if dataset_domain:
            out["cited_datasets"] = cited_datasets(d)
        if by_asset:
            out["cited_fields"] = cited_fields(d)
        return out

    def read(root: Path) -> dict[str, Any]:
        found = read_definitions(root)
        needle = fold(q)
        computed = Computed.of(found.definitions)
        names = _domains(root, sight)
        items = [
            item(found, d, computed, names) for d in found.definitions if kept(d, needle, names)
        ]
        known = set(found.paths.values())
        orphans: list[DefinitionProblem] = [p for p in found.problems if p.path not in known]
        # Les domaines de la cartographie au choix, et les valeurs inconnues encore portées.
        unknown = {
            d.domain
            for d in found.definitions
            if d.domain and resolve_domain(d.domain, names.labels) is None
        }
        return {
            "definitions": items,
            "problems": [p.payload() for p in orphans],
            "domains": names.options(),
            "unknown_domains": sorted(unknown, key=fold),
            "total": len(found.definitions),
        }

    payload = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    states = await _states(conn, workdir, branch_id)
    return {**payload, "definitions": [_with_state(i, states) for i in payload["definitions"]]}


@router.post("", status_code=201)
async def create_definition(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CreateBody,
) -> dict[str, object]:
    """Crée une définition (clé, terme, texte, synonymes, domaine, responsable, objets
    de la cartographie, datasets et champs) dans le brouillon. Refusée si la clé est prise,
    si le terme ou le texte sont vides, si le terme ou un synonyme heurte une autre
    définition (le refus la nomme), ou si un objet, un dataset ou un champ cité n'existe
    pas. Sans `cartographie:read` (objets) ou `curation:read` (datasets, champs), ajouter
    un lien vers ce périmètre répond 403, que la cible existe ou non."""
    key = body.key.strip()
    definition = _definition(key, body)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"crée la définition {key}", key,
        lambda root, sight: save_definition(
            root, definition, create=True, reads_objects=sight.objects, reads_data=sight.data
        ),
    )  # fmt: skip


@router.post("/apercu")
async def preview_definition(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: PreviewBody,
) -> dict[str, object]:
    """La culture du terme, la langue détectée et les pluriels d'une définition en cours
    de saisie (tickets 071aa423 et 85b7abe2), calculés par le serveur comme à la lecture —
    l'écran n'a pas de copie des règles — et au vu des autres définitions de la vue. Rien
    n'est écrit. Une culture qui n'en est pas une est refusée comme à l'enregistrement."""
    culture = (body.culture or "").strip()
    if culture and culture_code(culture) is None:
        raise _error(DefinitionError(LANGUAGE_INVALID, key=body.key, value=culture))
    for own in body.synonym_cultures.values():
        if culture_code(own) is None:
            raise _error(DefinitionError(CULTURE_INVALID, key=body.key, culture=own))
    synonyms = tuple(s.strip() for s in body.synonyms if s.strip())
    candidate = Definition(
        body.key,
        body.term.strip(),
        "",
        synonyms,
        culture=culture_code(culture) or "",
        plurals=body.plurals_enabled,
        synonym_cultures=tuple(
            (s, code) for s, c in body.synonym_cultures.items() if (code := culture_code(c))
        ),
    )

    def read(root: Path) -> list[str]:
        others = [d for d in read_definitions(root).definitions if d.key != body.key]
        return list(glossary_plurals([*others, candidate])[candidate.key])

    plurals = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    return {
        "culture": definition_culture(candidate),
        "culture_detected": detect_language(_own_names(candidate)),
        "plurals": plurals,
    }


@router.get("/{key}")
async def get_definition(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """La fiche d'une définition : terme, texte (Markdown), synonymes, domaine,
    responsable, cultures, les objets de la cartographie qu'elle cite (introuvables marqués
    `found: false` ; ni nom ni existence sans `cartographie:read`, `found: null`), les
    datasets et les champs d'assets (même règle avec `curation:read`), et les problèmes
    vus à la lecture."""
    sight = await _sight(conn, user, space_id)
    detail = await _read(
        conn, crypto, workdir, space_id, branch_id, user, lambda r: _detail(r, key, sight)
    )
    return _with_state(detail, await _states(conn, workdir, branch_id))


@router.get("/{key}/emplois")
async def definition_usages(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """« Employé dans » : les objets de la cartographie dont la description (`objects`) et
    les documents rédigés des contrats dont le texte (`documents`) emploient le terme ou
    un synonyme, dans la vue de la personne (brouillon ou branche publiée). Repérés dans
    l'index des documents avec tout le glossaire (le plus long terme l'emporte), sans
    relire `cartographie/` ni `contrats/`. Les objets pour qui lit la cartographie
    (`cartographie:read`), les documents pour qui lit les contrats (`contrats:read`) ;
    None : pas cherché (droit manquant, ou glossaire sans aucun mot à repérer), l'écran
    ne montre pas la section quand ni l'un ni l'autre n'est cherché."""
    capabilities = await load_capabilities(conn, user, space_id)
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        found = await target.read(read_definitions)
    except DefinitionError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    if found.get(key) is None:
        raise _error(DefinitionError("definition_not_found", key=key))
    out: dict[str, object] = {"objects": None, "documents": None}
    # Les pluriels calculés comptent comme des synonymes (ticket 071aa423).
    computed = Computed.of(found.definitions)
    glossary = build_glossary(found.definitions, computed.plurals, computed.culture_names)
    see_objects = "cartographie:read" in capabilities
    see_documents = "contrats:read" in capabilities
    if glossary is None or not (see_objects or see_documents):
        return out
    try:
        view = await target.indexed_view()
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    if see_objects:
        out["objects"] = await object_usages(conn, view, glossary, key)
    if see_documents:
        out["documents"] = await document_usages(conn, view, glossary, key)
    return out


@router.put("/{key}")
async def update_definition(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: DefinitionFields,
) -> dict[str, object]:
    """Modifie une définition (la clé est figée), mêmes refus qu'à la création ; un
    objet déjà cité et disparu depuis peut rester cité, y compris par qui ne lit pas son
    périmètre (garder n'est pas ajouter)."""
    definition = _definition(key, body)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"modifie la définition {key}", key,
        lambda root, sight: save_definition(
            root, definition, create=False, reads_objects=sight.objects, reads_data=sight.data,
            keep_properties=body.added_properties is None,
        ),
    )  # fmt: skip


@router.delete("/{key}", status_code=204)
async def delete_definition_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> None:
    """Supprime la définition : son fichier est marqué supprimé dans le brouillon."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        await target.write(
            f"supprime la définition {key}", lambda root: delete_definition(root, key)
        )
    except DefinitionError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
