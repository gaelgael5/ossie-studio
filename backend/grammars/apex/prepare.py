"""Source de la grammaire Apex compilée seule pour l'image du serveur (ticket d1b32028).

Lancé par l'étape « grammaire-apex » du Dockerfile, jamais par le serveur.

La source est **celle du poste de développement** : la source publiée (sdist) du paquet
`tree-sitter-language-pack`, à la version et à l'empreinte inscrites dans `uv.lock`. On
n'en garde que la grammaire Apex (`parsers/apex/src` : `parser.c` et ses en-têtes), on la
pose dans `src/` à côté de ce fichier, et la version du paquet devient la version de la
grammaire (`VERSION`). Même source, même version : le parseur lit pareil et la version
inscrite au manifeste technique ne bouge que si la grammaire change.

usage : python prepare.py <uv.lock> <dossier du paquet de la grammaire>
"""

from __future__ import annotations

import hashlib
import io
import sys
import tarfile
import tomllib
import urllib.request
from pathlib import Path, PurePosixPath

PACK = "tree-sitter-language-pack"
LANGUAGE = "apex"
# Fichiers gardés de la grammaire : le code C engendré et ses en-têtes.
_KEPT_SUFFIXES = (".c", ".h")


class SourceError(Exception):
    """Source de la grammaire introuvable, altérée ou incomplète."""


def pack_sdist(lock_text: str) -> tuple[str, str, str]:
    """(version, adresse, empreinte sha256) de la source publiée du paquet, lues dans
    `uv.lock`."""
    lock = tomllib.loads(lock_text)
    for package in lock.get("package", []):
        if package.get("name") != PACK:
            continue
        sdist = package.get("sdist") or {}
        url, digest = sdist.get("url"), str(sdist.get("hash") or "")
        if not url or not digest.startswith("sha256:"):
            raise SourceError(f"{PACK} : pas de source publiée avec empreinte dans uv.lock")
        return str(package["version"]), str(url), digest.removeprefix("sha256:")
    raise SourceError(f"{PACK} absent de uv.lock")


def checked(data: bytes, sha256: str) -> bytes:
    """Le contenu, s'il a bien l'empreinte attendue."""
    found = hashlib.sha256(data).hexdigest()
    if found != sha256:
        raise SourceError(f"empreinte inattendue : {found} au lieu de {sha256}")
    return data


def extract(archive: bytes, version: str, dest: Path) -> list[str]:
    """Pose dans `dest/src` la seule grammaire Apex de l'archive ; rend les chemins posés."""
    root = PurePosixPath(f"tree_sitter_language_pack-{version}", "parsers", LANGUAGE, "src")
    written: list[str] = []
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar.getmembers():
            path = PurePosixPath(member.name)
            if not member.isfile() or not path.is_relative_to(root):
                continue
            relative = path.relative_to(root)
            if ".." in relative.parts or relative.suffix not in _KEPT_SUFFIXES:
                continue
            handle = tar.extractfile(member)
            if handle is None:
                continue
            target = dest / "src" / Path(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(handle.read())
            written.append(relative.as_posix())
    if "parser.c" not in written:
        raise SourceError(f"{root}/parser.c absent de l'archive")
    return sorted(written)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        sys.stderr.write("usage : python prepare.py <uv.lock> <dossier du paquet>\n")
        return 2
    lock, dest = Path(argv[1]), Path(argv[2])
    version, url, sha256 = pack_sdist(lock.read_text(encoding="utf-8"))
    with urllib.request.urlopen(url, timeout=300) as response:  # noqa: S310 (adresse de uv.lock)
        archive = checked(response.read(), sha256)
    files = extract(archive, version, dest)
    (dest / "VERSION").write_text(version + "\n", encoding="utf-8")
    sys.stderr.write(f"grammaire {LANGUAGE} de {PACK} {version} : {', '.join(files)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
