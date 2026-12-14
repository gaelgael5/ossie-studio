"""Le code d'un dépôt relié aux objets d'une org Salesforce collectée à part (ticket
590c6db9, décision de Gael du 5 décembre 2026 : « A + B »).

**Ce qui est relié** : une référence d'un schéma Apex que la source ne résout pas elle-même
(`x-unresolved-type: ACCOUNT`, sans `$ref`) vise l'objet de l'org qui porte ce nom, sans
tenir compte de la casse (Apex est insensible à la casse). Un nom qualifié (`Externe.Interne`)
ou générique ne vise jamais un objet d'org. Les `.extend.yaml` d'une classe Apex (paramètres et
retours des méthodes) se relient de même.

**Forme du lien** (option A, validée par Gael le 14 décembre 2026) :

    $ref: Account.schema.yaml      # le fichier de l'objet, dans le raw de l'org
    x-ref-source: org-prod         # la source de ce fichier
    x-unresolved-type: ACCOUNT     # gardé : le nom tel qu'écrit dans le code

Le marqueur reste : un lien vers une autre source n'est **pas monotone** (la règle « on ne
défait jamais un `$ref` » de `schema_resolve` vaut pour une seule source). Il se recalcule à
chaque fois depuis le nom écrit, et se défait sans perte quand l'org quitte l'espace, quand
l'objet disparaît de l'org ou quand la déclaration change. Résultat déterministe : fonction
du schéma du parseur, des objets de l'org et du choix de l'org ; une collecte sans changement
ne réécrit rien.

**La même source d'abord** : `schema_resolve` passe avant (un objet SFDX du dépôt gagne sur
l'org), y compris pour une référence déjà reliée à l'org.

**Quelle org** (`choose_org`) :
1. la source Git déclare son org (`parameters.salesforce_org` de son manifeste) : elle
   l'emporte toujours ; une org déclarée mais non collectée dans l'espace ne relie rien ;
2. sans déclaration, la seule source `salesforce` collectée dans l'espace ;
3. plusieurs orgs sans déclaration : rien n'est relié (on ne devine pas), et le compte rendu
   le dit avec le geste à faire.

La déclaration en vigueur est celle de la dernière collecte de la source Git (ses réglages
inscrits en base) : la changer prend effet à sa collecte suivante, comme ses autres réglages.

**Qui déclenche** : la collecte de la source Git (à l'inscription, `link_raw_state`) ; la
collecte d'une org et la suppression d'une source recalculent les liens de toutes les sources
de l'espace (`db_relink_space`). Les deux écritures prennent la ligne de la collecte de la
source Git (`FOR UPDATE`) et relisent l'état des orgs sous ce verrou : celle qui inscrit en
dernier a vu l'état final des orgs, quel que soit l'ordre des collectes.

Les lookups des objets SFDX (`x-references`, clés étrangères) ne passent pas par ce mécanisme :
ils se relient à la lecture, dans la source seulement (`explorer_detail.by_table`).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import asyncpg

from ossie_studio.parsers.application import extend_file, is_extend_name, key_of
from ossie_studio.parsers.conventions import (
    SCHEMA_SUFFIX,
    SchemaReadError,
    dump_schema,
    load_schema,
    schema_file,
)
from ossie_studio.sources.manifest import SALESFORCE_TYPE
from ossie_studio.sources.raw_store import db_prune_raw
from ossie_studio.sources.schema_resolve import (
    REF_KEY,
    REF_SOURCE_KEY,
    UNRESOLVED_KEY,
    is_schema_path,
)

# Clé du manifeste d'une source Git : la source `salesforce` dont son code vise les objets.
ORG_PARAM = "salesforce_org"
# Langage du code (`x-language`) → type de la source dont il vise les objets. Le mécanisme
# servira à d'autres paires (du C# vers une base) ; ce ticket ne livre qu'Apex.
LINKED_LANGUAGES: Mapping[str, str] = {"apex": SALESFORCE_TYPE}
_LANGUAGE_MARKS = tuple(f"x-language: {language}" for language in LINKED_LANGUAGES)

# Avertissements du compte rendu de collecte (`ParseNote.cause`).
ORG_AMBIGUOUS = "org_ambiguous"
ORG_DECLARED_MISSING = "org_declared_missing"
ORG_DECLARED_NOT_SALESFORCE = "org_declared_not_salesforce"
# Colonne « fichier » de l'avertissement : le manifeste, où se règle l'org.
NOTE_SOURCE = "manifest.yaml"


@dataclass(frozen=True)
class OrgChoice:
    """L'org dont le code de la source vise les objets (`org`, None : aucune), et ce qu'il
    faut en dire (`problem`, "" : rien). `orgs` : les sources `salesforce` de l'espace."""

    org: str | None
    problem: str = ""
    orgs: tuple[str, ...] = ()
    declared: str = ""


def declared_org(parameters: Mapping[str, Any] | None) -> str:
    value = (parameters or {}).get(ORG_PARAM)
    return value.strip() if isinstance(value, str) else ""


def choose_org(declared: str, collected: Mapping[str, str]) -> OrgChoice:
    """Le choix de l'org (décision « A + B ») d'après la déclaration et les sources
    collectées de l'espace (`slug → type`)."""
    orgs = tuple(sorted(slug for slug, kind in collected.items() if kind == SALESFORCE_TYPE))
    if declared:
        if declared in orgs:
            return OrgChoice(declared, "", orgs, declared)
        problem = ORG_DECLARED_NOT_SALESFORCE if declared in collected else ORG_DECLARED_MISSING
        return OrgChoice(None, problem, orgs, declared)
    if len(orgs) == 1:
        return OrgChoice(orgs[0], "", orgs)
    return OrgChoice(None, ORG_AMBIGUOUS if orgs else "", orgs)


@dataclass(frozen=True)
class OrgTargets:
    """Les objets d'une org : nom sans la casse → fichier de son raw. Deux fichiers au même
    nom sans la casse ne visent rien (on ne devine pas)."""

    org: str
    by_name: Mapping[str, str | None]

    def find(self, name: str) -> str | None:
        # Un objet d'org n'a pas d'espace de noms : un nom qualifié ou générique ne le vise pas.
        if "." in name or "<" in name:
            return None
        return self.by_name.get(name.casefold())


def org_targets(org: str, paths: list[str]) -> OrgTargets:
    by_name: dict[str, str | None] = {}
    for path in sorted(paths):
        if not is_schema_path(path):
            continue
        name = path[: -len(SCHEMA_SUFFIX)].casefold()
        by_name[name] = None if name in by_name else path
    return OrgTargets(org, by_name)


@dataclass
class LinkCount:
    """Références reliées à une org après le calcul (`linked`), et ce qui a changé :
    posées ou déplacées (`added`), défaites ou déplacées (`removed`)."""

    linked: int = 0
    added: int = 0
    removed: int = 0

    def merge(self, other: LinkCount) -> None:
        self.linked += other.linked
        self.added += other.added
        self.removed += other.removed


Finder = Callable[[str], tuple[str, str] | None]


def _link_node(node: Any, find: Finder, count: LinkCount) -> Any:
    if isinstance(node, list):
        return [_link_node(item, find, count) for item in node]
    if not isinstance(node, dict):
        return node
    name = node.get(UNRESOLVED_KEY)
    # Reliée dans la source (`$ref` sans source) : le marqueur n'y est plus ; rien à faire.
    if isinstance(name, str) and (REF_KEY not in node or REF_SOURCE_KEY in node):
        current = (
            (str(node.get(REF_SOURCE_KEY)), str(node.get(REF_KEY)))
            if REF_SOURCE_KEY in node
            else None
        )
        wanted = find(name)
        if wanted != current:
            node = {k: v for k, v in node.items() if k not in (REF_KEY, REF_SOURCE_KEY)}
            if wanted is not None:
                node[REF_SOURCE_KEY], node[REF_KEY] = wanted
                count.added += 1
            if current is not None:
                count.removed += 1
        if wanted is not None:
            count.linked += 1
    return {k: _link_node(v, find, count) for k, v in node.items()}


def _finder(targets: OrgTargets | None) -> Finder:
    """(org, fichier) visé par un nom écrit ; toujours None sans org (les liens se défont)."""

    def find(name: str) -> tuple[str, str] | None:
        target = targets.find(name) if targets is not None else None
        return (targets.org, target) if targets is not None and target is not None else None

    return find


def has_linked_code(files: Mapping[str, str]) -> bool:
    """Le raw porte du code qui vise les objets d'une org, ou des liens à recalculer."""
    return any(
        REF_SOURCE_KEY in content
        or (is_schema_path(path) and any(mark in content for mark in _LANGUAGE_MARKS))
        for path, content in files.items()
    )


def _language(content: str | None) -> str:
    if content is None:
        return ""
    try:
        data = load_schema(content)
    except (SchemaReadError, TypeError):
        return ""
    value = data.get("x-language") if isinstance(data, dict) else None
    return value if isinstance(value, str) else ""


def link_org_refs(
    files: Mapping[str, str], targets: OrgTargets | None
) -> tuple[dict[str, str], LinkCount]:
    """Pose, déplace ou défait les liens vers l'org dans les schémas et `.extend.yaml` de
    `files` (chemin → contenu, relatif au raw d'une source ; un `.extend.yaml` y est lu avec
    son schéma). Rend les fichiers réécrits et le compte. Pure ; idempotente."""
    rewritten: dict[str, str] = {}
    total = LinkCount()
    for path, content in sorted(files.items()):
        if is_schema_path(path):
            language = _language(content) if any(m in content for m in _LANGUAGE_MARKS) else ""
        elif is_extend_name(path):
            language = _language(files.get(schema_file(key_of(path))))
        else:
            continue
        linked = LINKED_LANGUAGES.get(language) == SALESFORCE_TYPE and targets is not None
        if not (linked and UNRESOLVED_KEY in content) and REF_SOURCE_KEY not in content:
            continue
        try:
            data = load_schema(content)
        except SchemaReadError:
            continue

        count = LinkCount()
        result = _link_node(data, _finder(targets if linked else None), count)
        total.linked += count.linked
        if count.added or count.removed:
            total.added += count.added
            total.removed += count.removed
            new_content = dump_schema(result)
            if new_content != content:
                rewritten[path] = new_content
    return rewritten, total


# --- Base ---------------------------------------------------------------------------------


async def db_collected_types(conn: asyncpg.Connection, space_id: uuid.UUID) -> dict[str, str]:
    """Les sources collectées de l'espace et leur type (`slug → type`)."""
    rows = await conn.fetch(
        "SELECT source_slug, source_type FROM raw_collections WHERE space_id = $1", space_id
    )
    return {r["source_slug"]: r["source_type"] for r in rows}


async def db_org_targets(conn: asyncpg.Connection, space_id: uuid.UUID, org: str) -> OrgTargets:
    rows = await conn.fetch(
        "SELECT path FROM raw_objects WHERE space_id = $1 AND source_slug = $2",
        space_id,
        org,
    )
    return org_targets(org, [r["path"] for r in rows])


@dataclass(frozen=True)
class OrgPlan:
    """Ce qu'une collecte Git a lu des orgs de l'espace : le choix et les objets visés."""

    choice: OrgChoice
    targets: OrgTargets | None


async def db_org_plan(
    conn: asyncpg.Connection, space_id: uuid.UUID, parameters: Mapping[str, Any] | None
) -> OrgPlan:
    choice = choose_org(declared_org(parameters), await db_collected_types(conn, space_id))
    targets = await db_org_targets(conn, space_id, choice.org) if choice.org else None
    return OrgPlan(choice, targets)


def plan_note(choice: OrgChoice, linked_code: bool) -> tuple[str, str] | None:
    """(cause, précision) de l'avertissement à donner, ou None. Une déclaration fautive se
    dit toujours ; plusieurs orgs, seulement si la source a du code à relier."""
    if choice.problem in (ORG_DECLARED_MISSING, ORG_DECLARED_NOT_SALESFORCE):
        return choice.problem, choice.declared
    if choice.problem == ORG_AMBIGUOUS and linked_code:
        return choice.problem, ", ".join(choice.orgs)
    return None


@dataclass(frozen=True)
class Relinked:
    """Une source dont les liens ont été recalculés hors de sa collecte."""

    source: str
    choice: OrgChoice
    count: LinkCount = field(default_factory=LinkCount)


async def _relink_source(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    slug: str,
    parameters: Mapping[str, Any] | None,
    run: Callable[..., Any],
) -> Relinked | None:
    async with conn.transaction():
        # La ligne de la collecte d'abord (ordre des verrous de `db_store_collection`) : une
        # inscription en cours finit avant la lecture, et celle qui suit relira les orgs.
        locked = await conn.fetchval(
            "SELECT 1 FROM raw_collections WHERE space_id = $1 AND source_slug = $2 FOR UPDATE",
            space_id,
            slug,
        )
        if locked is None:
            return None
        rows = await conn.fetch(
            "SELECT path, content FROM raw_objects WHERE space_id = $1 AND source_slug = $2 "
            "AND content LIKE ANY($3::text[])",
            space_id,
            slug,
            [f"%{mark}%" for mark in (REF_SOURCE_KEY, *_LANGUAGE_MARKS)],
        )
        files = {r["path"]: r["content"] for r in rows}
        if not files:
            return None
        # Les `.extend.yaml` des classes trouvées : leurs paramètres se relient aussi.
        extends = sorted(
            extend_file(key_of(path))
            for path in files
            if is_schema_path(path) and extend_file(key_of(path)) not in files
        )
        if extends:
            for row in await conn.fetch(
                "SELECT path, content FROM raw_objects WHERE space_id = $1 "
                "AND source_slug = $2 AND path = ANY($3::text[])",
                space_id,
                slug,
                extends,
            ):
                files[row["path"]] = row["content"]
        plan = await db_org_plan(conn, space_id, parameters)
        rewritten, count = await run(link_org_refs, files, plan.targets)
        if rewritten:
            await db_prune_raw(conn, space_id, slug, rewritten=rewritten, removed=[])
    return Relinked(slug, plan.choice, count)


async def db_relink_space(
    conn: asyncpg.Connection, space_id: uuid.UUID, run: Callable[..., Any] | None = None
) -> list[Relinked]:
    """Recalcule les liens vers les orgs de toutes les sources de l'espace qui en portent ou
    qui ont du code à relier : après la collecte d'une org, après la suppression d'une
    source. `run(fn, *args)` exécute le calcul (un fil, pour ne pas bloquer la boucle)."""
    from ossie_studio.sources.raw_index import db_refresh_raw_facts

    async def inline(fn: Callable[..., Any], *args: Any) -> Any:
        return fn(*args)

    rows = await conn.fetch(
        "SELECT source_slug, source_parameters FROM raw_collections "
        "WHERE space_id = $1 AND source_type <> $2 ORDER BY source_slug",
        space_id,
        SALESFORCE_TYPE,
    )
    out: list[Relinked] = []
    for row in rows:
        relinked = await _relink_source(
            conn, space_id, row["source_slug"], row["source_parameters"], run or inline
        )
        if relinked is None:
            continue
        if relinked.count.added or relinked.count.removed:
            await db_refresh_raw_facts(conn, space_id, relinked.source)
        out.append(relinked)
    return out
