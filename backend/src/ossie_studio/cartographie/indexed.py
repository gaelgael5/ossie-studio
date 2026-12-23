"""La cartographie vue par l'index des documents (ticket 06171fd3, epic « Index des
documents et validation avant publication ») : types et objets lus dans l'index, sans
parcourir le dépôt.

L'index garde ce que le service de la cartographie lit d'un type et d'un objet
(`parse_type`, `parse_object`, aux chemins que lit `read_cartographie`, voir
`doc_index/extract.py`). Mêmes règles que `read_cartographie` et `Cartographie` :
- un fichier illisible est ignoré ;
- la première occurrence d'un identifiant `type/CLÉ` l'emporte (ordre des chemins) ;
- une extrémité écrite en clé seule se résout si un seul type porte cette clé.

« Qui utilise cet objet » (`users_from_index`) se calcule par recherche inverse sur les
références sortantes de l'index : seules les relations qui citent l'objet sont lues. Une
recherche par relation (`partial`, ticket 35cfae90) lit de même la seule partie de la
cartographie qu'elle consulte.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import asyncpg

from ossie_studio.cartographie.format import FORMAT_PATH, effective_details
from ossie_studio.cartographie.model import OBJECTS_DIR, details_value, object_ref, split_ref
from ossie_studio.cartographie.summary import DOCUMENTATION
from ossie_studio.doc_index import search
from ossie_studio.doc_index.extract import ANY_TYPE, doc_key
from ossie_studio.doc_index.search import IndexedDoc, Snapshot
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.repo_files import decoded_text, text_facts

CARTO_TYPES = ("carto_type", "carto_objet")
TEXT_FACT = "carto_text"
PROCESS_FACT = "process"
DECISION_FACT = "decision"
SEQUENCE_FACT = "sequence_text"
# Les sortes de lien permises écrites dans le fichier d'extension d'un type (ticket 8349628a).
ALLOWED_LINKS_FACT = "liens_permis"


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """Ce que l'index garde des fichiers que lisent les listes des modèles, graphiques,
    règles et processus (ticket 3ad04bfc) ; None pour les autres fichiers.

    - un modèle, son graphique, un fichier de règles : leur texte (`carto_text`). Leurs
      problèmes dépendent de toute la cartographie : ils se calculent à la lecture ;
    - un processus BPMN : ce que sa liste en montre (`process`, `process_summary`) ;
    - une décision DMN : de même (`decision`, `decision_summary`, ticket 970e183d) ;
    - les deux fichiers d'une séquence, le diagramme et son annexe : leur texte exact
      (`sequence_text`, ticket b81d7bf6 ; None s'il n'est pas en UTF-8). Ce que la liste
      en montre dépend des deux fichiers, et sa version est l'empreinte des deux fichiers
      tels quels (`document_type_stores.sequence_content`) : les fins de ligne restent
      celles du fichier ;
    - un objet (ticket c56a976a) : le texte utile de sa description (`glossary_text`,
      `definitions.matching`), où l'on repère les termes du glossaire à la lecture
      (« Employé dans » de la fiche d'une définition) ; rien sans description, ni pour
      un objet illisible."""
    from ossie_studio.cartographie.decision import (
        DECISION_SUFFIX,
        DECISIONS_DIR,
        decision_summary,
    )
    from ossie_studio.cartographie.diagram import (
        GRAPHIC_SUFFIX,
        MODEL_SUFFIX,
        MODELS_DIR,
        RULES_DIR,
        RULES_SUFFIX,
    )
    from ossie_studio.cartographie.process import PROCESS_SUFFIX, PROCESSES_DIR, process_summary
    from ossie_studio.cartographie.sequence import ANNEX_SUFFIX, SEQUENCE_SUFFIX, SEQUENCES_DIR

    folder, _, name = path.rpartition("/")
    if folder == MODELS_DIR and name.endswith((MODEL_SUFFIX, GRAPHIC_SUFFIX)):
        return text_facts(TEXT_FACT, data)
    if path.startswith(f"{RULES_DIR}/") and path.endswith(RULES_SUFFIX):
        return text_facts(TEXT_FACT, data)
    if folder == PROCESSES_DIR and name.endswith(PROCESS_SUFFIX):
        try:
            text = decoded_text(data)
        except UnicodeDecodeError:
            return {PROCESS_FACT: {"readable": False}}
        return {PROCESS_FACT: process_summary(text)}
    # Une décision DMN (ticket 970e183d) : ce que sa liste en montre.
    if folder == DECISIONS_DIR and name.endswith(DECISION_SUFFIX):
        try:
            text = decoded_text(data)
        except UnicodeDecodeError:
            return {DECISION_FACT: {"readable": False}}
        return {DECISION_FACT: decision_summary(text)}
    # Une séquence (ticket b81d7bf6) : le texte exact de ses deux fichiers.
    if folder == SEQUENCES_DIR and name.endswith((SEQUENCE_SUFFIX, ANNEX_SUFFIX)):
        try:
            return {SEQUENCE_FACT: data.decode("utf-8")}
        except UnicodeDecodeError:
            return {SEQUENCE_FACT: None}
    if is_object_file(path):
        return _description_facts(data)
    if is_type_extend_file(path):
        return {ALLOWED_LINKS_FACT: _allowed_facts(data)}
    return None


def is_type_extend_file(path: str) -> bool:
    """`cartographie/types/<slug>.extend.yaml` : le fichier d'extension d'un type."""
    from ossie_studio.cartographie.model import TYPES_DIR
    from ossie_studio.cartographie.referentiel_links import EXTEND_SUFFIX

    folder, _, name = path.rpartition("/")
    return folder == TYPES_DIR and name.endswith(EXTEND_SUFFIX) and name != EXTEND_SUFFIX


def type_slug_of_extend(path: str) -> str:
    from ossie_studio.cartographie.referentiel_links import EXTEND_SUFFIX

    return path.rpartition("/")[2].removesuffix(EXTEND_SUFFIX)


def _allowed_facts(data: bytes) -> list[str]:
    """Comme `read_extend` puis `allowed_list` : illisible, aucune sorte."""
    from ossie_studio.cartographie.object_links import allowed_list
    from ossie_studio.parsers.conventions import SchemaReadError, load_schema

    try:
        content = load_schema(decoded_text(data))
    except (SchemaReadError, UnicodeDecodeError):
        return []
    return allowed_list(content) if isinstance(content, dict) else []


def is_object_file(path: str) -> bool:
    """`cartographie/objets/<type>/<fichier>.yaml` : un objet, au chemin que lit
    `read_cartographie` (et que reconnaît l'index, `doc_index/extract.py`)."""
    parts = path.split("/")
    return (
        len(parts) == 4
        and f"{parts[0]}/{parts[1]}" == OBJECTS_DIR
        and parts[3].endswith(".yaml")
        and len(parts[3]) > len(".yaml")
    )


def _description_facts(data: bytes) -> dict[str, Any] | None:
    """Le texte utile de la description d'un objet (ticket c56a976a) ; None sans
    description ou pour un objet illisible."""
    from ossie_studio.cartographie.errors import CartographieError
    from ossie_studio.cartographie.model import parse_object
    from ossie_studio.definitions.matching import text_facts as glossary_facts

    try:
        documentation = parse_object(decoded_text(data)).documentation
    except (CartographieError, UnicodeDecodeError):
        return None
    return glossary_facts(documentation) or None


@dataclass(frozen=True)
class IndexedObject:
    path: str
    blob: str
    key: str
    type: str
    name: str
    source: str | None
    target: str | None
    excerpt: str = ""
    properties: tuple[dict[str, str], ...] = ()
    tags: tuple[str, ...] = ()  # ticket 77a27410
    # Le texte de la documentation et de chaque propriété renseignée (`summary.searchable_texts`).
    texts: tuple[tuple[str, str], ...] = ()

    def searchable_text(self, indexed: Iterable[str]) -> str:
        """Le texte intégral cherché : la documentation, les propriétés `indexed` du type et
        les tags. Les tags (ticket feb1dd99) : un objet tagué « finance » se trouve en tapant
        « finance » ; l'index les garde déjà pour les badges, rien n'est à réindexer."""
        wanted = {DOCUMENTATION, *indexed}
        texts = [text for name, text in self.texts if name in wanted]
        return " ".join([*texts, *self.tags])

    @property
    def ref(self) -> str:
        return object_ref(self.type, self.key)

    @property
    def is_relation(self) -> bool:
        return self.source is not None or self.target is not None


def indexed_object(doc: IndexedDoc) -> IndexedObject | None:
    """L'objet que le service de la cartographie lit dans ce fichier ; None s'il est
    illisible."""
    found = doc.fields.get("object")
    if doc.document_type != "carto_objet" or not doc.fields.get("readable"):
        return None
    if not isinstance(found, dict):
        return None
    return IndexedObject(
        doc.path,
        doc.blob,
        str(found.get("key") or ""),
        str(found.get("type") or ""),
        str(found.get("name") or ""),
        found.get("source"),
        found.get("cible"),
        str(found.get("excerpt") or ""),
        tuple(found.get("properties") or ()),
        tuple(str(t) for t in found.get("tags") or ()),
        _texts(found.get("texts")),
    )


def _texts(value: Any) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, dict):
        return ()
    return tuple((str(k), v) for k, v in value.items() if isinstance(v, str))


class IndexedCartographie:
    """Les types et objets lisibles d'une vue, rangés comme `Cartographie`."""

    def __init__(self, snap: Snapshot, *, migrated: bool = False) -> None:
        # La vue porte le repère de format (ticket 2b16e67b), comme `Cartographie`.
        self.migrated = migrated
        self.types: dict[str, dict[str, Any]] = {}
        # La version (empreinte Git) du fichier de chaque type.
        self.type_versions: dict[str, str] = {}
        for doc in snap.of("carto_type"):
            if doc.fields.get("readable"):
                slug = str(doc.identity.get("slug"))
                self.types[slug] = doc.fields
                self.type_versions[slug] = doc.blob
        # Les liens permis de chaque type, lus dans les faits de son fichier d'extension
        # (ticket 8349628a) ; un type sans fichier n'en a aucun.
        self.allowed_links: dict[str, list[str]] = {}
        for path, (_blob, facts) in snap.files.items():
            if is_type_extend_file(path) and isinstance(facts, dict):
                found = facts.get(ALLOWED_LINKS_FACT)
                if isinstance(found, list):
                    self.allowed_links[type_slug_of_extend(path)] = [str(k) for k in found]
        self.objects: dict[str, IndexedObject] = {}
        self._keys: dict[str, list[str]] = {}
        self._users: dict[str, list[str]] | None = None
        for doc in snap.of("carto_objet"):
            obj = indexed_object(doc)
            if obj is not None and obj.ref not in self.objects:
                self._keys.setdefault(obj.key, []).append(obj.ref)
                self.objects[obj.ref] = obj

    def resolve(self, value: str | None) -> str | None:
        """Comme `Cartographie.resolve`."""
        if not value:
            return None
        type_slug, key = split_ref(value)
        if type_slug is not None:
            return value if value in self.objects else None
        refs = self._keys.get(key, [])
        return refs[0] if len(refs) == 1 else None

    def find(self, value: str | None) -> tuple[str, IndexedObject] | None:
        """Comme `Cartographie.find` : (chemin, objet) que désigne `value`."""
        ref = self.resolve(value)
        if ref is None:
            return None
        found = self.objects[ref]
        return found.path, found

    def archimate_of(self, type_slug: str) -> str | None:
        """Comme `Cartographie.archimate_of`."""
        fields = self.types.get(type_slug)
        return str(fields.get("archimate") or "") if fields is not None else None

    def text_of(self, obj: IndexedObject) -> str:
        """Le texte intégral cherché d'un objet : sa documentation et les propriétés que son
        type fait chercher (`summary.is_indexed`)."""
        fields = self.types.get(obj.type) or {}
        indexed = fields.get("indexed")
        return obj.searchable_text(indexed if isinstance(indexed, list) else ())

    def details_of(self, type_slug: str) -> tuple[str, ...]:
        """Comme `Cartographie.details_of`. L'index garde `x-details` en liste (ticket
        2e089666), None si la clé est absente."""
        fields = self.types.get(type_slug)
        if fields is None:
            return ()
        archimate = str(fields.get("archimate") or "")
        return effective_details(archimate, details_value(fields.get("details")), self.migrated)

    def by_path(self) -> dict[str, IndexedObject]:
        """Comme `Cartographie.by_path`."""
        return {obj.path: obj for obj in self.objects.values()}

    def users(self, ref: str) -> list[str]:
        """Comme `Cartographie.users` : les relations qui désignent cet objet."""
        if self._users is None:
            index: dict[str, list[str]] = {}
            for other, obj in self.objects.items():
                for end in {self.resolve(obj.source), self.resolve(obj.target)}:
                    if end is not None and end != other:
                        index.setdefault(end, []).append(other)
            self._users = {k: sorted(v) for k, v in index.items()}
        return list(self._users.get(ref, []))

    def end(self, value: str | None) -> dict[str, Any] | None:
        """Une extrémité de relation, comme la liste des objets la rend."""
        if value is None:
            return None
        ref = self.resolve(value)
        if ref is None:
            key = split_ref(value)[1]
            return {"ref": value, "key": key, "name": None, "type": None, "exists": False}
        found = self.objects[ref]
        return {
            "ref": found.ref,
            "key": found.key,
            "name": found.name,
            "type": found.type,
            "exists": True,
            "path": found.path,
        }


async def load(conn: asyncpg.Connection, key: ViewKey) -> IndexedCartographie:
    snap = await search.snapshot(conn, key, CARTO_TYPES)
    return IndexedCartographie(snap, migrated=await search.has_file(conn, key, FORMAT_PATH))


async def users_from_index(conn: asyncpg.Connection, key: ViewKey, ref: str) -> list[str]:
    """Les relations (`type/CLÉ`) qui désignent l'objet `ref` comme source ou cible,
    comme `Cartographie.users`, par recherche inverse : seules les relations qui le
    citent (`type/CLÉ`, ou sa clé seule) sont lues."""
    type_slug, obj_key = split_ref(ref)
    by_ref = doc_key("carto_objet", type_slug or ANY_TYPE, obj_key)
    by_key = doc_key("carto_objet", ANY_TYPE, obj_key)
    citing = await search.citing(conn, key, [by_ref, by_key])
    # Une clé seule ne désigne l'objet que si un seul type la porte.
    holders = await search.holding(conn, key, by_key)
    unique = len({o.ref for d in holders if (o := indexed_object(d)) is not None}) == 1
    out: set[str] = set()
    for docs in citing.values():
        for doc in docs:
            obj = indexed_object(doc)
            if obj is None or obj.ref == ref:
                continue
            for end in (obj.source, obj.target):
                if not end:
                    continue
                end_type, end_key = split_ref(end)
                if end == ref or (end_type is None and end_key == obj_key and unique):
                    out.add(obj.ref)
    return sorted(out)


# --- La partie de la cartographie qu'une recherche par relation consulte (ticket 35cfae90) ---
#
# Une recherche « relations de X » (filtres `source`, `cible`, `voisin_de`) chargeait toute la
# cartographie de la vue pour en garder quelques relations. Ici, seules les relations qui
# citent les objets consultés sont lues (recherche inverse sur `refs`, index GIN), avec les
# objets nécessaires pour résoudre exactement comme sur toute la cartographie :
# - tous les porteurs d'une clé consultée, tous types confondus (une clé seule ne se résout
#   que si un seul type la porte ; le premier fichier d'un identifiant l'emporte) ;
# - pour chaque relation chargée, les porteurs de sa clé et des clés de ses extrémités, de
#   proche en proche (une extrémité peut être une relation : visibilité, résumé).
# Une relation qui ne cite pas un objet, ni par `type/CLÉ` ni par sa clé seule, ne peut pas
# se résoudre vers lui : la partie lue rend donc les mêmes relations que le tout.

# Ce qu'une recherche consulte d'une cartographie : les objets (`type/CLÉ`) dont elle lit
# les relations (`IndexedCartographie.users`, ou l'objet d'un filtre `source`/`cible`).
Consulted = Callable[[Snapshot], set[str]]


async def partial(
    conn: asyncpg.Connection, key: ViewKey, values: Iterable[str], consulted: Consulted
) -> Snapshot:
    """La cartographie de la vue réduite à ce que consulte une recherche par relation :
    les porteurs des clés de `values` (les objets désignés par la recherche), les relations
    de chaque objet que `consulted` lit, jusqu'à ce qu'il n'en lise plus aucun de nouveau
    (un parcours à plusieurs niveaux découvre ses objets en avançant), et les types des
    objets lus. Chaque lecture passe par un index (`keys`, `refs`) : rien ne parcourt la
    vue entière."""
    docs: dict[str, IndexedDoc] = {}
    held: set[str] = set()
    complete: set[str] = set()

    def take(found: dict[str, list[IndexedDoc]]) -> set[str]:
        """Range les objets trouvés ; rend les clés que les relations parmi eux désignent
        (la leur et celles de leurs extrémités)."""
        keys: set[str] = set()
        for file_docs in found.values():
            for doc in file_docs:
                if doc.document_type != "carto_objet" or doc.path in docs:
                    continue
                docs[doc.path] = doc
                obj = indexed_object(doc)
                if obj is not None and obj.is_relation:
                    keys.add(obj.key)
                    keys.update(split_ref(end)[1] for end in (obj.source, obj.target) if end)
        return keys

    async def hold(keys: Iterable[str]) -> None:
        wanted = {k for k in keys if k} - held
        while wanted:
            held.update(wanted)
            by_key = [doc_key("carto_objet", ANY_TYPE, k) for k in sorted(wanted)]
            wanted = take(await search.holding_any(conn, key, by_key)) - held

    await hold(split_ref(value)[1] for value in values)
    while True:
        snap = Snapshot(search.in_path_order(docs.values()))
        missing = consulted(snap) - complete
        if not missing:
            break
        complete |= missing
        forms: set[str] = set()
        for ref in missing:
            type_slug, obj_key = split_ref(ref)
            forms.add(doc_key("carto_objet", type_slug or ANY_TYPE, obj_key))
            forms.add(doc_key("carto_objet", ANY_TYPE, obj_key))
        await hold(take(await search.citing(conn, key, sorted(forms))))
    # Le type d'un objet (celui qu'il déclare) donne sa nature et son type ArchiMate.
    slugs = {obj.type for doc in docs.values() if (obj := indexed_object(doc)) is not None}
    by_slug = [doc_key("carto_type", slug) for slug in sorted(slugs)]
    found = await search.holding_any(conn, key, by_slug) if by_slug else {}
    types = [
        d for file_docs in found.values() for d in file_docs if d.document_type == "carto_type"
    ]
    return Snapshot(search.in_path_order([*types, *docs.values()]))
