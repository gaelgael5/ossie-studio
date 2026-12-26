"""Lire un fichier du code d'une source Git par le MCP (epic fc088149, ticket 4a4d7d86).

Un contrat reconstruit depuis le code nomme le fichier et la ligne de chaque opération
(`x-ossie-source: {file, line}`), une extension raw ceux de chaque méthode ; la collecte
ne garde que la structure, pas le corps des méthodes. Pour qu'un agent comprenne ce que
fait un service, il lit ce fichier dans le **clone de la source** sur le volume des
sources, par le genre en lecture seule `fichier_source` (`list_documents` /
`read_document`).

Pourquoi un genre et non une primitive : Gael a demandé de ne pas « exploser la liste
des API » ; toutes les lectures passent par les deux primitives communes. Pourquoi le
clone et non la forge : décision de Gael du 18/12/2026, la lecture passe par Ossie,
bornée aux clones et soumise aux droits ; aucun appel à la forge.

Règles de sécurité (le dépôt d'une source est un contenu tiers) :

- le chemin est relatif à la racine du dépôt ; un chemin absolu, un `..` ou un segment
  vide est refusé sur le texte, puis tout chemin qui **passe par un lien symbolique**
  est refusé sur le disque (`tree_guard.crosses_link`, même règle que la collecte :
  pas de lien suivi, même vers l'intérieur du clone) ;
- `.git`, les fichiers exclus par le manifeste et ceux hors de ses sous-répertoires
  (ce que la collecte ne lit pas) sont refusés, comme les fichiers binaires ;
- un refus ne cite jamais de chemin du serveur, seulement le chemin donné ;
- rien du contenu lu ne part dans les journaux.

Recherche (epic dc7f2b03, ticket 69060bdc ; choix de Gael du 23/12/2026) : la même liste,
avec `filters.text` (texte littéral) ou `filters.pattern` (expression RE2, sans retour
arrière), cherche ligne à ligne dans les fichiers que la collecte lit, sur une source ou
sur toutes les sources Git de l'espace, au commit du clone (celui de la dernière
collecte, le même que lit `read_document`). Pas d'index : la recherche se fait à la
demande. Au plus `MAX_MATCHES` lignes trouvées (la réponse dit si le plafond est atteint),
`CONTEXT_LINES` lignes de contexte autour de chacune ; les fichiers de plus de
`MAX_SEARCHED_BYTES` et les binaires sont passés.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from ossie_studio import linear_re
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError
from ossie_studio.mcp_surface.document_type_base import Item, ListFilter, ListQuery
from ossie_studio.sources.collect import (
    DEFAULT_EXCLUSIONS,
    MAX_ANALYSED_FILE_BYTES,
    is_excluded,
)
from ossie_studio.sources.download import SourceDownloader, SourceDownloadError
from ossie_studio.sources.explorer import GIT_SOURCE_TYPE, list_source_slugs
from ossie_studio.sources.manifest import ManifestError, SourceManifest, parse_manifest
from ossie_studio.sources.paths import MANIFEST_FILENAME, is_valid_source_slug, source_rel_dir
from ossie_studio.spaces.gitcli import git_env, run_git
from ossie_studio.tree_guard import crosses_link

if TYPE_CHECKING:
    from ossie_studio.mcp_surface.branch import BranchView

DOCUMENT_TYPE = "fichier_source"

# Le début du fichier examiné pour reconnaître un binaire : un octet nul dans les 8 premiers
# Kio, comme git (`buffer_is_binary`). Un texte en UTF-16 passe pour binaire : aucun
# parseur de la collecte ne le lit non plus.
_BINARY_PROBE = 8000
# Un fichier lu par `read_document`, même par plages : la borne des fichiers que la collecte
# analyse (ticket B8). Au-delà, sa taille est lue sur le disque et il est refusé sans être
# chargé en mémoire.
MAX_READ_BYTES = MAX_ANALYSED_FILE_BYTES
# Une liste ne parcourt pas un dépôt sans fin : au-delà, elle s'arrête et le dit
# (`truncated`), l'agent resserre le répertoire.
MAX_WALKED = 20_000

DIRECTORY = ListFilter(
    "directory",
    "Required: a directory of the repository, relative to its root (e.g. 'src/orders'). "
    "The files of this directory and of its sub-directories are listed. Listing the whole "
    "repository is refused.",
)


TEXT = ListFilter(
    "text",
    "Search: a literal text, looked for line by line in the files of the source that the "
    "collection reads (e.g. 'CheckApiToken'). Each document listed is one line found: "
    "identity {source, path}, 'line' (from 1, to give to read_document as line_start), "
    "'text' and the lines around it ('before', 'after'). Without identity.source, every "
    "Git source of the space is searched. Not with 'pattern'.",
)
PATTERN = ListFilter(
    "pattern",
    "Search: a regular expression (RE2 syntax: no look-around, no back-reference), looked "
    "for line by line, as 'text'. Not with 'text'.",
)
CASE = ListFilter(
    "case",
    "With 'text' or 'pattern': 'sensitive' (default) or 'insensitive'.",
    choices=("sensitive", "insensitive"),
)

# Limites d'une recherche (Gael, 23/12/2026).
MAX_MATCHES = 200
CONTEXT_LINES = 2
MAX_SEARCHED_BYTES = 1_000_000
# Une ligne rendue est coupée au-delà : une ligne minifiée ne remplit pas la réponse.
MAX_LINE_CHARS = 300
# Une recherche ne parcourt pas sans fin un dépôt immense : elle s'arrête et le dit.
MAX_SEARCHED_FILES = 50_000


@dataclass(frozen=True)
class LineRange:
    start: int | None
    end: int | None


def _refusal(code: str, message: str, **extra: Any) -> PrimitiveError:
    return PrimitiveError(code, document_type=DOCUMENT_TYPE, message=message, **extra)


def check_path(path: Any) -> str:
    """Le chemin donné, contrôlé sur son texte : relatif, sans `..`, hors de `.git`.
    Le contrôle sur le disque (liens) se fait à la lecture."""
    if not isinstance(path, str) or not path.strip():
        raise _refusal(
            "source_file_path_invalid",
            "Le chemin du fichier est obligatoire, relatif à la racine du dépôt "
            "(ex. « src/commandes/service.py »).",
            received=path,
        )
    text = path.strip().replace("\\", "/")
    pure = PurePosixPath(text)
    if pure.is_absolute() or text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        raise _refusal(
            "source_file_path_absolute",
            "Le chemin est relatif à la racine du dépôt de la source, jamais absolu.",
            received=path,
        )
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if ".." in parts or "\x00" in text:
        raise _refusal(
            "source_file_path_outside",
            "Le chemin reste dans le dépôt de la source : « .. » est refusé.",
            received=path,
        )
    if ".git" in parts:
        raise _refusal(
            "source_file_git_dir",
            "Les fichiers internes de Git (répertoire .git) ne se lisent pas.",
            received=path,
        )
    if not parts:
        raise _refusal(
            "source_file_path_invalid",
            "Le chemin désigne un fichier du dépôt, pas sa racine.",
            received=path,
        )
    return "/".join(parts)


def _collected(rel: str, manifest: SourceManifest) -> bool:
    """Le fichier est-il de ceux que la collecte lit : sous les sous-répertoires du
    manifeste (s'il en déclare) et hors de ses exclusions (et des exclusions par
    défaut) ? Même règle que `collect._read_source_files`, pour qu'on ne lise pas ici
    ce que la personne a écarté de la collecte."""
    params = manifest.parameters
    exclusions = [str(e) for e in params.get("exclusions") or []]
    if is_excluded(rel, exclusions) or rel.split("/")[0] in DEFAULT_EXCLUSIONS:
        return False
    roots = [str(r).strip("/") for r in params.get("directories") or [] if str(r).strip("/")]
    return not roots or any(rel == r or rel.startswith(f"{r}/") for r in roots)


async def _manifest(bv: BranchView, source: Any) -> SourceManifest:
    """Le manifeste de la source dans la vue lue : refus distincts pour une source
    inconnue et une source qui n'est pas Git."""
    if not isinstance(source, str) or not is_valid_source_slug(source):
        raise _refusal(
            "source_not_found", f"Aucune source « {source} » dans cet espace.", source=source
        )
    rel = f"{source_rel_dir(source)}/{MANIFEST_FILENAME}"

    def read(root: Path) -> str | None:
        file = root / rel
        if crosses_link(root, file) or not file.is_file():
            return None
        return file.read_text(encoding="utf-8")

    text = await bv.read(read)
    if text is None:
        raise _refusal(
            "source_not_found",
            f"Aucune source « {source} » dans la vue {bv.view} (view='draft' pour une "
            "source du brouillon).",
            source=source,
        )
    try:
        manifest = parse_manifest(text)
    except ManifestError:
        raise _refusal(
            "source_manifest_invalid",
            f"Le manifeste de la source « {source} » est illisible : corrigez-le d'abord.",
            source=source,
        ) from None
    if manifest.type != GIT_SOURCE_TYPE:
        raise _refusal(
            "source_not_git",
            f"La source « {source} » n'est pas une source Git ({manifest.type}) : elle n'a "
            "pas de fichiers à lire.",
            source=source,
        )
    return manifest


def _clone(ctx: PrimitiveContext, bv: BranchView, source: str) -> Path:
    """Le clone de la source sur le volume, s'il a été descendu (par une collecte)."""
    downloader: SourceDownloader = ctx.state.source_downloader
    try:
        clone = downloader.source_path(bv.space.id, source)
    except SourceDownloadError:
        raise _refusal(
            "source_not_found", f"Aucune source « {source} » dans cet espace.", source=source
        ) from None
    if not (clone / ".git").is_dir():
        raise _refusal(
            "source_not_downloaded",
            f"Le code de la source « {source} » n'a pas encore été descendu : lancez une "
            "collecte (collect_source).",
            source=source,
        )
    return clone


async def _commit(clone: Path) -> dict[str, str | None]:
    """Le commit du clone lu et sa date : la réponse dit de quel état du code il
    s'agit, pour savoir s'il a pu bouger depuis la collecte."""
    env = git_env(clone.parent, None, "", None)
    code, out, _ = await run_git(["log", "-1", "--format=%H%x00%cI"], clone, env)
    if code != 0 or "\x00" not in out:
        return {"commit": None, "commit_date": None}
    sha, date = out.strip().split("\x00", 1)
    return {"commit": sha, "commit_date": date}


def _decode(data: bytes) -> tuple[str, str] | None:
    """(texte, encodage), ou None pour un binaire. UTF-8 d'abord (avec ou sans BOM),
    puis Windows-1252, encore courant dans du code ancien ; Latin-1 en dernier, qui
    décode tout."""
    if b"\x00" in data[:_BINARY_PROBE]:
        return None
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data[3:].decode("utf-8"), "utf-8-sig"
        except UnicodeDecodeError:
            pass
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return None  # pragma: no cover — latin-1 décode tout


def split_lines(text: str) -> list[str]:
    """Les lignes, fins de ligne gardées, découpées sur « \\n » seulement : la ligne N
    est celle que donne `x-ossie-source.line` (comptée à partir de 1). Un fichier qui
    finit par une fin de ligne n'a pas de ligne vide de plus. `str.splitlines` coupe
    aussi sur \\r, \\x0c, \\u2028… : un « \\r » seul ou un saut de page décaleraient les
    numéros par rapport aux parseurs."""
    lines = text.split("\n")
    out = [f"{line}\n" for line in lines[:-1]]
    if lines[-1]:
        out.append(lines[-1])
    return out


def _file(clone: Path, rel: str, manifest: SourceManifest, path: str) -> Path:
    """Le fichier du clone, contrôlé sur le disque : aucun lien sur le chemin, fichier
    ordinaire, de ceux que la collecte lit."""
    target = clone / rel
    if crosses_link(clone, target):
        raise _refusal(
            "source_file_link",
            "Le chemin passe par un lien symbolique du dépôt : il ne se lit pas.",
            received=path,
        )
    if not _collected(rel, manifest):
        raise _refusal(
            "source_file_excluded",
            "Ce fichier est exclu par le manifeste de la source (exclusions ou "
            "sous-répertoires) : la collecte ne le lit pas, il ne se lit pas ici non plus.",
            received=path,
        )
    if not target.exists():
        raise _refusal(
            "source_file_not_found",
            f"Aucun fichier « {rel} » dans le code descendu de la source "
            "(list_documents avec filters.directory pour voir les fichiers).",
            received=path,
        )
    if not target.is_file():
        raise _refusal(
            "source_file_not_a_file",
            f"« {rel} » n'est pas un fichier (un répertoire : list_documents avec "
            "filters.directory).",
            received=path,
        )
    return target


def _range(lines: LineRange, total: int) -> tuple[int, int]:
    start = lines.start or 1
    end = lines.end or total
    if start < 1 or end < start:
        raise _refusal(
            "source_file_lines_invalid",
            "La plage de lignes va de line_start (à partir de 1) à line_end, qui n'est pas "
            "avant line_start.",
            line_start=lines.start,
            line_end=lines.end,
            line_count=total,
        )
    if total and start > total:
        raise _refusal(
            "source_file_lines_invalid",
            f"Le fichier n'a que {total} lignes.",
            line_start=lines.start,
            line_end=lines.end,
            line_count=total,
        )
    return start, min(end, total)


def _within_limit(rel: str, size: int, path: str) -> None:
    if size > MAX_READ_BYTES:
        raise _refusal(
            "source_file_over_limit",
            f"« {rel} » pèse {size} octets, au-delà des {MAX_READ_BYTES} octets d'un fichier "
            "que la collecte analyse : il ne se lit pas ici, même par plages. Lire plutôt les "
            "fichiers qui l'utilisent, ou chercher le texte voulu dans les autres fichiers "
            "(list_documents avec filters.text).",
            size_bytes=size,
            max_bytes=MAX_READ_BYTES,
            received=path,
        )


def _loaded(target: Path) -> tuple[bytes, tuple[str, str, list[str]] | None]:
    """Le contenu du fichier et, pour un texte, (texte, encodage, lignes) ; None pour un
    binaire."""
    data = target.read_bytes()
    if len(data) > MAX_READ_BYTES:
        return data, None
    decoded = _decode(data)
    if decoded is None:
        return data, None
    text, encoding = decoded
    return data, (text, encoding, split_lines(text))


async def read_source_file(
    ctx: PrimitiveContext,
    bv: BranchView,
    identity: Mapping[str, Any],
    lines: LineRange,
    max_bytes: int,
) -> dict[str, Any]:
    """La réponse de `read_document` pour un fichier du code d'une source."""
    unknown = [k for k in identity if k not in ("source", "path")]
    if unknown or "source" not in identity or "path" not in identity:
        raise PrimitiveError(
            "write_identity_invalid",
            document_type=DOCUMENT_TYPE,
            message="L'identité d'un fichier source est {source, path} (path relatif à la "
            "racine du dépôt, comme x-ossie-source.file).",
            received=dict(identity),
        )
    source = identity["source"]
    rel = check_path(identity["path"])
    manifest = await _manifest(bv, source)
    clone = _clone(ctx, bv, source)
    target = _file(clone, rel, manifest, identity["path"])
    _within_limit(rel, target.stat().st_size, identity["path"])
    # Lecture, décodage et découpage hors de la boucle d'événements.
    data, decoded = await asyncio.to_thread(_loaded, target)
    # Le fichier a pu grossir entre sa taille lue et sa lecture.
    _within_limit(rel, len(data), identity["path"])
    if decoded is None:
        raise _refusal(
            "source_file_binary",
            f"« {rel} » est un fichier binaire : seuls les fichiers texte se lisent.",
            received=identity["path"],
        )
    text, encoding, all_lines = decoded
    total = len(all_lines)
    ranged = lines.start is not None or lines.end is not None
    start, end = _range(lines, total) if ranged else (1, total)
    chosen = "".join(all_lines[start - 1 : end]) if ranged else text
    if len(chosen.encode("utf-8")) > max_bytes:
        raise _refusal(
            "source_file_too_large",
            f"« {rel} » ({total} lignes) dépasse la taille d'une réponse "
            f"({max_bytes} octets) : lisez-le par plages (line_start, line_end).",
            line_count=total,
            max_bytes=max_bytes,
            received=identity["path"],
        )
    return {
        "view": bv.view,
        "document_type": DOCUMENT_TYPE,
        "identity": {"source": source, "path": rel},
        "path": rel,
        "version": git_blob_sha(data),
        "unpublished": False,
        "content": {
            "text": chosen,
            "encoding": encoding,
            "line_count": total,
            "line_start": start if total else 0,
            "line_end": end if total else 0,
            "size_bytes": len(data),
            **await _commit(clone),
        },
    }


def _files(clone: Path, directory: str, manifest: SourceManifest) -> Iterator[tuple[str, Path]]:
    """Les fichiers d'un répertoire du clone (`""` : tout le dépôt) et de ses
    sous-répertoires, de ceux que la collecte lit, dans l'ordre des chemins, sans suivre
    aucun lien."""
    base = clone / directory if directory else clone
    if crosses_link(clone, base) or not base.is_dir():
        return
    for current, dirs, files in os.walk(base, followlinks=False):
        here = Path(current)
        # Les liens vers des répertoires sont écartés (os.walk ne les suit pas, mais
        # les liste) ; `.git` n'est jamais parcouru.
        dirs[:] = sorted(d for d in dirs if d != ".git" and not (here / d).is_symlink())
        for name in sorted(files):
            file = here / name
            if file.is_symlink() or not file.is_file():
                continue
            rel = file.relative_to(clone).as_posix()
            if _collected(rel, manifest):
                yield rel, file


def _walk(clone: Path, directory: str, manifest: SourceManifest) -> tuple[list[Item], bool]:
    """Les fichiers d'un répertoire, pour la liste. Vrai en second : le parcours s'est
    arrêté à `MAX_WALKED` fichiers."""
    items: list[Item] = []
    for rel, file in _files(clone, directory, manifest):
        if len(items) >= MAX_WALKED:
            return items, True
        items.append(
            Item(
                identity={"source": manifest.slug, "path": rel},
                name=rel,
                path=rel,
                summary={"size_bytes": file.stat().st_size},
            )
        )
    return items, False


# --- Recherche ------------------------------------------------------------------------------


def _matcher(query: ListQuery) -> Callable[[str], bool]:
    """Ce qui reconnaît une ligne trouvée, d'après `text` ou `pattern` (et `case`)."""
    text = query.filters.get("text")
    pattern = query.filters.get("pattern")
    if text is not None and pattern is not None:
        raise _refusal(
            "source_search_both",
            "Donnez filters.text (texte littéral) ou filters.pattern (expression), pas les deux.",
        )
    wanted = text if text is not None else pattern
    if not isinstance(wanted, str) or not wanted:
        raise _refusal(
            "source_search_empty",
            "Le texte (ou l'expression) cherché ne peut pas être vide.",
            received=wanted,
        )
    if "\n" in wanted:
        raise _refusal(
            "source_search_multiline",
            "La recherche se fait ligne à ligne : le texte cherché tient sur une ligne.",
            received=wanted,
        )
    ignore_case = query.filters.get("case") == "insensitive"
    if pattern is not None:
        try:
            compiled = linear_re.compile(pattern, ignore_case=ignore_case)
        except Exception as exc:  # re2.error : syntaxe hors de RE2
            raise _refusal(
                "source_search_pattern_invalid",
                "L'expression ne se lit pas en syntaxe RE2 (ni regard avant ou arrière, ni "
                f"référence arrière) : {exc}.",
                received=pattern,
            ) from None
        return lambda line: compiled.search(line) is not None
    if ignore_case:
        folded = wanted.casefold()
        return lambda line: folded in line.casefold()
    return lambda line: wanted in line


def _shown(line: str) -> str:
    text = line.rstrip("\r\n")
    return text if len(text) <= MAX_LINE_CHARS else f"{text[:MAX_LINE_CHARS]}…"


@dataclass
class _Search:
    """Ce qu'une recherche a parcouru, pour la réponse."""

    items: list[Item]
    files: int = 0
    large: int = 0
    truncated: bool = False


def _search_clone(
    clone: Path,
    directory: str,
    manifest: SourceManifest,
    found: Callable[[str], bool],
    state: _Search,
) -> None:
    """Cherche dans les fichiers du clone ; s'arrête au plafond de lignes ou de fichiers."""
    for rel, file in _files(clone, directory, manifest):
        if state.files >= MAX_SEARCHED_FILES:
            state.truncated = True
            return
        state.files += 1
        if file.stat().st_size > MAX_SEARCHED_BYTES:
            state.large += 1
            continue
        decoded = _decode(file.read_bytes())
        if decoded is None:
            continue
        lines = split_lines(decoded[0])
        for index, line in enumerate(lines):
            if not found(line):
                continue
            if len(state.items) >= MAX_MATCHES:
                state.truncated = True
                return
            before = lines[max(0, index - CONTEXT_LINES) : index]
            after = lines[index + 1 : index + 1 + CONTEXT_LINES]
            state.items.append(
                Item(
                    identity={"source": manifest.slug, "path": rel},
                    name=f"{rel}:{index + 1}",
                    path=rel,
                    summary={
                        "line": index + 1,
                        "text": _shown(line),
                        "before": [_shown(b) for b in before],
                        "after": [_shown(a) for a in after],
                    },
                )
            )


def _searched(query: ListQuery) -> bool:
    return query.filters.get("text") is not None or query.filters.get("pattern") is not None


async def search_source_files(
    ctx: PrimitiveContext, bv: BranchView, query: ListQuery
) -> tuple[list[Item], dict[str, Any]]:
    """Les lignes trouvées dans le code d'une source, ou de toutes les sources Git de
    l'espace : une source nommée qui ne se lit pas est refusée ; sans source nommée, celles
    qui ne se lisent pas (pas Git, code pas encore descendu) sont passées et dites."""
    found = _matcher(query)
    directory = query.filters.get("directory")
    rel = check_path(directory) if directory is not None else ""
    named = query.identity.get("source")
    slugs = [named] if named is not None else await bv.read(list_source_slugs)
    state = _Search([])
    searched: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for slug in slugs:
        try:
            manifest = await _manifest(bv, slug)
            clone = _clone(ctx, bv, manifest.slug)
        except PrimitiveError as exc:
            if named is not None:
                raise
            skipped.append({"source": str(slug), "reason": exc.code})
            continue
        if rel and crosses_link(clone, clone / rel):
            raise _refusal(
                "source_file_link",
                "Le chemin passe par un lien symbolique du dépôt : il ne se lit pas.",
                received=directory,
            )
        await asyncio.to_thread(_search_clone, clone, rel, manifest, found, state)
        searched.append({"source": manifest.slug, **await _commit(clone)})
        if state.truncated:
            break
    facts: dict[str, Any] = {
        "sources": searched,
        "files_searched": state.files,
        "truncated": state.truncated,
        "max_matches": MAX_MATCHES,
    }
    if directory is not None:
        facts["directory"] = rel
    if state.large:
        facts["files_too_large"] = state.large
    if skipped:
        facts["sources_skipped"] = skipped
    return state.items, facts


async def list_source_files(
    ctx: PrimitiveContext, bv: BranchView, query: ListQuery
) -> tuple[list[Item], dict[str, Any]]:
    """La liste de `list_documents` pour les fichiers du code d'une source : la source
    (identité) et un répertoire (filtre) sont obligatoires. Avec `text` ou `pattern`, la
    recherche (`search_source_files`)."""
    if _searched(query) or query.filters.get("case") is not None:
        return await search_source_files(ctx, bv, query)
    source = query.identity.get("source")
    if source is None:
        raise _refusal(
            "source_file_source_required",
            "Donnez la source (identity.source) dont lister les fichiers.",
        )
    directory = query.filters.get("directory")
    if directory is None:
        raise _refusal(
            "source_file_directory_required",
            "Donnez un répertoire du dépôt (filters.directory) : la liste de tout le dépôt "
            "est refusée.",
        )
    rel = check_path(directory)
    manifest = await _manifest(bv, source)
    clone = _clone(ctx, bv, source)
    if crosses_link(clone, clone / rel):
        raise _refusal(
            "source_file_link",
            "Le chemin passe par un lien symbolique du dépôt : il ne se lit pas.",
            received=directory,
        )
    items, truncated = await asyncio.to_thread(_walk, clone, rel, manifest)
    facts: dict[str, Any] = {"directory": rel, **await _commit(clone)}
    if truncated:
        facts["truncated"] = True
    return items, facts
