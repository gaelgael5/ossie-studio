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
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError
from ossie_studio.mcp_surface.document_type_base import Item, ListFilter, ListQuery
from ossie_studio.sources.collect import DEFAULT_EXCLUSIONS, is_excluded
from ossie_studio.sources.download import SourceDownloader, SourceDownloadError
from ossie_studio.sources.explorer import GIT_SOURCE_TYPE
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
# Une liste ne parcourt pas un dépôt sans fin : au-delà, elle s'arrête et le dit
# (`truncated`), l'agent resserre le répertoire.
MAX_WALKED = 20_000

DIRECTORY = ListFilter(
    "directory",
    "Required: a directory of the repository, relative to its root (e.g. 'src/orders'). "
    "The files of this directory and of its sub-directories are listed. Listing the whole "
    "repository is refused.",
)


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
    data = await asyncio.to_thread(target.read_bytes)
    decoded = _decode(data)
    if decoded is None:
        raise _refusal(
            "source_file_binary",
            f"« {rel} » est un fichier binaire : seuls les fichiers texte se lisent.",
            received=identity["path"],
        )
    text, encoding = decoded
    all_lines = split_lines(text)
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


def _walk(clone: Path, directory: str, manifest: SourceManifest) -> tuple[list[Item], bool]:
    """Les fichiers d'un répertoire du clone et de ses sous-répertoires, de ceux que la
    collecte lit, sans suivre aucun lien. Vrai en second : le parcours s'est arrêté à
    `MAX_WALKED` fichiers."""
    base = clone / directory
    items: list[Item] = []
    if crosses_link(clone, base) or not base.is_dir():
        return items, False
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
            if not _collected(rel, manifest):
                continue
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


async def list_source_files(
    ctx: PrimitiveContext, bv: BranchView, query: ListQuery
) -> tuple[list[Item], dict[str, Any]]:
    """La liste de `list_documents` pour les fichiers du code d'une source : la source
    (identité) et un répertoire (filtre) sont obligatoires."""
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
