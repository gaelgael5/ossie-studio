from __future__ import annotations

import hashlib
import traceback
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import structlog
import yaml

from ossie_studio.parsers.application import extend_file, is_extend_name, validate_functions
from ossie_studio.parsers.base import (
    STATUT_ERREUR,
    STATUT_INCHANGE,
    STATUT_TRAITE,
    OutputAction,
    ParsedObject,
    ParseNote,
    Parser,
    ParserError,
    PluginContext,
    PluginError,
    PluginResult,
    claims,
    parse_with_notes,
)
from ossie_studio.parsers.conventions import (
    ConventionError,
    SchemaReadError,
    is_schema_name,
    load_schema,
    schema_file,
    validate_schema,
)

# Version 2 : clés en anglais. La version 1 (clés françaises : parseurs, entrees,
# branche, parseur) se relit en repli ; on réécrit toujours en version 2.
TECH_MANIFEST_VERSION = 2
RAW_DIR = "raw"
TECH_MANIFEST_NAME = "manifest.yaml"
# Cause d'erreur : deux objets distincts de la source ont la même clé, donc le même
# fichier raw (tickets 9b0ebec0 et 37a9e957).
KEY_COLLISION = "key_collision"

# Cause d'une exception **inattendue** d'un parseur ou du validateur sur un groupe de
# fichiers (ticket d9de1dd8) : un défaut du parseur, pas du fichier — l'écran le dit.
PARSER_CRASHED = "parser_crashed"
# Le message d'une exception peut recopier le contenu d'un fichier : le compte rendu et
# la table de travail n'en gardent que le début, le journal garde tout.
CRASH_DETAIL_MAX = 300
# La garde des exceptions inattendues couvre TOUS les parseurs, ceux de code compris
# (tree-sitter : TypeScript, Kotlin/Java, C#, Python, Apex). Décision de Gael (ticket
# 5a768c0b) : une exception imprévue met le fichier en erreur (`parser_crashed`, pile au
# journal par `log_crash`) et le reste de la source est collecté. Le défaut du parseur
# n'est pas masqué : la ligne d'erreur le dit, le journal porte la pile. Ne pas rétablir
# d'exception par parseur : un fichier tiers à moitié écrit bloquait toute la source.

log = structlog.get_logger(__name__)


def crash_detail(exc: Exception) -> str:
    """Ce que le compte rendu dit d'une exception inattendue : son type et son message."""
    text = f"{type(exc).__name__}: {exc}"
    return text if len(text) <= CRASH_DETAIL_MAX else f"{text[: CRASH_DETAIL_MAX - 1]}…"


def log_crash(event: str, exc: Exception, **context: object) -> None:
    """Journalise une exception inattendue d'un parseur ou d'une étape de la collecte :
    la ligne d'erreur du compte rendu ne doit pas masquer le défaut (tickets d9de1dd8,
    80ff1256). Type, message et pile sont des champs explicites, lisibles un par un dans
    la copie en base des journaux."""
    log.error(
        event,
        error_type=type(exc).__name__,
        error=str(exc),
        traceback="".join(traceback.format_exception(exc)),
        **context,
    )


def checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class TechEntry:
    checksum: str
    destinations: list[str]
    branch: str
    parser: str


@dataclass
class TechManifest:
    """Le manifeste technique de `raw/` : versions des parseurs + une entrée par
    fichier original lu."""

    parsers: dict[str, str] = field(default_factory=dict)
    entries: dict[str, TechEntry] = field(default_factory=dict)

    def to_mapping(self) -> dict[str, Any]:
        return {
            "version": TECH_MANIFEST_VERSION,
            "parsers": dict(sorted(self.parsers.items())),
            "entries": [
                {
                    "source": source,
                    "checksum": e.checksum,
                    "destination": list(e.destinations),
                    "branch": e.branch,
                    "parser": e.parser,
                }
                for source, e in sorted(self.entries.items())
            ],
        }


def parse_tech_manifest(text: str) -> TechManifest:
    data = yaml.safe_load(text) or {}
    # Repli sur les clés françaises de la version 1 : un `raw/` déjà collecté reste
    # lisible, et la collecte suivante le réécrit en anglais.
    parsers = dict(data.get("parsers") or data.get("parseurs") or {})
    entries: dict[str, TechEntry] = {}
    for row in data.get("entries") or data.get("entrees") or []:
        entries[str(row["source"])] = TechEntry(
            checksum=str(row.get("checksum", "")),
            destinations=[str(d) for d in (row.get("destination") or [])],
            branch=str(row.get("branch", row.get("branche", ""))),
            parser=str(row.get("parser", row.get("parseur", ""))),
        )
    return TechManifest(parsers=parsers, entries=entries)


def dump_tech_manifest(manifest: TechManifest) -> str:
    return yaml.safe_dump(
        manifest.to_mapping(), sort_keys=False, allow_unicode=True, default_flow_style=False
    )


@dataclass
class CollectError:
    source: str
    cause: str
    detail: str = ""


@dataclass
class CollectionPlan:
    """Résultat d'une collecte, prêt à écrire : fichiers schémas à (ré)écrire,
    fichiers à supprimer, nouveau manifeste technique, compteurs et erreurs."""

    writes: dict[str, str]
    deletes: list[str]
    manifest: TechManifest
    added: int = 0
    modified: int = 0
    deleted: int = 0
    unchanged: int = 0
    retained: int = 0
    read: int = 0
    errors: list[CollectError] = field(default_factory=list)
    statuses: dict[str, str] = field(default_factory=dict)
    # Avertissements des fichiers lus (traités quand même), ticket e98c93a1.
    notes: list[ParseNote] = field(default_factory=list)


def _destination_name(key: str) -> str:
    return schema_file(key)


def linked_destinations(parser: Parser, destinations: Iterable[str]) -> set[str]:
    """Les destinations dont dépend la clé des objets écrits dans `destinations`, d'après
    la méthode facultative `linked_destinations(destination) -> set[str]` du parseur
    (comme `claims`) ; rien sans elle (ticket 6cca030b)."""
    method = getattr(parser, "linked_destinations", None)
    if method is None:
        return set()
    return {linked for dest in destinations for linked in method(dest)}


def _key_collision(objects: list[ParsedObject]) -> str:
    """Les objets d'une même lecture qui ont la même clé, donc le même fichier raw :
    `fichier: Nom (origines), Nom (origines)` par fichier disputé ; "" s'il n'y en a pas.

    Un parseur rend **un** objet par nom, ses parts déjà réunies (une classe partielle
    sur trois fichiers est un objet à trois origines) : deux objets de même clé sont
    donc toujours deux noms différents que la clé confond, jamais deux parts."""
    by_dest: dict[str, list[ParsedObject]] = {}
    for obj in objects:
        by_dest.setdefault(_destination_name(obj.key), []).append(obj)
    return " ; ".join(
        f"{dest}: " + ", ".join(f"{_object_title(o)} ({', '.join(o.sources)})" for o in same)
        for dest, same in sorted(by_dest.items())
        if len(same) > 1
    )


def _object_title(obj: ParsedObject) -> str:
    """Le nom d'un objet tel que sa source l'écrit (le titre de son schéma, déjà validé)."""
    return str(load_schema(obj.schema).get("title") or obj.key)


def _carry_failed_entries(manifest: TechManifest, previous: TechManifest, group: set[str]) -> None:
    """Reconduit l'entrée précédente des fichiers d'un groupe en erreur (ticket
    5b034905), avec une empreinte vide pour qu'ils soient relus à chaque collecte.

    Leurs objets restent dans raw (dernier état lisible) ; sans entrée, plus rien ne
    les reliait à un fichier, et ni la suppression du fichier ni le retrait d'un objet
    ne les retiraient plus jamais. Un fichier en erreur dès sa première lecture n'a
    pas d'entrée précédente : rien n'est inventé."""
    for source in group:
        old = previous.entries.get(source)
        if old is not None:
            manifest.entries[source] = TechEntry("", list(old.destinations), old.branch, old.parser)


def run_collection(
    source_files: dict[str, bytes],
    parsers: tuple[Parser, ...],
    previous: TechManifest,
    existing_schemas: dict[str, str],
    *,
    branch: str = "",
    force: bool = False,
    keep: frozenset[str] = frozenset(),
) -> CollectionPlan:
    """Cœur pur de la collecte. `source_files` : fichiers originaux présents
    (chemin → contenu) ; `existing_schemas` : schémas déjà dans `raw/`
    (chemin relatif → contenu). Ne touche à aucun disque : rend un plan.

    `keep` : sources qui existent toujours mais qui n'ont **pas pu être lues** cette
    fois (ticket 8ee7db0e : objets d'une org que le quota d'API n'a pas laissé
    décrire). Absentes de `source_files`, elles ne sont ni relues ni tenues pour
    disparues : leur entrée et leurs sorties restent telles quelles."""
    versions = {p.id: p.version for p in parsers}
    version_changed = {pid for pid, ver in versions.items() if previous.parsers.get(pid) != ver}

    # Fichiers pris en charge et leur parseur (le premier qui les reconnaît).
    handled: dict[str, Parser] = {}
    for path in source_files:
        for parser in parsers:
            if parser.handles(path) and claims(parser, path, source_files[path]):
                handled[path] = parser
                break

    checks = {path: checksum(source_files[path]) for path in handled}

    def is_dirty(path: str) -> bool:
        if force:
            return True
        old = previous.entries.get(path)
        if old is None or old.checksum != checks[path]:
            return True
        return old.parser in version_changed

    dirty = {path for path in handled if is_dirty(path)}
    kept = {s for s in keep if s in previous.entries and s not in handled}
    deleted_sources = [s for s in previous.entries if s not in handled and s not in kept]

    # Un fichier disparu qui composait un objet avec d'autres fichiers (classe partielle
    # C#, même classe dans deux fichiers) : ces fichiers, inchangés, sont relus pour
    # réécrire l'objet sans lui (bug 58995a14). Sans cela, l'objet gardait la part du
    # fichier disparu tant qu'aucun autre fichier ne changeait.
    # Destinations dont dépend la clé des objets d'un fichier inchangé (ticket 6cca030b :
    # `n-result-1`, générique C# suffixé, dépend de `n-result`, son homonyme non
    # générique). Comptées comme les siennes pour la relecture et les groupes : quand le
    # fichier de l'homonyme change ou disparaît, celui du générique est relu avec lui, et
    # sa clé suit l'état réel des homonymes dès cette collecte.
    links = {
        path: linked_destinations(handled[path], previous.entries[path].destinations)
        for path in handled
        if path in previous.entries
    }
    gone = {dest for source in deleted_sources for dest in previous.entries[source].destinations}
    if gone:
        dirty |= {
            path
            for path in handled
            if path in previous.entries
            and gone & (set(previous.entries[path].destinations) | links[path])
        }

    # Destination connue par source (pour grouper les fichiers qui composent un
    # même objet, p. ex. des classes partielles). Pour une source déjà vue, on
    # relit le manifeste ; pour une source **nouvelle**, on la parse une fois pour
    # découvrir ses destinations, afin de grouper les parties dès la 1re collecte.
    dest_of: dict[str, set[str]] = {}
    for path in handled:
        old = previous.entries.get(path)
        if old is not None and old.checksum == checks[path]:
            dest_of[path] = set(old.destinations) | links[path]
        elif path in dirty:
            try:
                produced = handled[path].parse({path: source_files[path]})
            except ParserError:
                produced = []
            except Exception:
                # Exception inattendue (ticket d9de1dd8), parseurs de code compris
                # (ticket 5a768c0b) : le fichier n'est groupé avec aucun autre. Rien n'est
                # dit ici : la lecture de son groupe, plus bas, lèvera de nouveau et
                # portera l'erreur et sa trace.
                produced = []
            dest_of[path] = {_destination_name(o.key) for o in produced}
            if old is not None:
                # Un fichier déjà vu dont le contenu a changé est parsé lui aussi, au
                # prix d'une lecture de plus : il peut viser maintenant l'objet d'un
                # fichier inchangé (une part de classe partielle ajoutée, ou un autre
                # objet de même clé, ticket 9b0ebec0). Sans cela il était relu seul, et
                # son objet écrasait l'autre sans rien dire. Ses anciennes destinations
                # restent : un objet partagé qu'il ne produit plus doit être réécrit.
                dest_of[path] |= set(old.destinations) | links[path]
        else:
            dest_of[path] = set()

    dest_to_sources: dict[str, set[str]] = {}
    for source, dests in dest_of.items():
        for dest in dests:
            dest_to_sources.setdefault(dest, set()).add(source)

    # Un groupe réunit les fichiers reliés **de proche en proche** par une destination
    # commune (ticket dc828bc7), pas seulement ceux à un saut du fichier à relire. Un
    # groupe réécrit tous les objets qu'il produit : s'il lui manque un fichier d'un de
    # ces objets (l'autre part d'une classe portée par un fichier voisin), l'objet est
    # réécrit sans cette part, sans erreur. Le fichier disparu d'un objet partagé
    # (bug 58995a14) suit la même règle : ses voisins sont des points de départ.
    groups: list[set[str]] = []
    seen: set[str] = set()
    for source in sorted(dirty):
        if source in seen:
            continue
        group: set[str] = set()
        pending = [source]
        while pending:
            current = pending.pop()
            if current in group:
                continue
            group.add(current)
            for dest in dest_of.get(current, set()):
                pending.extend(dest_to_sources.get(dest, set()))
        groups.append(group)
        seen |= group

    plan = CollectionPlan(writes={}, deletes=[], manifest=TechManifest(parsers=versions))
    plan.retained = len(handled)
    # On repart des entrées inchangées (sources non régénérées, toujours présentes).
    regenerated: set[str] = set(s for g in groups for s in g)
    plan.read = len(regenerated)
    for source, entry in previous.entries.items():
        if source in handled and source not in regenerated:
            plan.manifest.entries[source] = entry
            plan.unchanged += 1
            plan.statuses[source] = STATUT_INCHANGE
        elif source in kept:
            # Non lue cette fois : son entrée reste. Si tout devait être refait
            # (version du parseur changée, collecte forcée), son checksum est effacé
            # pour qu'elle soit retransformée dès qu'elle sera relue.
            redo = force or entry.parser in version_changed
            plan.manifest.entries[source] = (
                TechEntry("", list(entry.destinations), entry.branch, entry.parser)
                if redo
                else entry
            )

    old_dest_content = dict(existing_schemas)
    produced_dest: set[str] = set()

    for group in groups:
        parser = handled[next(iter(group))]
        files = {s: source_files[s] for s in sorted(group)}
        # Une seule garde pour la lecture et la validation (ticket d9de1dd8) : un parseur
        # peut lever lui-même une `ConventionError`, le validateur une exception
        # inattendue. Ce qui est rattrapé ne met en erreur que ce groupe, rien n'en est écrit.
        failure: tuple[str, str] | None = None
        # Pour tous les parseurs, ceux de code compris (décision de Gael, ticket
        # 5a768c0b) : une `ConventionError` levée par `parse` lui-même (fonctions sans
        # nom…) est dite comme à la validation.
        try:
            objects, notes = parse_with_notes(parser, files)
            # Validateur partagé des conventions : un schéma non conforme fait échouer
            # la lecture du fichier concerné ; il n'est jamais écrit.
            for obj in objects:
                validate_schema(load_schema(obj.schema))
                if obj.extend is not None:
                    validate_functions(load_schema(obj.extend))
        except ParserError as exc:
            failure = (exc.code, exc.detail)
        except ConventionError as exc:
            failure = (f"convention:{exc.rule}", exc.detail)
        except SchemaReadError as exc:
            failure = ("convention:unreadable", str(exc))
        except Exception as exc:
            # Défaut du parseur sur un fichier tiers (AttributeError, RecursionError…) :
            # rattrapé au plus près pour ne perdre que ce groupe, pas la collecte de la
            # source. `Exception` et non `BaseException` : une annulation n'est pas avalée.
            log_crash("parser_crashed", exc, parser=parser.id, files=sorted(group))
            failure = (PARSER_CRASHED, crash_detail(exc))
        if failure is not None:
            for source in sorted(group):
                plan.errors.append(CollectError(source=source, cause=failure[0], detail=failure[1]))
                plan.statuses[source] = STATUT_ERREUR
            _carry_failed_entries(plan.manifest, previous, group)
            continue
        # Deux objets distincts pour une même clé (« URL » et « Url », les tables `Order`
        # et `order` d'un même schéma) : tous les fichiers du groupe sont en erreur et
        # rien n'est écrit, comme pour un schéma non conforme (tickets 9b0ebec0,
        # 37a9e957). Écrire le premier ou le dernier ferait disparaître l'autre sans rien
        # dire ; un suffixe tiré de l'ordre de lecture changerait l'identité d'un objet
        # d'une collecte à l'autre (interdit). Les objets d'une base gardent le point
        # entre schéma et objet (`RAW.SALES_ORDERS` et `RAW_SALES.ORDERS` sont deux
        # objets, décision de Gael du 11/12/2026) : seules la casse et la ponctuation à
        # l'intérieur d'un même nom (`a-b` et `a_b`) les confondent encore.
        collision = _key_collision(objects)
        if collision:
            for source in sorted(group):
                plan.errors.append(
                    CollectError(source=source, cause=KEY_COLLISION, detail=collision)
                )
                plan.statuses[source] = STATUT_ERREUR
            _carry_failed_entries(plan.manifest, previous, group)
            continue
        plan.notes.extend(notes)
        by_source: dict[str, list[str]] = {s: [] for s in group}
        for obj in objects:
            dest = _destination_name(obj.key)
            produced_dest.add(dest)
            plan.writes[dest] = obj.schema
            outputs = [dest]
            # Les fonctions de l'objet (cartographie applicative) : une sortie de
            # plus, suivie comme le schéma (supprimée avec lui, ou seule si
            # l'objet n'a plus de fonction).
            if obj.extend is not None:
                functions = extend_file(obj.key)
                produced_dest.add(functions)
                plan.writes[functions] = obj.extend
                outputs.append(functions)
            for s in obj.sources:
                by_source.setdefault(s, []).extend(outputs)
        for source in sorted(group):
            plan.manifest.entries[source] = TechEntry(
                checksum=checks[source],
                destinations=sorted(set(by_source.get(source, []))),
                branch=branch,
                parser=parser.id,
            )
            plan.statuses[source] = STATUT_TRAITE

    # Comptage ajouts / modifications sur les destinations produites (les objets :
    # un `.extend.yaml` accompagne son schéma, il ne compte pas à part).
    for dest, content in plan.writes.items():
        if not is_schema_name(dest):
            continue
        before = old_dest_content.get(dest)
        if before is None:
            plan.added += 1
        elif before != content:
            plan.modified += 1
        else:
            # Régénéré à l'identique (sortie déterministe) : rien à signaler.
            pass

    # Destinations des sources disparues, et celles qu'une source relue ne produit
    # plus (un objet retiré du fichier, une classe qui n'a plus de méthode) :
    # supprimées si plus aucune source présente ne les produit.
    dead_dests: set[str] = set()
    for source in deleted_sources:
        for dest in previous.entries[source].destinations:
            dead_dests.add(dest)
    for source in regenerated:
        old_entry = previous.entries.get(source)
        new_entry = plan.manifest.entries.get(source)
        if old_entry is not None and new_entry is not None:
            dead_dests |= set(old_entry.destinations) - set(new_entry.destinations)
    for dest in sorted(dead_dests):
        still_used = any(dest in e.destinations for s, e in plan.manifest.entries.items())
        if not still_used and dest in existing_schemas and dest not in produced_dest:
            plan.deletes.append(dest)
            if is_schema_name(dest):
                plan.deleted += 1

    return plan


def schema_index_name(parser_id: str) -> str:
    """Nom du fichier d'index **propre à un plugin** dans `raw/`. Namespacé par
    l'identifiant du plugin : deux parseurs de schémas sur une même source (C# et
    un autre) ne se marchent jamais dessus."""
    return f"manifest-{parser_id}.yaml"


def schema_plugin_run(
    context: PluginContext,
    parser: Parser,
    *,
    index_name: str = "",
    stale: Callable[[TechManifest], set[str]] | None = None,
    keep: frozenset[str] = frozenset(),
) -> PluginResult:
    """Adapte le moteur incrémental de schémas au contrat de plugin : lit l'index
    du plugin et ses sorties `.schema.yaml` dans `raw/`, applique `run_collection`, et
    rend des actions d'écriture (dont l'index régénéré). Les plugins de schémas
    (démo, OpenAPI, C#…) délèguent ici ; chacun garde **son** fichier d'index.

    `stale` (facultatif) : d'après le manifeste précédent, les fichiers à relire bien
    que leur contenu n'ait pas changé — ceux dont le résultat dépend d'un **autre**
    fichier, ajouté, modifié ou disparu (ticket ebc1ff75 : les fichiers d'un objet
    SFDX dont un champ a été supprimé, ou qui nomme un jeu de valeurs modifié). Ils
    sont relus comme s'ils étaient nouveaux.

    `keep` (facultatif) : sources toujours présentes mais non lues cette fois, à
    laisser telles quelles (voir `run_collection`)."""
    index_name = index_name or schema_index_name(parser.id)
    prev_text = context.raw.read_index(index_name)
    previous = parse_tech_manifest(prev_text) if prev_text else TechManifest()
    if stale is not None:
        for source in stale(previous):
            previous.entries.pop(source, None)
    existing = {
        path: content
        for path, content in context.raw.list_outputs().items()
        if is_schema_name(path) or is_extend_name(path)
    }
    plan = run_collection(
        context.contents,
        (parser,),
        previous,
        existing,
        branch=context.branch,
        force=context.force,
        keep=keep,
    )
    writes = [OutputAction(path=dest, content=content) for dest, content in plan.writes.items()]
    writes.append(OutputAction(path=index_name, content=dump_tech_manifest(plan.manifest)))
    return PluginResult(
        writes=writes,
        deletes=list(plan.deletes),
        statuses=dict(plan.statuses),
        errors=[PluginError(source=e.source, cause=e.cause, detail=e.detail) for e in plan.errors],
        added=plan.added,
        modified=plan.modified,
        deleted=plan.deleted,
        unchanged=plan.unchanged,
        read=plan.read,
        retained=plan.retained,
        notes=list(plan.notes),
    )
