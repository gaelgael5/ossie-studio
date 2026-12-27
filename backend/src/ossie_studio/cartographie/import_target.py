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
absent est créé, un objet présent modifié — jamais sa clé ni son type) ; écriture
dans le brouillon, tout ou rien, un seul enregistrement.

**Relation dont la source ou la cible change** (ticket 91d9830f, Gael 11/12/2026 :
« Remplacer le flux » ; « puisque le fichier fait foi ») : elle est **remplacée** sous la
même clé (nom, propriétés et bouts de la ligne), comptée « remplacée » à l'essai
(`replaces`). Seul l'import le permet (`replace_ends`) : la fiche et l'agent gardent la
règle des bouts figés. Une relation **encore utilisée** (dessinée dans un modèle, citée
par une autre relation) est gardée et la ligne est en erreur (`_replacement_problems`).

**Forcer** (ticket 976a3dc3, Gael 14/12/2026 : « quand c'est un import il faut plutôt
demander si on veut forcer la modification ») : la personne coche « forcer » ligne par
ligne, ou « Tout forcer », dans le résultat de l'essai ; l'essai et l'import reçoivent les
clés de ces relations (`with_forced`), qui sont alors remplacées comme une relation non
utilisée. Rien n'est forcé sans ce geste. Les modèles ne sont pas touchés : ils gardent
l'ancien trait et le signalent à l'ouverture (`vanished.CAUSE_ENDS`). Le forçage vit dans
cette cible seulement : la fiche et l'agent passent par `space.check_batch` sans
`replace_ends`, où les bouts restent figés quoi qu'on leur envoie.

**Suppressions** (ticket 6d36073b) : les objets absents du fichier suivent la
stratégie de suppression de l'import (module commun). Un objet est **encore
utilisé** quand une relation qui reste (dans l'état final) le vise, en source ou en
cible — la règle de l'écran (`object_in_use`) ; sa présence dans un modèle ne
retient rien. Les suppressions passent par le service (`space.delete_objects`).

**Validation et écriture** (epic « Primitives MCP — écriture commune par type de document »,
ticket 1612cce4) : la cible est le type de document `carto_objet` du registre. Chaque ligne est
validée par la méthode du validateur de ce type de document — celle de `write_documents`, qui
applique les règles du service (`space.check_batch`) — et écrite par lui ; ses refus
portent le même code et le même message que par MCP. Seul réglage propre à l'import :
les bouts d'une relation peuvent changer (ticket 91d9830f, ci-dessus).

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

**Identifiants de dédoublonnage** (ticket 468a71e0, Gael : « quand ca match avec un item
de dédoublonage, on identifie que c est le meme item. il ne peut pas y avoir d'item en
double ») : réglés par import (`ImportDeclaration.dedup`, posés par `with_dedup`), ils
ne produisent **que des erreurs** (`_dedup_problems`). Une ligne valide ne retrouve donc
jamais que l'objet de même clé, et le moteur commun, qui compare par la clé, reste juste
sans changer pour les référentiels.
"""

from __future__ import annotations

import json
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, ClassVar

from urban_json import FunctionRegistry

from ossie_studio import jslt_sandbox
from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.computed import KEY as COMPUTED_KEY_FIELD
from ossie_studio.cartographie.constraints import TYPE, Constraint, text_of
from ossie_studio.cartographie.diagram import models_by_document
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.import_diagnosis import diagnose_endpoints
from ossie_studio.cartographie.key_counters import current_counters
from ossie_studio.cartographie.key_generation import attempts_for, visibility_in_scope
from ossie_studio.cartographie.key_rules import (
    Outcome,
    TakenKeys,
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
from ossie_studio.cartographie.space import (
    Cartographie,
    changed_ends,
    constraint_index,
    delete_objects,
    settle_objects,
)
from ossie_studio.imports.declaration import DedupIdentifier
from ossie_studio.imports.engine import BUDGET, IMPORT_CHUNK_SECONDS, LineEvaluator
from ossie_studio.imports.target import ItemProblem
from ossie_studio.mcp_surface.document_type_imports import check_import, checking_store
from ossie_studio.mcp_surface.document_type_stores import CartoObjectStore
from ossie_studio.mcp_surface.document_types import get_document_type
from ossie_studio.mcp_surface.write_errors import translate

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


# Les champs d'un identifiant de dédoublonnage lus à la racine d'un objet ; tout autre
# champ est une propriété du type (ticket 468a71e0 : « parmi nom, source, cible et les
# propriétés du type »).
DEDUP_BASE_FIELDS = ("nom", "source", "cible")
# Codes des erreurs de dédoublonnage (une ligne en erreur n'est pas importée).
DEDUP_KEY_DIFFERS = "import_dedup_key_differs"
DEDUP_SEVERAL = "import_dedup_several"
DEDUP_DUPLICATE = "import_dedup_duplicate"
# Relation dont un bout change mais encore utilisée : pas remplacée (ticket 91d9830f).
RELATION_ENDS_IN_USE = "import_relation_ends_in_use"


def _dedup_value(doc: dict[str, Any], name: str) -> str | None:
    """La valeur d'un champ, en texte comparable ; None si elle est vide.

    Comparaison **exacte** (décision de Gael, ticket 468a71e0 : « au caractère près ») :
    aucune mise en minuscules ni retrait d'accents. Le texte JSON garde le type, car
    l'égalité de Python confond `1`, `1.0` et `True`, et `"1"` ne doit pas valoir `1`.
    Une valeur vide, ou faite d'espaces, rend None : « deux valeurs vides ne prouvent
    pas que c'est le même objet »."""
    if name in DEDUP_BASE_FIELDS:
        value = doc.get(name)
    else:
        properties = doc.get("proprietes")
        value = properties.get(name) if isinstance(properties, dict) else None
    if is_empty(value) or (isinstance(value, str) and not value.strip()):
        return None
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _signature(doc: dict[str, Any], identifier: DedupIdentifier) -> tuple[str, ...] | None:
    """Les valeurs d'un identifiant pour un objet ou une ligne ; None si l'un de ses
    champs est vide : l'identifiant ne s'applique pas (ticket 468a71e0)."""
    values: list[str] = []
    for name in identifier.fields:
        value = _dedup_value(doc, name)
        if value is None:
            return None
        values.append(value)
    return tuple(values)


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
    # Les identifiants de dédoublonnage de l'import en cours (ticket 468a71e0) ; vide :
    # comparaison par la clé seule, comme avant.
    dedup: tuple[DedupIdentifier, ...] = ()
    # Les clés des relations que la personne force (ticket 976a3dc3) : désignées par leur
    # clé et non par leur ligne, car la cascade de `engine.transform` rappelle `check` sur
    # les lignes restantes, aux rangs décalés, et « Importer un fichier… » peut envoyer un
    # autre fichier que celui de l'essai.
    forced: frozenset[str] = frozenset()
    # Le code d'erreur qu'une case « forcer » lève (le compte rendu liste ces lignes à part).
    forceable: ClassVar[str] = RELATION_ENDS_IN_USE

    def with_dedup(self, identifiers: tuple[DedupIdentifier, ...]) -> CartoImportTarget:
        """La même cible, avec les identifiants d'un import : la cible se construit par
        type (`target_of`), les identifiants se règlent par import."""
        return replace(self, dedup=tuple(identifiers))

    def with_forced(self, keys: Iterable[str]) -> CartoImportTarget:
        """La même cible, avec les relations forcées par la personne pour cet essai ou
        cet import (ticket 976a3dc3), posées comme les identifiants de dédoublonnage."""
        return replace(self, forced=frozenset(keys))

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
        # Une clé tirée déjà prise dans le type passe au numéro libre suivant (décision de
        # Gael du 11/12/2026, `de668dcc` point 2) : autant de sauts que de clés prises.
        existing = sum(1 for _ in self.space.objects_of(self.slug))
        taken = TakenKeys(
            key_of=self._key_text,
            is_taken=lambda key: object_ref(self.slug, key) in self.space.objects,
            limit=attempts_for(existing),
        )

        def lines(documents: list[Any]) -> list[tuple[Any, ...]]:
            return run_lines(
                source,
                documents,
                type_info,
                find=lambda key, type_slug: find_object(self.space, key, type_slug, visible),
                counters=counters,
                budget=BUDGET,
                runner=lines_runner,
                taken=taken,
            )

        return lines

    @staticmethod
    def _key_text(item: Any) -> str | None:
        """La clé d'une ligne produite, telle que l'import l'écrira (`_object`)."""
        key = item.get("cle") if isinstance(item, dict) else None
        return key.strip() or None if isinstance(key, str) else None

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

    def _key_computed(self) -> bool:
        """La clé des objets du type peut-elle être calculée (règle du type, ou d'un couple
        de types pour un type de relation) ?"""
        if any(c.property == COMPUTED_KEY_FIELD for c in self.space.computed.get(self.slug, [])):
            return True
        return any(
            r.relation == self.slug and r.property == COMPUTED_KEY_FIELD
            for rules in self.space.relation_computed.values()
            for r in rules
        )

    def _settled(self, item: Any) -> bool:
        """La ligne a-t-elle la forme qui permet de calculer sa clé (`settle`) ?"""
        return (
            isinstance(item, dict)
            and not set(item) - set(FIELDS)
            and self._object(item) is not None
        )

    def settle(self, produced: list[Any]) -> tuple[list[Any], list[ItemProblem]]:
        """Chaque ligne sous sa clé définitive (cause commune n° 5, ticket b9423b1a), par le
        point commun du service (`space.settle_objects`) : une clé calculée par le type
        remplace la `cle` de la ligne, avec les autres champs calculés. L'essai, le plan de
        suppression et l'écriture comparent alors une ligne et un objet existant par la clé
        que l'objet porte une fois écrit : un fichier réimporté sans changement ne crée,
        ne modifie et ne supprime rien (bug C2, où il vidait le type).

        Une ligne en échec de calcul est en erreur, nommée comme par `write_documents` ;
        si c'est sa clé qui n'a pas pu être calculée, on ne sait pas quel objet elle visait
        et aucun absent n'est supprimé (`ItemProblem.unkeyed`). Une ligne d'une autre forme
        reste telle quelle : `check` la refuse."""
        ranks: list[int] = []
        objects: list[CartoObject] = []
        for index, item in enumerate(produced):
            obj = self._object(item) if self._settled(item) else None
            if obj is not None:
                ranks.append(index)
                objects.append(obj)
        if not objects:
            return produced, []
        out = list(produced)
        problems: list[ItemProblem] = []
        doc_type = get_document_type(DOCUMENT_TYPE)
        settled = settle_objects(self.space, [(obj, None) for obj in objects])
        for index, done in zip(ranks, settled, strict=True):
            unkeyed = any(p.field == COMPUTED_KEY_FIELD for p in done.problems)
            if not unkeyed:
                out[index] = _document(done.obj, self.space)
            if not done.problems:
                continue
            label = self.label(out[index], index)
            refusals = translate(
                CartographieError("object_invalid", problems=done.problems),
                base="$",
                content_path="$",
                content=out[index],
                standard=doc_type.standard,
                space=self.space,
            )
            problems.extend(
                ItemProblem(index, r.code, r.message, r.path, label, unkeyed=unkeyed)
                for r in refusals
            )
        return out, problems

    def _identity(self, item: Any) -> dict[str, Any]:
        key = item.get("cle") if isinstance(item, dict) else None
        return {"type": self.slug, "key": key}

    def check(self, produced: list[Any]) -> list[ItemProblem]:
        entries = [(self._identity(item), item) for item in produced]
        # Les bouts d'une relation peuvent changer à l'import (ticket 91d9830f) : la
        # relation est remplacée. Le refus d'une relation encore utilisée est le nôtre
        # (`_replacement_problems`), pas celui des bouts figés de l'agent.
        # Les lignes portent déjà leur clé définitive (`settle`) : pas de second calcul.
        check = partial(_store().check, replace_ends=True, settled=True)
        refusals = check_import(DOCUMENT_TYPE, self.space, entries, space=self.space, check=check)
        # Une ligne d'une autre forme n'a pas pu recevoir sa clé définitive (`settle`) : pour
        # un type dont la clé est calculée, on ne sait pas quel objet elle visait.
        computed_key = self._key_computed()
        return (
            [
                ItemProblem(
                    r.index,
                    r.code,
                    r.message,
                    r.path,
                    self.label(produced[r.index], r.index),
                    unkeyed=computed_key and not self._settled(produced[r.index]),
                )
                for r in refusals
            ]
            + self._dedup_problems(produced)
            + self._replacement_problems(produced)
        )

    def replaces(self, before: Any, value: Any) -> bool:
        """La ligne `value` remplace-t-elle la relation actuelle `before` (même clé, une
        source ou une cible différente) ? Le compte rendu la compte alors « remplacée »
        et non « modifiée » (ticket 91d9830f : « pour que la personne les voie avant
        d'importer »). Même comparaison que l'écriture (`space.changed_ends`)."""
        if not isinstance(before, dict) or not isinstance(value, dict):
            return False
        obj = self._object(value)
        existing = self.space.objects.get(object_ref(self.slug, str(before.get("cle"))))
        if obj is None or existing is None:
            return False
        return bool(changed_ends(self.space, existing[1], self.space, obj))

    def _replacement_problems(self, produced: list[Any]) -> list[ItemProblem]:
        """Les lignes qui remplaceraient une relation **encore utilisée** : dessinée dans
        un modèle, ou citée (en source ou en cible) par une autre relation de l'état
        final (l'espace et les lignes). Décision de Gael (ticket 91d9830f) : « Une
        relation encore utilisée (dessinée dans un modèle, citée par une autre relation)
        est gardée et signalée, comme aujourd'hui un élément encore utilisé que l'import
        devrait supprimer ». La ligne est en erreur : la relation n'est pas touchée, et
        la stratégie de suppression ne la supprime pas (`line_in_error`).

        Contrairement à la suppression d'un absent (ticket 6d36073b, où la présence dans
        un modèle ne retient rien), le modèle retient ici : le ticket le demande, un
        trait dessiné entre deux boîtes changerait de bouts sans que le dessin suive.
        Une relation citante que le même import supprimerait retient quand même :
        prudence, le plan de suppression se calcule après la validation.

        Une relation forcée par la personne (`forced`, ticket 976a3dc3) n'est pas en
        erreur : elle est remplacée, et listée par `forced_lines`."""
        return [
            ItemProblem(index, RELATION_ENDS_IN_USE, message, field, key)
            for index, key, field, message in self._ends_in_use(produced)
            if key not in self.forced
        ]

    def forced_lines(self, produced: list[Any]) -> dict[int, dict[str, Any]]:
        """Les lignes forcées qui seraient sinon en erreur (rang → clé, bout, message) :
        le compte rendu les garde dans le bloc des relations encore utilisées, case
        cochée, pour que la personne puisse la décocher (ticket 976a3dc3)."""
        if not self.forced:
            return {}
        return {
            index: {"key": key, "field": field, "message": message}
            for index, key, field, message in self._ends_in_use(produced)
            if key in self.forced
        }

    def _ends_in_use(self, produced: list[Any]) -> list[tuple[int, str, str, str]]:
        """(rang, clé, premier bout qui change, message) de chaque ligne qui remplacerait
        une relation encore utilisée, forcée ou non (voir `_replacement_problems`)."""
        merged = Cartographie(types=self.space.types, objects=dict(self.space.objects))
        lines: list[tuple[int, CartoObject]] = []
        for index, item in enumerate(produced):
            obj = self._object(item) if isinstance(item, dict) else None
            if obj is not None and obj.key:
                merged.put(object_path(obj.type, obj.key), obj)
                lines.append((index, obj))
        found: list[tuple[int, str, str, str]] = []
        for index, obj in lines:
            existing = self.space.objects.get(obj.ref)
            if existing is None:
                continue
            changes = changed_ends(self.space, existing[1], merged, obj)
            if not changes:
                continue
            models = [name for _slug, name in self.models.get(existing[0], [])]
            users = [u for u in merged.users(obj.ref) if u != obj.ref]
            if not models and not users:
                continue
            message = self._in_use_message(obj.key, changes, models, users)
            found.append((index, obj.key, changes[0][0], message))
        return found

    @staticmethod
    def _in_use_message(
        key: str,
        changes: list[tuple[str, str | None, str | None]],
        models: list[str],
        users: list[str],
    ) -> str:
        """Le message du ticket 976a3dc3, qui remplace « FLX-0101 : cible actuelle …,
        le fichier donne … ; dessinée dans le modèle … » (91d9830f), jugé peu clair par
        Gael : « pourquoi refuse-t-il de le mettre à jour ? ». Il dit, dans l'ordre, ce
        que le fichier change, pourquoi l'import s'arrête sur cette ligne, et comment la
        remplacer quand même :

        « Le fichier déplace la cible de FLX-0101 de application/TRESO vers
        application/CRM. L'import ne la remplace pas : elle est dessinée dans le modèle
        Virements, dont le trait relie encore l'ancienne cible. Cochez « forcer » pour la
        remplacer quand même : les modèles garderont l'ancien trait, à corriger à la
        main. »"""
        moves = " et ".join(
            f"la {end} de {key} de {old or '(aucune)'} vers {new or '(aucune)'}"
            if index == 0
            else f"sa {end} de {old or '(aucune)'} vers {new or '(aucune)'}"
            for index, (end, old, new) in enumerate(changes)
        )
        if len(changes) == 1:
            former = f"l'ancienne {changes[0][0]}"
        else:
            former = "les anciens bouts"
        reasons: list[str] = []
        if models:
            if len(models) == 1:
                reasons.append(
                    f"dessinée dans le modèle {models[0]}, dont le trait relie encore {former}"
                )
            else:
                reasons.append(
                    f"dessinée dans les modèles {', '.join(models)}, dont le trait relie "
                    f"encore {former}"
                )
        if users:
            word = "la relation" if len(users) == 1 else "les relations"
            reasons.append(f"citée par {word} {', '.join(users)}")
        if models:
            outcome = "les modèles garderont l'ancien trait, à corriger à la main"
        else:
            # La citation vise la clé, qui ne change pas : elle reste valide (critère 5).
            outcome = "la citation vise sa clé et reste valide"
        return (
            f"Le fichier déplace {moves}. L'import ne la remplace pas : elle est "
            f"{', et '.join(reasons)}. Cochez « forcer » pour la remplacer quand même : "
            f"{outcome}."
        )

    def _dedup_problems(self, produced: list[Any]) -> list[ItemProblem]:
        """Les lignes refusées par la règle d'identité du ticket 468a71e0 : une ligne est
        l'objet existant de même clé **ou** celui dont, pour un identifiant, tous les
        champs sont égaux. Erreur (la ligne n'est pas importée) quand :

        - elle retrouve par un identifiant un seul objet, dont la clé diffère de la sienne
          (décision 3 de Gael : « Signaler en erreur » ; changer la clé d'un objet
          existant est interdit) ;
        - elle retrouve plusieurs objets (sa clé et un identifiant, ou deux identifiants) ;
        - une autre ligne du fichier, de clé différente, a les mêmes valeurs pour un
          identifiant (« il ne peut pas y avoir d'item en double ») ; deux lignes de même
          clé sont déjà refusées par l'écriture commune (`key_duplicate`).

        Les rangs sont ceux de `produced` : le moteur rappelle `check` sur les lignes
        restantes après en avoir écarté (cascade)."""
        if not self.dedup:
            return []
        existing = {d["cle"]: d for d in self.current() if isinstance(d.get("cle"), str)}
        # Valeurs d'un identifiant → clés des objets qui les ont : une liste, car deux
        # objets existants peuvent déjà être en double (critère 5 du ticket).
        indexes: list[dict[tuple[str, ...], list[str]]] = []
        for identifier in self.dedup:
            index: dict[tuple[str, ...], list[str]] = {}
            for key, doc in existing.items():
                signature = _signature(doc, identifier)
                if signature is not None:
                    index.setdefault(signature, []).append(key)
            indexes.append(index)
        lines: list[tuple[int, str, dict[str, Any]]] = []
        for i, item in enumerate(produced):
            key = self.key(item)
            if isinstance(key, str):
                lines.append((i, key, item))
        problems: list[ItemProblem] = []
        for i, key, item in lines:
            problem = self._existing_match(i, key, item, existing, indexes)
            if problem is not None:
                problems.append(problem)
        return problems + self._file_duplicates(lines)

    def _existing_match(
        self,
        index: int,
        key: str,
        item: dict[str, Any],
        existing: dict[str, dict[str, Any]],
        indexes: list[dict[tuple[str, ...], list[str]]],
    ) -> ItemProblem | None:
        # Objet trouvé → par quoi : None pour la clé, sinon le nom de l'identifiant.
        found: dict[str, list[str | None]] = {}
        if key in existing:
            found[key] = [None]
        for identifier, by_values in zip(self.dedup, indexes, strict=True):
            signature = _signature(item, identifier)
            for other in by_values.get(signature, []) if signature is not None else []:
                found.setdefault(other, []).append(identifier.name)
        if all(k == key for k in found):
            return None  # nouvelle ligne, ou l'objet de même clé : comme avant
        names = [n for ways in found.values() for n in ways if n is not None]
        objects = tuple(self._object_payload(k, existing[k], found[k]) for k in found)
        if len(found) == 1:
            [other] = found
            name = names[0]
            message = (
                f"Même objet que {self._shown(other, existing[other])} par l'identifiant "
                f"« {name} » ({self._fields_of(name)}), mais la clé calculée {key} "
                "diffère : la clé d'un objet existant ne change pas."
            )
            return ItemProblem(index, DEDUP_KEY_DIFFERS, message, name, key, objects)
        listed = ", ".join(
            f"{self._shown(k, existing[k])} ({self._ways(ways)})" for k, ways in found.items()
        )
        message = (
            f"La ligne correspond à plusieurs objets existants : {listed}. "
            "Il ne peut pas y avoir d'objet en double."
        )
        return ItemProblem(index, DEDUP_SEVERAL, message, names[0], key, objects)

    def _file_duplicates(self, lines: list[tuple[int, str, dict[str, Any]]]) -> list[ItemProblem]:
        """Les lignes qui ont, pour un identifiant, les mêmes valeurs qu'une ligne de clé
        différente : erreur sur chacune (critère 4), une fois par ligne et par
        identifiant, en nommant les autres lignes."""
        problems: list[ItemProblem] = []
        for identifier in self.dedup:
            groups: dict[tuple[str, ...], list[tuple[int, str]]] = {}
            for i, key, item in lines:
                signature = _signature(item, identifier)
                if signature is not None:
                    groups.setdefault(signature, []).append((i, key))
            for group in groups.values():
                for i, key in group:
                    others = sorted({k for _j, k in group if k != key})
                    if not others:
                        continue
                    message = (
                        f"Même identifiant « {identifier.name} » "
                        f"({', '.join(identifier.fields)}) que la ligne de clé "
                        f"{', '.join(others)} du fichier : il ne peut pas y avoir "
                        "d'objet en double."
                    )
                    problems.append(ItemProblem(i, DEDUP_DUPLICATE, message, identifier.name, key))
        return problems

    def _fields_of(self, name: str) -> str:
        identifier = next(i for i in self.dedup if i.name == name)
        return ", ".join(identifier.fields)

    @staticmethod
    def _ways(ways: list[str | None]) -> str:
        return ", ".join("par sa clé" if w is None else f"identifiant « {w} »" for w in ways)

    @staticmethod
    def _shown(key: str, doc: dict[str, Any]) -> str:
        name = doc.get("nom")
        return f"{key} ({name})" if name and name != key else key

    def _object_payload(
        self, key: str, doc: dict[str, Any], ways: list[str | None]
    ) -> dict[str, Any]:
        """Un objet existant en cause, tel que le compte rendu le liste avec son bouton
        « Supprimer » : type, clé, nom, fiche, et par quoi la ligne l'a retrouvé."""
        ctype = self.space.types.get(self.slug)
        return {
            "key": key,
            "ref": object_ref(self.slug, key),
            "type": self.slug,
            "type_title": ctype.title if ctype is not None and ctype.title else self.slug,
            "name": doc.get("nom") or "",
            "by": [w for w in ways if w is not None],
            "by_key": None in ways,
        }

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
        store = _store()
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
                # Comme l'essai (`check`) : une relation dont un bout change est remplacée
                # (ticket 91d9830f), réécrite au même chemin.
                replace_ends=True,
                # Les lignes portent leur clé définitive (`settle`, ticket b9423b1a).
                settled=True,
            )
        # Les absents que la stratégie supprime, après les créations et corrections :
        # une relation créée ou gardée par cet import retient son extrémité.
        if going:
            delete_objects(root, going)


def _store() -> CartoObjectStore:
    """Le validateur du type de document `carto_objet`, celui de write_documents."""
    doc_type = get_document_type(DOCUMENT_TYPE)
    store = checking_store(doc_type)
    if not isinstance(store, CartoObjectStore):
        raise TypeError(f"le type de document {doc_type.name} n'écrit pas d'objets de cartographie")
    return store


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
