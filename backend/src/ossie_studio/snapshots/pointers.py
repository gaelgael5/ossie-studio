"""Les pointeurs des clichés d'un document, dans Git (ticket 713ea657).

Git ne tient que les GUID, sous la clé `cliches` du `<document>.extend.yaml` : jamais les
paramètres de calcul (cadre, format, empreinte), qui vivent dans l'index du volume des
clichés. Les autres clés du fichier sont gardées telles quelles. Un genre dont le fichier
de pointeurs a ses propres règles (mise en page d'un diagramme de datasets, ticket
91a40b5e) passe son écriture (`write`).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.roundtrip import write_yaml

POINTERS_KEY = "cliches"
_SNAPSHOT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


def is_snapshot_id(value: object) -> bool:
    """Un GUID de cliché, tel que le serveur les crée (UUID v4 en minuscules)."""
    return isinstance(value, str) and bool(_SNAPSHOT_ID.fullmatch(value))


def _load(path: Path) -> dict[str, Any] | None:
    """Le contenu du fichier, ou None s'il manque, est un lien ou ne se lit pas."""
    if path.is_symlink() or not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def read_pointers(root: Path, rel: str) -> list[str]:
    """Les GUID listés dans le fichier, dans leur ordre ; une entrée mal formée est
    ignorée (rien n'y renvoie)."""
    data = _load(root / rel) or {}
    found = data.get(POINTERS_KEY)
    if not isinstance(found, list):
        return []
    return list(dict.fromkeys(i for i in found if is_snapshot_id(i)))


def write_pointers(root: Path, rel: str, ids: list[str]) -> None:
    """Écrit la liste des GUID ; vide, la clé disparaît, et le fichier avec elle s'il ne
    portait rien d'autre."""
    path = root / rel
    data = dict(_load(path) or {})
    if ids:
        data[POINTERS_KEY] = list(dict.fromkeys(ids))
    else:
        data.pop(POINTERS_KEY, None)
    if data:
        write_yaml(path, data)
    elif path.is_file() and not path.is_symlink():
        path.unlink()


Write = Callable[[Path, str, list[str]], None]


def add_pointer(root: Path, rel: str, snapshot_id: str, write: Write = write_pointers) -> None:
    write(root, rel, [*read_pointers(root, rel), snapshot_id])


def remove_pointer(root: Path, rel: str, snapshot_id: str, write: Write = write_pointers) -> None:
    ids = read_pointers(root, rel)
    if snapshot_id in ids:
        write(root, rel, [i for i in ids if i != snapshot_id])
