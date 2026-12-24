"""Associer des contrats (ticket docflow 551113b9, epic 041b09e0) : la personne garde un
contrat, les autres y sont repris puis supprimés, et tout ce qui les désignait désigne le
contrat gardé.

Gael, 17/12/2026 : « si l'utilisateur associe il doit indiquer lequel il garde et pour tout
les autres il faut trouver tout les liens partout dans l'application pour migrer vers le
nouveau lien. associer les versions des contrats vers le premier document et avertir si on
écrase des fichiers qui sont differents. » 18/12 : « on reprend les versions manquantes et
on supprime. »

Décisions reportées ici :

- **les versions** de chaque contrat absorbé, toutes, sont reprises sous la référence
  `<version>@<vue>` que la personne choisit (`views`). Référence absente du contrat gardé :
  ajoutée (fichier déposé copié ; version marquée depuis raw : le pointeur, jamais une copie ;
  version écrite : son contenu). Même référence, même contenu : rien. Même référence, autre
  contenu : remplacée, **seulement** si la personne a coché qu'elle l'a vu (`confirmed`). Les
  documents et les schémas complémentaires suivent la même règle, par leur clé ;
- le contenu se compare par empreinte SHA-256 : celle du fichier dans la vue, celle que raw
  tient en base pour une copie (même calcul, `collect_core.checksum`) — aucun contenu raw
  n'est lu pour comparer ;
- **une seule écriture du brouillon**, tout ou rien : une erreur levée ici abandonne toute
  l'écriture (la vue est reconstruite, `spaces/views.py`), et l'association s'annule comme
  le reste du brouillon ;
- les tags du contrat gardé reçoivent ceux des absorbés (union, Gael 18/12) ; son
  propriétaire reste le sien (l'écran signale des propriétaires différents sans bloquer) ;
- `contrats:write` suffit, annexes des flux comprises (Gael 18/12 : on ne crée aucune
  relation, on change une clé de contrat).

**Tout ce qui désigne un contrat par sa clé** (inventaire du 18/12/2026). Un nouvel endroit
qui range une clé de contrat doit s'inscrire ici, sinon une association le casse :

1. annexes des objets de la cartographie (`cartographie/liens/<type>/<clé>.yaml`, section
   `contrats`, `cartographie/object_links.py`) : repointées (`repoint_object_links`), les
   doublons réunis (un flux qui citait le gardé et un absorbé n'a plus qu'un lien par
   opération) ;
2. ancienne place `proprietes.contrats` des flux : migrée vers l'annexe **avant**
   (`migrate_flow_contracts`, sinon la migration d'après l'écriture y déplacerait une clé
   absorbée), puis repointée comme 1 ;
3. liens publics (table `contract_public_links`, en base, par clé) : **non modifiés** ; le
   manifeste du gardé note les clés qu'il remplace (`Contract.replaces`, chaîne comprise) et
   la page publique sert le contrat publié qui déclare remplacer une clé disparue
   (`format.replacing_contract`, décision de Gael du 18/12) ;
4. ce que porte le contrat absorbé lui-même (versions, fichiers Swagger 2.0 reçus, contenus
   écrits, documents et la version qu'ils désignent, schémas complémentaires, métadonnées
   des colonnes `.metadonnees.yaml`, tags) : repris ici, puis ses fichiers supprimés ;
5. versions et documents marqués depuis raw : leur pointeur est repris, l'explorateur raw
   (`format.exposures`) les montre donc sous le gardé sans autre écriture.

Écartés, avec leur raison : l'index de recherche, les mentions de définitions, le catalogue
des contrats, le cache des PDF, les liens de pages MCP, l'usage des vues et les impacts d'une
source sont **calculés** depuis la vue ; les règles de nommage des sources **calculent** une
clé (l'écran avertit si l'une calcule encore celle d'un absorbé : une nouvelle exposition
recréerait ce contrat) ; les contrats d'import (`contrats-imports/`) sont un autre espace de
clés ; le journal d'audit, l'historique des publications et la dernière page ouverte d'un
compagnon sont de l'historique. Les brouillons d'autres personnes et les autres branches qui
citent un absorbé ne sont pas touchés (comme une suppression : leur publication le signale).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.contract_links_migration import migrate_flow_contracts
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.object_links import (
    LINKS_DIR,
    ObjectLinks,
    merged,
    parse_links,
    write_links_file,
)
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.contrats.column_metadata import (
    ColumnMetadata,
    file_read_metadata,
    file_write_metadata,
)
from ossie_studio.contrats.format import (
    Contract,
    ContractDocument,
    ContractError,
    ContractVersion,
    attachment_path,
    contract_path,
    delete_contract,
    document_path,
    original_file,
    plain_target,
    read_content,
    read_contract,
    require_view,
    save_contract,
    unlink_own_file,
    version_content_path,
    version_file,
    version_ref,
    written_content_file,
)
from ossie_studio.contrats.raw import RawContracts, raw_path, split_raw_path
from ossie_studio.contrats.schema_model import OperationSchema
from ossie_studio.parsers.markdown import DOCS_DIR
from ossie_studio.tree_guard import is_plain_dir, is_plain_file, read_plain_bytes

# Au plus autant de contrats que la comparaison en montre (`compare.MAX_COMPARED`, même
# borne : l'association suit la comparaison dans la même fenêtre).
MAX_ASSOCIATED = 8

KIND_VERSION = "version"
KIND_DOCUMENT = "document"
KIND_SCHEMA = "schema"

ADDED = "added"
SAME = "same"
REPLACES = "replaces"


@dataclass(frozen=True)
class Step:
    """Ce que devient un élément d'un contrat absorbé : `item` (référence de version, clé de
    document ou de schéma) arrive sous `target` dans le gardé. `against` : le contrat dont
    l'élément déjà présent sous `target` est comparé (le gardé, ou un absorbé précédent)."""

    kind: str
    source: str
    item: str
    target: str
    action: str
    origin: str = ""
    view: str = ""
    against: str = ""

    def payload(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "contract": self.source,
            "item": self.item,
            "target": self.target,
            "action": self.action,
            "origin": self.origin,
            "view": self.view,
            "against": self.against,
        }


@dataclass(frozen=True)
class ObjectCitation:
    """Un objet de la cartographie qui cite un contrat absorbé (annexe ou ancienne place)."""

    ref: str
    name: str
    contracts: tuple[str, ...]
    # L'objet cite déjà le gardé : ses entrées seront réunies.
    cites_kept: bool

    def payload(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "name": self.name,
            "contracts": list(self.contracts),
            "cites_kept": self.cites_kept,
        }


@dataclass
class Plan:
    kept: Contract
    absorbed: list[Contract]
    steps: list[Step] = field(default_factory=list)
    objects: list[ObjectCitation] = field(default_factory=list)

    @property
    def replaced(self) -> int:
        return sum(1 for s in self.steps if s.action == REPLACES)

    @property
    def replaces(self) -> tuple[str, ...]:
        """Les clés que le gardé déclarera remplacer : les siennes, les absorbés et leurs
        propres remplacements (chaîne), sans la sienne ni doublon."""
        keys = [*self.kept.replaces]
        for c in self.absorbed:
            keys += [c.key, *c.replaces]
        own = self.kept.key.upper()
        return tuple(dict.fromkeys(k for k in keys if k.upper() != own))

    @property
    def tags(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys([*self.kept.tags, *(t for c in self.absorbed for t in c.tags)]))


# --- Empreintes ------------------------------------------------------------------------------


def _sha(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _raw_checksum(raw: RawContracts | None, rel: str | None) -> str | None:
    found = split_raw_path(rel) if rel else None
    return raw.checksum(*found) if found is not None and raw is not None else None


def _version_digest(
    root: Path, raw: RawContracts | None, contract: Contract, version: ContractVersion
) -> str | None:
    rel = version_content_path(root, raw, contract, version)
    if rel is None:
        return None
    if split_raw_path(rel) is not None:
        return _raw_checksum(raw, rel)
    return _sha(read_content(root, raw, rel))


def _same_version(
    root: Path,
    raw: RawContracts | None,
    a: tuple[Contract, ContractVersion],
    b: tuple[Contract, ContractVersion],
) -> bool:
    va, vb = a[1], b[1]
    # Deux pointeurs vers la même copie raw : le même contenu, même disparu.
    if not (va.deposited or va.written or vb.deposited or vb.written):
        if (va.source, va.path) == (vb.source, vb.path):
            return True
    da, db = _version_digest(root, raw, *a), _version_digest(root, raw, *b)
    return da is not None and da == db


def _document_digest(
    root: Path, raw: RawContracts | None, contract: Contract, document: ContractDocument
) -> str | None:
    if document.written:
        target = root / document_path(contract.domain, contract.key, document.key)
        return _sha(read_plain_bytes(root, target)) if is_plain_file(root, target) else None
    if document.attached:
        # Un fichier joint (Gael, 24/12/2026) : son contenu, quel que soit son nom.
        rel = attachment_path(contract.domain, contract.key, document.key, document.file)
        target = root / rel
        return _sha(read_plain_bytes(root, target)) if is_plain_file(root, target) else None
    return _raw_checksum(raw, raw_path(document.source, f"{DOCS_DIR}/{document.path}"))


def _same_document(
    root: Path,
    raw: RawContracts | None,
    a: tuple[Contract, ContractDocument],
    b: tuple[Contract, ContractDocument],
) -> bool:
    da, db = a[1], b[1]
    if da.origin == db.origin == "raw" and (da.source, da.path) == (db.source, db.path):
        return True
    ha, hb = _document_digest(root, raw, *a), _document_digest(root, raw, *b)
    return ha is not None and ha == hb


def _schema_files(root: Path, contract: Contract, schema: OperationSchema) -> list[Any]:
    out: list[Any] = []
    for v in schema.versions:
        target = root / contract_path(contract, v.file)
        data = read_plain_bytes(root, target) if is_plain_file(root, target) else None
        out.append((v.name, _sha(data)))
    return out


def _same_schema(
    root: Path,
    a: tuple[Contract, OperationSchema],
    b: tuple[Contract, OperationSchema],
) -> bool:
    sa, sb = a[1], b[1]
    if (sa.operation, sa.format) != (sb.operation, sb.format):
        return False
    fa, fb = _schema_files(root, *a), _schema_files(root, *b)
    return fa == fb and all(h is not None for _n, h in fa)


# --- Le plan ---------------------------------------------------------------------------------


def _require(root: Path, key: str) -> Contract:
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    return contract


def _origin(version: ContractVersion) -> str:
    return "written" if version.written else "deposited" if version.deposited else "raw"


def plan_association(
    root: Path,
    raw: RawContracts | None,
    kept_key: str,
    keys: Iterable[str],
    views: Mapping[tuple[str, str], str] | None = None,
) -> Plan:
    """Ce que l'association ferait, sans rien écrire. `keys` : tous les contrats cochés (le
    gardé compris) ; `views` : la vue choisie par (clé de l'absorbé, référence de sa version),
    vide pour « aucune » ; une version absente garde la sienne. Lève ContractError : nombre,
    gardé absent des cochés, contrat introuvable, formats différents, vue inconnue, deux
    versions d'un même absorbé envoyées sous la même référence."""
    wanted = list(dict.fromkeys(keys))
    if kept_key not in wanted:
        wanted.insert(0, kept_key)
    if not 2 <= len(wanted) <= MAX_ASSOCIATED:
        raise ContractError("contract_compare_count", str(MAX_ASSOCIATED))
    kept = _require(root, kept_key)
    absorbed = [_require(root, k) for k in wanted if k != kept_key]
    if any(c.format != kept.format for c in absorbed):
        raise ContractError("contract_associate_formats", ", ".join(wanted))
    chosen = views or {}
    plan = Plan(kept, absorbed)
    versions = {v.ref: (kept, v) for v in kept.versions}
    documents = {d.key: (kept, d) for d in kept.documents}
    schemas = {s.key: (kept, s) for s in kept.schemas}
    for source in absorbed:
        targets: set[str] = set()
        for version in source.versions:
            view = chosen.get((source.key, version.ref), version.view)
            require_view(root, kept, view)
            target = version_ref(version.name, view)
            if target in targets:
                raise ContractError("contract_associate_view_collision", f"{source.key} {target}")
            targets.add(target)
            here = versions.get(target)
            action = ADDED
            if here is not None:
                same = _same_version(root, raw, here, (source, version))
                action = SAME if same else REPLACES
            if action != SAME:
                versions[target] = (source, version)
            plan.steps.append(
                Step(
                    KIND_VERSION,
                    source.key,
                    version.ref,
                    target,
                    action,
                    _origin(version),
                    view,
                    here[0].key if here else "",
                )
            )
        for document in source.documents:
            found = documents.get(document.key)
            action = ADDED
            if found is not None:
                same = _same_document(root, raw, found, (source, document))
                action = SAME if same else REPLACES
            if action != SAME:
                documents[document.key] = (source, document)
            origin = document.origin
            plan.steps.append(
                Step(
                    KIND_DOCUMENT,
                    source.key,
                    document.key,
                    document.key,
                    action,
                    origin,
                    against=found[0].key if found else "",
                )
            )
        for schema in source.schemas:
            present = schemas.get(schema.key)
            action = ADDED
            if present is not None:
                action = SAME if _same_schema(root, present, (source, schema)) else REPLACES
            if action != SAME:
                schemas[schema.key] = (source, schema)
            plan.steps.append(
                Step(
                    KIND_SCHEMA,
                    source.key,
                    schema.key,
                    schema.key,
                    action,
                    against=present[0].key if present else "",
                )
            )
    plan.objects = citing_objects(root, {c.key for c in absorbed}, kept.key)
    return plan


def citing_objects(root: Path, absorbed: set[str], kept: str) -> list[ObjectCitation]:
    """Les objets de la cartographie qui citent un contrat absorbé : leurs liens effectifs,
    annexe et ancienne place `proprietes.contrats` confondues (`Cartographie.object_links`)."""
    space = read_cartographie(root)
    out: list[ObjectCitation] = []
    for ref, links in sorted(space.object_links.items()):
        cited = [i.get("contrat") for i in links.contracts]
        hit = tuple(dict.fromkeys(str(k) for k in cited if k in absorbed))
        if not hit:
            continue
        found = space.objects.get(ref)
        name = found[1].name if found is not None else ref
        out.append(ObjectCitation(ref, name, hit, kept in cited))
    return out


# --- L'écriture ------------------------------------------------------------------------------


_DIGITS = re.compile(r"\d+")


def _order(name: str) -> tuple[int, ...]:
    # Même ordre que `format.next_version_name` (« la plus haute ») : les nombres du nom.
    return tuple(int(n) for n in _DIGITS.findall(name)) or (-1,)


def _insert(versions: list[ContractVersion], new: ContractVersion) -> None:
    """Range une version reprise après la dernière du gardé qui ne la dépasse pas : l'ordre
    du gardé ne bouge pas, et sa dernière version (celle qu'on lit, la seule modifiable
    d'un contrat écrit) ne change que si la reprise est plus haute."""
    position = 0
    for rank, current in enumerate(versions):
        if _order(current.name) <= _order(new.name):
            position = rank + 1
    versions.insert(position, new)


def _copy(root: Path, source: Contract, kept: Contract, inner: str, target_inner: str) -> None:
    origin = root / contract_path(source, inner)
    if not is_plain_file(root, origin):
        raise ContractError("contract_associate_file_missing", contract_path(source, inner))
    _copy_bytes(root, contract_path(kept, target_inner), read_plain_bytes(root, origin))


def _drop_version_files(root: Path, kept: Contract, version: ContractVersion) -> None:
    for inner in (version.file, version.original, version.content):
        if inner:
            unlink_own_file(root, contract_path(kept, inner))


def _taken_version(
    root: Path, source: Contract, kept: Contract, version: ContractVersion, view: str
) -> ContractVersion:
    """La version d'un absorbé telle que le gardé la range, sous sa nouvelle référence ; ses
    fichiers sont copiés sous les noms du gardé. Une version marquée depuis raw garde son
    pointeur : rien n'est copié."""
    ref = version_ref(version.name, view)
    taken = replace(version, view=view)
    if version.written:
        content = written_content_file(kept.format, ref)
        _copy(root, source, kept, version.content, content)
        return replace(taken, content=content)
    if version.deposited:
        file = version_file(ref, version.file.rpartition(".")[2])
        _copy(root, source, kept, version.file, file)
        taken = replace(taken, file=file)
        if version.original:
            original = original_file(ref, version.original.rpartition(".")[2])
            _copy(root, source, kept, version.original, original)
            taken = replace(taken, original=original)
    return taken


def _apply_versions(
    root: Path, plan: Plan, by_key: dict[str, Contract]
) -> tuple[list[ContractVersion], ColumnMetadata, dict[tuple[str, str], str]]:
    kept = plan.kept
    versions = list(kept.versions)
    metadata = file_read_metadata(root, kept)
    sources = {c.key: file_read_metadata(root, c) for c in plan.absorbed}
    renamed: dict[tuple[str, str], str] = {}
    for step in plan.steps:
        if step.kind != KIND_VERSION:
            continue
        renamed[(step.source, step.item)] = step.target
        if step.action == SAME:
            continue
        source = by_key[step.source]
        version = source.version(step.item)
        assert version is not None  # le plan vient de ce contrat
        rank = next((i for i, v in enumerate(versions) if v.ref == step.target), None)
        if rank is not None:
            _drop_version_files(root, kept, versions[rank])
        taken = _taken_version(root, source, kept, version, step.view)
        if rank is None:
            _insert(versions, taken)
        else:
            versions[rank] = taken
        copies = [
            replace(e, version=step.target) for e in sources[source.key].of_version(step.item)
        ]
        metadata = ColumnMetadata(tuple([*metadata.without_version(step.target).entries, *copies]))
    return versions, metadata, renamed


def _apply_documents(
    root: Path, plan: Plan, by_key: dict[str, Contract], renamed: dict[tuple[str, str], str]
) -> list[ContractDocument]:
    kept = plan.kept
    documents = list(kept.documents)
    for step in plan.steps:
        if step.kind != KIND_DOCUMENT or step.action == SAME:
            continue
        source = by_key[step.source]
        document = source.document(step.item)
        assert document is not None
        # La version qu'il désigne, sous sa référence dans le gardé.
        taken = replace(
            document, version=renamed.get((source.key, document.version), document.version)
        )
        here = document_path(kept.domain, kept.key, document.key)
        rank = next((i for i, d in enumerate(documents) if d.key == document.key), None)
        current = documents[rank] if rank is not None else None
        # Le fichier joint que le gardé range sous cette clé part : il est remplacé.
        if current is not None and current.attached:
            unlink_own_file(
                root, attachment_path(kept.domain, kept.key, document.key, current.file)
            )
        if document.written:
            origin = root / document_path(source.domain, source.key, document.key)
            if not is_plain_file(root, origin):
                raise ContractError("contract_associate_file_missing", document.key)
            _copy_bytes(root, here, read_plain_bytes(root, origin))
        elif document.attached:
            unlink_own_file(root, here)
            name = document.file
            origin = root / attachment_path(source.domain, source.key, document.key, name)
            if not is_plain_file(root, origin):
                raise ContractError("contract_associate_file_missing", document.key)
            joined = attachment_path(kept.domain, kept.key, document.key, name)
            _copy_bytes(root, joined, read_plain_bytes(root, origin))
        else:
            unlink_own_file(root, here)
        if rank is None:
            documents.append(taken)
        else:
            documents[rank] = taken
    return documents


def _copy_bytes(root: Path, rel: str, data: bytes) -> None:
    # Même garde que les écritures de l'espace (`format.plain_target`, ticket 15e80eea).
    target = plain_target(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def _apply_schemas(root: Path, plan: Plan, by_key: dict[str, Contract]) -> list[OperationSchema]:
    kept = plan.kept
    schemas = list(kept.schemas)
    for step in plan.steps:
        if step.kind != KIND_SCHEMA or step.action == SAME:
            continue
        source = by_key[step.source]
        schema = source.schema(step.item)
        assert schema is not None
        rank = next((i for i, s in enumerate(schemas) if s.key == schema.key), None)
        if rank is not None:
            for v in schemas[rank].versions:
                unlink_own_file(root, contract_path(kept, v.file))
        for v in schema.versions:
            _copy(root, source, kept, v.file, v.file)
        if rank is None:
            schemas.append(schema)
        else:
            schemas[rank] = schema
    return schemas


def repoint_object_links(root: Path, absorbed: set[str], kept: str) -> list[str]:
    """Repointe la section `contrats` des annexes qui citent un absorbé ; rend les annexes
    réécrites. Les entrées devenues identiques sont réunies (`merged`). Une annexe illisible
    qui nomme un absorbé refuse toute l'association : on ne réécrit pas ce qu'on ne relit pas."""
    base = root / LINKS_DIR
    if not is_plain_dir(root, base):
        return []
    written: list[str] = []
    for folder in sorted(base.iterdir()):
        if not is_plain_dir(root, folder):
            continue
        for file in sorted(folder.glob("*.yaml")):
            rel = file.relative_to(root).as_posix()
            if not is_plain_file(root, file):
                continue
            text = read_plain_bytes(root, file).decode("utf-8", errors="replace")
            if not any(k in text for k in absorbed):
                continue
            try:
                links = parse_links(text)
            except CartographieError:
                raise ContractError("contract_associate_link_unreadable", rel) from None
            contracts = [
                {**item, "contrat": kept} if item.get("contrat") in absorbed else item
                for item in links.contracts
            ]
            if contracts == list(links.contracts):
                continue
            write_links_file(
                root,
                folder.name,
                file.stem,
                ObjectLinks(merged(contracts), links.datasets, links.documents),
            )
            written.append(rel)
    return written


@dataclass(frozen=True)
class Association:
    kept: Contract
    plan: Plan
    links: list[str]


def associate(
    root: Path,
    raw: RawContracts | None,
    kept_key: str,
    keys: Iterable[str],
    views: Mapping[tuple[str, str], str] | None = None,
    *,
    confirmed: bool = False,
) -> Association:
    """Associe, dans la vue du brouillon (voir l'en-tête). Lève ContractError, avant toute
    écriture pour un refus du plan ou un remplacement non confirmé
    (`contract_associate_unconfirmed`, détail : leur nombre) ; après une écriture partielle,
    l'appelant (une écriture du brouillon) abandonne le tout."""
    # L'ancienne place des contrats des flux d'abord (point 2 de l'en-tête).
    migrate_flow_contracts(root)
    plan = plan_association(root, raw, kept_key, keys, views)
    if plan.replaced and not confirmed:
        raise ContractError("contract_associate_unconfirmed", str(plan.replaced))
    by_key = {c.key: c for c in plan.absorbed}
    versions, metadata, renamed = _apply_versions(root, plan, by_key)
    documents = _apply_documents(root, plan, by_key, renamed)
    schemas = _apply_schemas(root, plan, by_key)
    updated = replace(
        plan.kept,
        versions=tuple(versions),
        documents=tuple(documents),
        schemas=tuple(schemas),
        tags=plan.tags,
        replaces=plan.replaces,
    )
    problems = save_contract(root, updated, create=False)
    if problems:
        raise ContractError(problems[0].code, problems[0].detail)
    if any(s.kind == KIND_VERSION and s.action != SAME for s in plan.steps):
        file_write_metadata(root, updated, metadata)
    for contract in plan.absorbed:
        delete_contract(root, contract.key)
    absorbed = set(by_key)
    links = repoint_object_links(root, absorbed, plan.kept.key)
    # Garde finale : plus aucun objet ne cite un absorbé (une ancienne place restée faute
    # d'annexe lisible, par exemple) ; sinon tout est abandonné.
    left = citing_objects(root, absorbed, plan.kept.key)
    if left:
        raise ContractError("contract_associate_link_left", left[0].ref)
    return Association(updated, plan, links)
