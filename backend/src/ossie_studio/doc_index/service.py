"""L'index des documents (enabler 15863091) : le tenir à jour.

Gael : l'index est « un outil de validation et un outil de recherche ». C'est un
**cache dérivé de Git** (comme l'index de l'Explorateur raw) : on peut le vider et
le reconstruire sans rien perdre, sauf les résultats de validation, qui se
recalculent.

- **Le contenu** est global par espace : un fichier, à une empreinte (blob Git),
  n'est lu et indexé qu'une fois (`ensure_contents`), pour toutes les vues.
- **Une vue** (branche publiée, brouillon d'une personne) est une liste « chemin →
  contenu » avec l'état de chaque fichier : `a_valider`, `valide`, `en_erreur`.
- **À l'enregistrement** (`record_draft_write`, appelé là où les services écrivent
  dans le brouillon, `DraftWorkdir`) : les fichiers changés prennent leur nouvelle
  empreinte dans la vue du brouillon et passent `a_valider`, comme ceux qui les
  citent (leurs références sortantes).
- **Écart entre disque et index** (`compare_view`) : un fichier nouveau ou d'empreinte
  différente est indexé et passe `a_valider` (modifications faites hors de
  l'application : fusion, pull, édition à la main) ; un fichier disparu est retiré
  de la vue ; dans les deux cas, ceux qui le citent passent `a_valider`.
- **Raw n'entre pas dans l'index** (epic « Raw hors du dépôt de travail », ticket
  1e5b3664) : raw vit en base ; un fichier resté sous `sources/<source>/raw/` d'un
  dépôt d'avant l'epic n'est ni indexé ni validé (`indexable`), à la comparaison comme
  à l'enregistrement — sa suppression écrite dans un brouillon n'y entre pas non plus.
  Les ancres des vues de module, travail humain, vivent hors de raw (`views/`).

Le déclenchement des passes de validation et les règles elles-mêmes sont l'objet
d'autres tickets de l'epic (la file, les règles).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import asyncpg
import structlog

from ossie_studio.db.refusal import VALUE_REFUSED, undoable
from ossie_studio.db.text import is_storable, is_storable_json, storable_json, storable_text
from ossie_studio.doc_index import store
from ossie_studio.doc_index.extract import (
    INDEXER_VERSION,
    IndexedDocument,
    IndexedFile,
    index_file,
    path_key,
)
from ossie_studio.doc_index.store import View, ViewKey
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.remarks.follow import follow_published_tree
from ossie_studio.sources.collect_core import crash_detail, log_crash
from ossie_studio.sources.paths import SOURCES_DIR, is_raw_path
from ossie_studio.sources.print_upkeep import follow_published_prints
from ossie_studio.spaces.gitcli import git_argv

log = structlog.get_logger(__name__)

# Lit des contenus par empreinte (ceux qui manquent sont absents du résultat).
BlobReader = Callable[[list[str]], Awaitable[dict[str, bytes]]]


@dataclass
class Comparison:
    """Ce qu'une comparaison entre disque et index a changé dans une vue."""

    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    dependents: int = 0

    @property
    def touched(self) -> int:
        return len(self.added) + len(self.changed) + len(self.removed)


def indexable(path: str) -> bool:
    """Le fichier entre dans l'index : tout fichier du dépôt sauf raw resté sous
    `sources/<source>/raw/` (voir le module)."""
    return not is_raw_path(path)


# --- Lire Git -------------------------------------------------------------------------------


async def tree_listing(cwd: Path, env: dict[str, str], rev: str = "HEAD") -> dict[str, str]:
    """Les fichiers d'une révision, chemin → empreinte, sans en lire le contenu."""
    proc = await asyncio.create_subprocess_exec(
        *git_argv("ls-tree", "-r", "-z", rev),
        cwd=str(cwd), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    out, err = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"git ls-tree : {err.decode(errors='replace').strip()}")
    listing: dict[str, str] = {}
    for entry in out.split(b"\0"):
        if not entry:
            continue
        meta, _tab, path = entry.partition(b"\t")
        parts = meta.split()
        if len(parts) == 3 and parts[1] == b"blob":
            listing[path.decode("utf-8", "surrogateescape")] = parts[2].decode()
    return listing


def blob_reader(cwd: Path, env: dict[str, str]) -> BlobReader:
    """Lit des contenus par empreinte en UN processus `git cat-file --batch`."""

    async def read(blobs: list[str]) -> dict[str, bytes]:
        if not blobs:
            return {}
        proc = await asyncio.create_subprocess_exec(
            *git_argv("cat-file", "--batch"),
            cwd=str(cwd), env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        out, _ = await proc.communicate("".join(f"{b}\n" for b in blobs).encode())
        found: dict[str, bytes] = {}
        pos = 0
        for blob in blobs:
            end = out.index(b"\n", pos)
            header = out[pos:end].split()
            pos = end + 1
            if len(header) == 3 and header[2].isdigit():
                size = int(header[2])
                if header[1] == b"blob":
                    found[blob] = out[pos : pos + size]
                pos += size + 1
        return found

    return read


# --- Contenu ---------------------------------------------------------------------------------


def index_guarded(path: str, data: bytes) -> IndexedFile:
    """Ce que l'index retient du fichier, ou une entrée d'erreur s'il fait lever
    l'extraction.

    Garde par fichier (ticket 3423ad99, comme `parser_crashed` d9de1dd8 et les faits du
    raw 4bda1580) : sans elle, un seul fichier inattendu faisait échouer la comparaison
    de toute la vue, donc Validation, Publier et la recherche de l'espace. Le fichier
    n'est pas avalé : il reste dans la vue (sa clé de chemin), le journal garde son
    chemin et la pile, jamais son contenu ; un fichier de source garde `facts_error`.

    La garde va jusqu'à ce que la base accepte (ticket bdc43b2a) : un texte que
    PostgreSQL refuse (`db/text.py`) ne fait pas lever l'extraction, il faisait refuser
    l'écriture du fichier, donc la même comparaison. Il est remplacé dans ce que l'index
    retient, cache dérivé de Git ; le fichier reste tel quel dans le dépôt."""
    try:
        return _storable(path, index_file(path, data))
    except Exception as exc:  # `Exception` : une annulation n'est pas rattrapée.
        return _failed("doc_index_file_failed", path, data, exc)


def _failed(event: str, path: str, data: bytes, exc: Exception) -> IndexedFile:
    """L'entrée d'erreur d'un fichier que l'index n'a pas pu retenir : sa seule clé de
    chemin, et pour un fichier de source `facts_error`. Journalisée avec le chemin et
    la pile, jamais le contenu."""
    log_crash(event, exc, path=path)
    facts = None
    if path.startswith(f"{SOURCES_DIR}/"):
        # Import local, comme dans `index_file` : les faits des sources importent
        # eux-mêmes des modules proches de l'index.
        from ossie_studio.sources.raw_facts import failed_facts

        # Le motif cite parfois un morceau du fichier : même filtre que les faits.
        facts = storable_json(failed_facts(path, data, crash_detail(exc)))
    return IndexedFile(keys=[path_key(path)], facts=facts)


def _storable(path: str, indexed: IndexedFile) -> IndexedFile:
    """Ce que l'index retient du fichier, tel que la base peut le ranger : le même objet
    s'il n'y a rien à remplacer. Le journal nomme le fichier, jamais son contenu."""
    documents = [d.payload() for d in indexed.documents]
    if is_storable_json([documents, indexed.keys, indexed.refs, indexed.facts]):
        return indexed
    log.warning("doc_index_text_replaced", path=path)
    # Mêmes règles que `index_file` : une clé une seule fois, aucune référence à soi.
    keys = list(dict.fromkeys(storable_json(indexed.keys)))
    return IndexedFile(
        documents=[IndexedDocument(**storable_json(d)) for d in documents],
        keys=keys,
        refs=[r for r in dict.fromkeys(storable_json(indexed.refs)) if r not in keys],
        facts=storable_json(indexed.facts),
    )


async def ensure_contents(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    entries: Mapping[str, str],
    read: BlobReader,
    known: Mapping[str, bytes] | None = None,
) -> dict[str, tuple[int, list[str]]]:
    """Le contenu indexé de chaque (chemin → empreinte) : ceux déjà indexés sont
    repris tels quels ; les autres sont lus (`known` d'abord, sinon `read`) et
    indexés. Rend chemin → (identifiant du contenu, clés)."""
    found = await store.db_find_contents(conn, space_id, entries.items())
    out = {path: found[(path, blob)] for path, blob in entries.items() if (path, blob) in found}
    missing = {path: blob for path, blob in entries.items() if path not in out}
    if not missing:
        return out
    given = dict(known or {})
    to_read = sorted({b for b in missing.values() if b not in given})
    given.update(await read(to_read))
    readable: list[tuple[str, str, bytes]] = []
    for path, blob in sorted(missing.items()):
        data = given.get(blob)
        if data is None:
            log.warning("doc_index_blob_missing", path=path, blob=blob)
            continue
        readable.append((path, blob, data))
    # Analyse hors de la boucle du serveur (bug c6a4ab74) : le premier remplissage lit
    # des milliers de fichiers, et toutes les requêtes attendaient pendant ce temps.
    indexed_all = await asyncio.to_thread(
        lambda: [index_guarded(path, data) for path, _blob, data in readable]
    )
    for (path, blob, data), indexed in zip(readable, indexed_all, strict=True):
        content_id, kept = await _put_content(conn, space_id, path, blob, data, indexed)
        out[path] = (content_id, kept.keys)
    return out


async def _put_content(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    path: str,
    blob: str,
    data: bytes,
    indexed: IndexedFile,
) -> tuple[int, IndexedFile]:
    """Range ce que l'index retient du fichier ; rend l'identifiant du contenu et ce
    qui a été rangé.

    La garde par fichier va jusque-là (ticket bdc43b2a) : une valeur que la base refuse
    pour une autre raison qu'un texte (un nombre qui n'est pas fini, par exemple)
    faisait échouer la comparaison de toute la vue. Le fichier reçoit alors la même
    entrée d'erreur que quand son indexation lève ; les autres sont rangés."""
    try:
        async with undoable(conn):
            return await store.db_put_content(conn, space_id, path, blob, indexed), indexed
    except VALUE_REFUSED as exc:
        failed = _failed("doc_index_file_refused", path, data, exc)
    # Non gardée : si la base refuse aussi cette entrée, l'erreur remonte au lieu
    # d'être avalée.
    return await store.db_put_content(conn, space_id, path, blob, failed), failed


# --- Comparer une vue au disque --------------------------------------------------------------


def storable_listing(listing: Mapping[str, str]) -> dict[str, str]:
    """Le listing tel que la base peut le ranger (ticket D6).

    Un nom de fichier poussé dans le dépôt qui n'est pas de l'UTF-8 arrive de Git avec
    des demi-caractères (`surrogateescape`) : la base le refusait, et toute la
    comparaison de la vue avec lui, donc Validation, Publier et la recherche de l'espace.
    Le fichier reste dans la vue sous son nom affichable (filtre commun `db/text.py`),
    où la règle « nom de fichier lisible » le signale ; il n'est ni renommé ni modifié
    dans le dépôt. Un vrai fichier qui porte déjà ce nom garde sa place, et deux noms
    qui se confondent n'en font qu'un dans la vue, chacun signalé par la règle."""
    out = {p: b for p, b in listing.items() if is_storable(p)}
    for path, blob in sorted(listing.items()):
        if not is_storable(path):
            shown = storable_text(path)
            log.warning("doc_index_path_replaced", path=shown)
            out.setdefault(shown, blob)
    return out


async def compare_view(
    conn: asyncpg.Connection,
    key: ViewKey,
    head: str | None,
    listing: Mapping[str, str],
    read: BlobReader,
    known: Mapping[str, bytes] | None = None,
) -> Comparison:
    """Met la vue d'accord avec `listing` (chemin → empreinte, ce que Git contient) et
    la marque comparée sur `head`."""
    listing = storable_listing({p: b for p, b in listing.items() if indexable(p)})
    view = await store.db_ensure_view(conn, key)
    indexed = await store.db_view_files(conn, view.id)
    # Une vue déjà comparée qui trouve des fichiers nouveaux ou changés : ils ont été
    # modifiés hors de l'application (le premier remplissage n'en détecte aucun).
    was_compared = view.compared
    result = Comparison()
    stale = {p: b for p, b in listing.items() if p not in indexed or indexed[p].blob != b}
    gone = [p for p in indexed if p not in listing]
    # Un contenu inchangé mais indexé par une version plus ancienne de l'extraction est
    # réindexé sur place (même fichier, même empreinte) : ni nouveau, ni à revalider.
    outdated = {
        p: row.blob
        for p, row in indexed.items()
        if p not in stale and p in listing and row.indexer_version != INDEXER_VERSION
    }
    # Les contenus trouvés ou rangés ne sont rattachés à la vue qu'à `db_set_files` :
    # jusque-là, à l'abri de la purge (ticket c2c0cc82).
    async with store.contents_in_use(conn, key.space_id):
        if outdated:
            await ensure_contents(conn, key.space_id, outdated, read, known)
        contents = await ensure_contents(conn, key.space_id, stale, read, known)
        await store.db_set_files(conn, view.id, {p: contents[p][0] for p in stale if p in contents})
    keys: set[str] = set()
    for path in stale:
        (result.changed if path in indexed else result.added).append(path)
        if path in indexed:
            keys.update(indexed[path].keys)
        if path in contents:
            keys.update(contents[path][1])
    for path in gone:
        keys.update(indexed[path].keys)
    await store.db_remove_files(conn, view.id, gone)
    result.removed = sorted(gone)
    result.dependents = await store.db_mark_dependents(conn, view.id, keys)
    result.added.sort()
    result.changed.sort()
    detected = [*result.added, *result.changed] if was_compared else []
    await store.db_mark_compared(conn, view.id, head, len(listing), detected)
    return result


async def compare_published(
    conn: asyncpg.Connection,
    key: ViewKey,
    cwd: Path,
    env: dict[str, str],
    head: str,
) -> Comparison:
    """La vue de la branche publiée, comparée à la révision `head`."""
    listing = await tree_listing(cwd, env, head)
    read = blob_reader(cwd, env)
    await _follow_remarks(conn, key, listing, read)
    result = await compare_view(conn, key.published, head, listing, read)
    # Après la comparaison : l'entretien lit les manifestes que la vue publie maintenant.
    await follow_published_prints(conn, key.space_id, key.branch_id, cwd, env, head)
    return result


async def _follow_remarks(
    conn: asyncpg.Connection, key: ViewKey, listing: Mapping[str, str], read: BlobReader
) -> None:
    """Epic « Remarques », ticket 5 : les remarques suivent la branche de base, lue avant
    que la vue publiée ne prenne la nouvelle tête (elle dit encore l'ancienne). Comme un
    cache, le suivi ne fait jamais échouer la comparaison."""
    try:
        async with conn.transaction():
            await follow_published_tree(conn, key.space_id, key.branch_id, listing, read)
    except Exception:
        log.exception("remarks_follow_failed", space_id=str(key.space_id))


async def compare_draft(
    conn: asyncpg.Connection,
    key: ViewKey,
    cwd: Path,
    env: dict[str, str],
    head: str,
    overrides: Mapping[str, bytes | None],
) -> Comparison:
    """La vue du brouillon d'une personne : la révision publiée `head`, ses objets
    par-dessus (`overrides` : chemin → contenu, None pour un fichier supprimé)."""
    listing = await tree_listing(cwd, env, head)
    known: dict[str, bytes] = {}
    for path, content in overrides.items():
        if content is None:
            listing.pop(path, None)
        else:
            blob = git_blob_sha(content)
            listing[path] = blob
            known[blob] = content
    return await compare_view(conn, key, head, listing, blob_reader(cwd, env), known)


# --- À l'enregistrement ----------------------------------------------------------------------


async def _apply(conn: asyncpg.Connection, view: View, writes: Mapping[str, bytes | None]) -> int:
    """Pose les contenus écrits dans la vue ; ceux qui les citent passent `a_valider`."""
    writes = {p: c for p, c in writes.items() if indexable(p)}
    before = await store.db_view_files(conn, view.id, writes)
    known = {git_blob_sha(c): c for c in writes.values() if c is not None}
    entries = {p: git_blob_sha(c) for p, c in writes.items() if c is not None}

    async def nothing(_blobs: list[str]) -> dict[str, bytes]:
        return {}

    # À l'abri de la purge jusqu'au rattachement (ticket c2c0cc82).
    async with store.contents_in_use(conn, view.key.space_id):
        contents = await ensure_contents(conn, view.key.space_id, entries, nothing, known)
        await store.db_set_files(
            conn, view.id, {p: contents[p][0] for p in entries if p in contents}
        )
    keys: set[str] = set()
    for path in writes:
        if path in before:
            keys.update(before[path].keys)
        if path in contents:
            keys.update(contents[path][1])
    await store.db_remove_files(conn, view.id, [p for p, c in writes.items() if c is None])
    return await store.db_mark_dependents(conn, view.id, keys)


async def record_draft_write(
    conn: asyncpg.Connection,
    key: ViewKey,
    head: str,
    writes: Mapping[str, bytes | None],
    overrides: Mapping[str, bytes | None],
) -> None:
    """Après un enregistrement dans le brouillon de la personne `key` : `writes`, les
    fichiers dont le contenu a changé (None : supprimé) ; `overrides`, tous les objets
    du brouillon après l'écriture.

    La vue du brouillon est tenue sur la tête publiée `head`. Si elle n'existe pas ou
    a été tirée d'une autre tête, elle repart de la vue publiée quand celle-ci est
    comparée sur `head` (recopiée, puis tous les objets du brouillon par-dessus) ;
    sinon elle ne garde que les fichiers du brouillon et attend sa comparaison au
    disque (tous ses fichiers sont alors à valider)."""
    view = await store.db_get_view(conn, key)
    if view is not None and view.compared and view.head == head:
        await _apply(conn, view, writes)
        return
    view = await store.db_ensure_view(conn, key)
    published = await store.db_get_view(conn, key.published)
    if published is not None and published.compared and published.head == head:
        await store.db_copy_view(conn, published.id, view.id)
        await _apply(conn, view, overrides)
        await store.db_mark_compared(conn, view.id, head)
        return
    await store.db_reset_view(conn, view.id)
    await _apply(conn, view, {p: c for p, c in overrides.items() if c is not None})


async def rebuild(
    conn: asyncpg.Connection,
    key: ViewKey,
    cwd: Path,
    env: dict[str, str],
    head: str,
    overrides: Mapping[str, bytes | None] | None = None,
) -> Comparison:
    """Vide la vue et la reconstruit depuis Git (les contenus déjà indexés restent :
    `store.db_clear_space` vide tout l'espace)."""
    view = await store.db_ensure_view(conn, key)
    await store.db_reset_view(conn, view.id)
    if key.user_id is None:
        return await compare_published(conn, key, cwd, env, head)
    return await compare_draft(conn, key, cwd, env, head, overrides or {})
