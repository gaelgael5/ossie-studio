"""Un type de cartographie, cible du module commun d'import (ticket 49952be0).

Gael : « Il faut la possibilité de pouvoir mettre un système d'intégration pour
alimenter les objets cartographiques. On reprend le même système que pour les
référentiels. » **Une ligne = un objet** du type : le template rend `cle`, `nom`,
`documentation` (facultative), `proprietes` — et, pour un type de relation,
`source` et `cible` (`type/CLÉ`, ou une clé seule si elle n'existe que dans un
type). Le `type` est celui du type visé (pas à écrire dans le template ; s'il y
est, il doit être le même).

Décisions de Gael : comparaison par la **clé** (dans le type importé : deux types
peuvent avoir la même clé, ticket 421832ee), **fusion seulement** (un objet
absent est créé, un objet présent modifié — jamais sa clé, son type, ni la source
ou la cible d'une relation) ; écriture dans le brouillon, tout ou rien, un seul
enregistrement.

**Suppressions** (ticket 6d36073b) : les objets absents du fichier suivent la
stratégie de suppression de l'import (module commun). Un objet est **encore
utilisé** quand une relation qui reste (dans l'état final) le vise, en source ou en
cible — la règle de l'écran (`object_in_use`) ; sa présence dans un modèle ne
retient rien. Les suppressions passent par le service (`space.delete_objects`).

**Validation et écriture** (epic « Primitives MCP — écriture commune par type de document »,
ticket 1612cce4) : la cible est le type de document `carto_objet` du registre. Chaque ligne est
validée par la méthode du validateur de ce type de document — celle de `write_documents`, qui
applique les règles du service (`space.check_batch`) — et écrite par lui ; ses refus
portent le même code et le même message que par MCP. Aucune validation n'est propre
à l'import.

**Valeur absente du référentiel lié** (ticket 43478978) : la ligne n'est pas refusée,
elle est **taguée** (`tags`) ; la personne choisit de la refuser avant d'importer.
L'index des clés des référentiels liés est lu une fois par import (`target_of`).

**Clé calculée dans le template** (epic « Identifiants générés », ticket b2dbad17) : le
template peut appeler `sequence`, `object` et `type` (`key_rules`) — Gael : « on place la
formule dans le template. le reste c est la procedure d'import qui gère ». `type()` rend le
type visé. À l'import, `sequence` tire de vrais numéros ; à l'essai, les compteurs sont en
mémoire (`import_routes`) et rien n'est tiré. Une formule qui échoue est l'erreur de sa
ligne dans la trace (`template_evaluation`, message du ticket 02199190). La règle du type
ne s'applique pas à un import, ni le contrôle d'unicité avec nouvel essai : une ligne qui
donne sa clé garde celle-là. Un template qui n'appelle aucune des trois fonctions est
évalué exactement comme avant (`evaluator` rend None).
"""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from urban_json import FunctionRegistry

from ossie_studio import jslt_sandbox
from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.constraints import TYPE, Constraint, text_of
from ossie_studio.cartographie.diagram import models_by_document
from ossie_studio.cartographie.import_diagnosis import diagnose_endpoints
from ossie_studio.cartographie.key_counters import current_counters
from ossie_studio.cartographie.key_generation import visibility_in_scope
from ossie_studio.cartographie.key_rules import (
    Outcome,
    find_object,
    key_registry,
    run_lines,
    type_record,
    uses_functions,
)
from ossie_studio.cartographie.model import (
    LOCKED_KEY,
    CartoObject,
    is_empty,
    object_path,
    object_ref,
)
from ossie_studio.cartographie.referentiel_links import KeyIndex, absent_values, shown
from ossie_studio.cartographie.space import Cartographie, constraint_index, delete_objects
from ossie_studio.imports.engine import BUDGET, IMPORT_CHUNK_SECONDS, LineEvaluator
from ossie_studio.imports.target import ItemProblem
from ossie_studio.mcp_surface.document_type_imports import check_import, checking_store
from ossie_studio.mcp_surface.document_type_stores import CartoObjectStore
from ossie_studio.mcp_surface.document_types import get_document_type

JOURNAL_TYPE = "carto_import"
DOCUMENT_TYPE = "carto_objet"
IMPORTS_DIR = "cartographie/imports"
# Ce qu'une ligne rend (format du fichier d'un objet, sans le type). Plus de `_key` (ticket
# cbd86bc0) : une ligne qui le rend garde sa forme et la vérification la refuse
# (`document_type_stores.carto_object`), comme une écriture de l'agent.
FIELDS = ("cle", "type", "source", "cible", "nom", "documentation", "proprietes")


def imports_dir(slug: str) -> str:
    return f"{IMPORTS_DIR}/{slug}"


def _lines_sandbox(args: tuple[Any, ...]) -> list[Outcome]:
    """Un tour du template d'un import dans le processus d'évaluation (ticket b2dbad17),
    avec le délai d'un lot d'import ; `SandboxError` remonte à l'import (`engine._evaluated`)."""
    outcomes: list[Outcome] = jslt_sandbox.run("key_records", args, IMPORT_CHUNK_SECONDS)
    return outcomes


# Le moteur des tours : le processus d'évaluation (un test le remplace pour les compter).
lines_runner = _lines_sandbox


def _document(obj: CartoObject, space: Cartographie) -> dict[str, Any]:
    """L'objet tel qu'une ligne le rend, extrémités en `type/CLÉ` quand on les trouve :
    une relation inchangée se compare égale, qu'elle soit écrite en clé seule (forme
    d'avant) ou en `type/CLÉ`."""
    doc = obj.document()
    doc.pop("type", None)
    # Les tags gouvernés (ticket 77a27410) ne viennent pas d'un import et sont gardés à
    # l'écriture (`space.keep_tags`) : hors de la comparaison, sinon tout objet tagué
    # serait compté « modifié », avec ses tags annoncés retirés.
    doc.pop("tags", None)
    # Le verrou de fiche (ticket fb3e6ee5) ne vient pas non plus d'un import et est gardé à
    # l'écriture (`space.keep_lock`) : même raison.
    doc.pop(LOCKED_KEY, None)
    for end in ("source", "cible"):
        if isinstance(doc.get(end), str):
            doc[end] = space.resolve(doc[end]) or doc[end]
    return doc


@dataclass(frozen=True)
class CartoImportTarget:
    space: Cartographie
    slug: str
    cat: Catalog
    # Les clés des référentiels liés au type, lues une fois (None : aucun lien).
    index: KeyIndex | None = None
    # Valeurs admises par les contraintes du type (ticket 1a0b1abb), lues tout de
    # suite dans la vue : (genre, cible) → valeurs, None si la cible ne se lit pas.
    allowed: dict[tuple[str, str], set[str] | None] = field(default_factory=dict)
    # Les modèles qui retiennent chaque document d'objet, lus tout de suite dans la vue
    # de la personne (ticket c2639308) : chemin → [(slug, nom)].
    models: dict[str, list[tuple[str, str]]] = field(default_factory=dict)

    def current(self) -> list[dict[str, Any]]:
        return [_document(o, self.space) for _p, o in self.space.objects_of(self.slug)]

    @property
    def registry(self) -> FunctionRegistry:
        """Le catalogue du template : celui des imports, plus `sequence`, `object` et
        `type` (ticket b2dbad17)."""
        return key_registry()

    def evaluator(self, source: str) -> LineEvaluator | None:
        """L'évaluation d'un template qui appelle `sequence`, `object` ou `type` (ticket
        b2dbad17) : par tours (`key_rules.run_lines`), avec les compteurs et les droits de
        la portée posée par la route (`key_generation.generation_scope` : de vrais numéros
        à l'import, des compteurs en mémoire à l'essai). None : le template n'en appelle
        aucune, il s'évalue exactement comme avant."""
        ctype = self.space.types.get(self.slug)
        if ctype is None or not uses_functions(source):
            return None
        visible = visibility_in_scope(self.space)
        counters = current_counters()
        type_info = type_record(ctype)

        def lines(documents: list[Any]) -> list[tuple[Any, ...]]:
            return run_lines(
                source,
                documents,
                type_info,
                find=lambda key, type_slug: find_object(self.space, key, type_slug, visible),
                counters=counters,
                budget=BUDGET,
                runner=lines_runner,
            )

        return lines

    def normalize(self, item: Any) -> Any:
        """Forme canonique, celle qu'écrirait le fichier : sans documentation ni
        propriétés vides, pour qu'une ligne inchangée se compare égale."""
        if not isinstance(item, dict) or set(item) - set(FIELDS):
            return item
        obj = self._object(item)
        if obj is None:
            return item
        return _document(obj, self.space)

    def _object(self, item: dict[str, Any]) -> CartoObject | None:
        texts = ("cle", "nom", "documentation", "source", "cible", "type")
        if any(item.get(k) is not None and not isinstance(item[k], str) for k in texts):
            return None
        properties = item.get("proprietes")
        if properties is not None and not isinstance(properties, dict):
            return None
        return CartoObject(
            key=str(item.get("cle") or "").strip(),
            type=self.slug,
            name=str(item.get("nom") or "").strip(),
            documentation=str(item.get("documentation") or ""),
            properties={k: v for k, v in (properties or {}).items() if not is_empty(v)},
            source=item.get("source"),
            target=item.get("cible"),
        )

    def _identity(self, item: Any) -> dict[str, Any]:
        key = item.get("cle") if isinstance(item, dict) else None
        return {"type": self.slug, "key": key}

    def check(self, produced: list[Any]) -> list[ItemProblem]:
        entries = [(self._identity(item), item) for item in produced]
        return [
            ItemProblem(r.index, r.code, r.message, r.path, self.label(produced[r.index], r.index))
            for r in check_import(DOCUMENT_TYPE, self.space, entries, space=self.space)
        ]

    def diagnose(self, groups: list[dict[str, Any]], lines: int) -> dict[str, Any] | None:
        """Diagnostic d'ensemble des extrémités introuvables (ticket 94ad0499)."""
        return diagnose_endpoints(self.space, groups, lines)

    def tags(self, produced: list[Any]) -> dict[int, list[dict[str, Any]]]:
        """Les lignes dont une valeur manque au référentiel lié (rang → tags) : la
        propriété, le référentiel et la valeur, pour que la personne décide."""
        links = self.space.links.get(self.slug, []) if self.index is not None else []
        constraints = self.space.constraints.get(self.slug, [])
        if not links and not constraints:
            return {}
        # Une contrainte vers le type importé lui-même admet aussi les clés du fichier.
        own = {str(i.get("cle")) for i in produced if isinstance(i, dict) and i.get("cle")}
        found: dict[int, list[dict[str, Any]]] = {}
        for index, item in enumerate(produced):
            obj = self._object(item) if isinstance(item, dict) else None
            if obj is None:
                continue
            tags = [
                self._tag(a.link.referentiel, a.properties, a.value)
                for a in (absent_values(obj.properties, links, self.index) if self.index else [])
            ]
            for c in constraints:
                value = text_of(obj.properties.get(c.property))
                allowed = self.allowed.get((c.kind, c.target))
                if value is None or allowed is None or value in allowed:
                    continue
                if c.kind == TYPE and c.target == self.slug and value in own:
                    continue
                tags.append(self._constraint_tag(c, value))
            if tags:
                found[index] = tags
        return found

    def _constraint_tag(self, c: Constraint, value: str) -> dict[str, Any]:
        ctype = self.space.types.get(c.target) if c.kind == TYPE else None
        return {
            "code": "property_constraint_unknown",
            "property": c.property,
            "properties": [c.property],
            "referentiel": c.target,
            "title": ctype.title if ctype is not None and ctype.title else c.target,
            "value": value,
        }

    def _tag(self, name: str, properties: list[str], value: tuple[Any, ...]) -> dict[str, Any]:
        info = self.space.referentiels.get(name)
        return {
            "code": "property_referentiel_unknown",
            "property": properties[0],
            "properties": list(properties),
            "referentiel": name,
            "title": info.title if info is not None and info.title else name,
            "value": shown(value),
        }

    def ref(self, item: Any) -> str | None:
        """La fiche d'un objet du type : `type/CLÉ`."""
        key = self.key(item)
        return object_ref(self.slug, str(key)) if key is not None else None

    def in_use(self, produced: list[Any], deleting: set[Hashable]) -> dict[Hashable, list[Any]]:
        """Les objets du lot à supprimer (`deleting`, des clés du type) qu'une
        relation qui reste vise encore, avec ces relations : l'état final est
        l'espace, les objets du fichier mis à jour, sans ceux qu'on supprime."""
        merged = Cartographie(types=self.space.types, objects=dict(self.space.objects))
        for item in produced:
            obj = self._object(item) if isinstance(item, dict) else None
            if obj is not None and obj.key:
                merged.put(object_path(obj.type, obj.key), obj)
        going = {object_ref(self.slug, str(k)) for k in deleting}
        found: dict[Hashable, list[Any]] = {}
        for key in deleting:
            ref = object_ref(self.slug, str(key))
            users = [u for u in merged.users(ref) if u not in going]
            if users:
                found[key] = [self._usage(merged, u, ref) for u in users]
        return found

    def _usage(self, space: Cartographie, relation_ref: str, ref: str) -> dict[str, Any]:
        """Une relation qui vise l'objet, et l'objet à son autre bout (pour les liens
        de la page des éléments gardés)."""
        _path, relation = space.objects[relation_ref]
        source, target = space.ends(relation)
        other_ref = target if source == ref else source
        other = space.find(other_ref)
        rtype = space.types.get(relation.type)
        other_type = space.types.get(other[1].type) if other else None
        return {
            "ref": relation_ref,
            "key": relation.key,
            "name": relation.name,
            "type": relation.type,
            "type_title": rtype.title if rtype else relation.type,
            # La place de l'objet gardé dans la relation.
            "role": "target" if target == ref else "source",
            "other": {
                "ref": other_ref,
                "key": other[1].key if other else None,
                "name": other[1].name if other else None,
                "type_title": other_type.title if other_type else None,
            },
        }

    def models_citing(self, refs: list[str]) -> list[dict[str, Any]]:
        """Les modèles qui citent un objet que l'import va supprimer (`refs`, des
        `type/CLÉ`), chacun nommé une fois avec ces objets (ticket c2639308).

        Un avertissement seulement : la décision du ticket 6d36073b tient, la présence
        dans un modèle ne retient rien. La personne décide en connaissance de cause
        (corriger le fichier, changer la stratégie, ou réparer les modèles ensuite,
        ticket c152f66b) ; on ne réécrit jamais un modèle : rien ne prouve qu'une
        nouvelle clé est l'ancienne."""
        by_model: dict[str, dict[str, Any]] = {}
        for ref in refs:
            type_slug, _sep, key = ref.partition("/")
            for slug, name in self.models.get(object_path(type_slug, key), []):
                entry = by_model.setdefault(slug, {"slug": slug, "name": name, "objects": []})
                entry["objects"].append(ref)
        return sorted(by_model.values(), key=lambda m: (str(m["name"]).lower(), m["slug"]))

    def key(self, item: Any) -> Hashable | None:
        key = item.get("cle") if isinstance(item, dict) else None
        return key if isinstance(key, str) and key else None

    def label(self, item: Any, index: int) -> str:
        key = self.key(item)
        return str(key) if key is not None else f"#{index + 1}"

    def write(self, root: Path, items: list[Any]) -> None:
        """Crée ou modifie, par le validateur du type de document (celui de write_documents), les
        objets qui changent, puis supprime ceux du type absents de `items` (la
        stratégie de suppression les a retenus, ticket 6d36073b). Le lot est
        écrit d'un bloc (ticket eed2dd0d) : la cartographie est lue une fois, et
        une relation qui vise un objet (ou une relation) du lot passe quel que soit
        l'ordre des lignes — l'écriture objet par objet relisait tout trois fois
        par objet et rejouait les refus d'ordre. Tout ou rien."""
        doc_type = get_document_type(DOCUMENT_TYPE)
        store = checking_store(doc_type)
        if not isinstance(store, CartoObjectStore):
            raise TypeError(
                f"le type de document {doc_type.name} n'écrit pas d'objets de cartographie"
            )
        before = {d["cle"]: d for d in self.current()}
        pending = [item for item in items if before.get(item.get("cle")) != item]
        kept = {item.get("cle") for item in items}
        going = [object_ref(self.slug, str(k)) for k in before if k not in kept]
        # `locate(None, …)` : sans relire la cartographie pour vérifier le type,
        # `save_objects` refuse de toute façon un type inconnu (check_object).
        if pending:
            store.write_batch(
                root,
                [
                    (
                        doc_type.locate(None, self._identity(item)),
                        item,
                        object_ref(self.slug, item["cle"]) not in self.space.objects,
                    )
                    for item in pending
                ],
            )
        # Les absents que la stratégie supprime, après les créations et corrections :
        # une relation créée ou gardée par cet import retient son extrémité.
        if going:
            delete_objects(root, going)


def target_of(space: Cartographie, slug: str, root: Path | None = None) -> CartoImportTarget:
    """La cible d'un import du type. `root` : la vue où lire, **tout de suite**, les
    clés des référentiels liés (l'essai et l'import tournent ensuite hors de la vue)."""
    links = space.links.get(slug, [])
    index = None
    if links and root is not None:
        index = KeyIndex(root)
        for link in links:
            index.keys(link.referentiel)
    allowed: dict[tuple[str, str], set[str] | None] = {}
    if root is not None and space.constraints.get(slug):
        cindex = constraint_index(root, space)
        allowed = {
            (c.kind, c.target): cindex.allowed(c.kind, c.target) for c in space.constraints[slug]
        }
    models = models_by_document(root) if root is not None else {}
    return CartoImportTarget(space, slug, catalog(), index, allowed, models)
