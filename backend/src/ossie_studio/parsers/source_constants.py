"""Table des constantes d'une source, partagée par les parseurs qui lisent les
annotations ou décorateurs sans exécuter le code (Python, ticket 4adb0ec3 ; Java et
Kotlin, ticket 72995883)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ossie_studio.parsers.conventions import SchemaReadError, dump_schema, load_schema


class Constants:
    """Les constantes de module et de classe d'une source (`ADMIN = "admin"`,
    `class Roles: ADMIN = "admin"`, `static final String ADMIN = "ADMIN"`), par nom
    qualifié (`app.roles.ADMIN`, `app.roles.Roles.ADMIN`), et les noms qualifiés des
    énumérations.

    Un nom écrit `X` dans le module `m` vise `m.X` s'il existe, sinon toute constante
    dont le nom qualifié finit par `.X` (`Roles.ADMIN` vise `app.roles.Roles.ADMIN`,
    `roles.ADMIN` vise `app.roles.ADMIN`) : lue si toutes les candidates ont la même
    valeur, non résolue sinon — on ne devine pas."""

    def __init__(
        self, values: Mapping[str, str | int] | None = None, enums: Iterable[str] = ()
    ) -> None:
        self.values = dict(values or {})
        self.enums = frozenset(enums)

    @staticmethod
    def _candidates(names: Iterable[str], text: str, module: str) -> list[str]:
        local = f"{module}.{text}" if module else text
        pool = list(names)
        if local in pool:
            return [local]
        return [q for q in pool if q == text or q.endswith("." + text)]

    def value(self, text: str, module: str = "") -> str | int | None:
        found = {self.values[q] for q in self._candidates(self.values, text, module)}
        return found.pop() if len(found) == 1 else None

    def is_enum(self, text: str, module: str = "") -> bool:
        return bool(text) and bool(self._candidates(self.enums, text, module))


NO_CONSTANTS = Constants()


# --- Index des constantes d'un parseur (`constants-<parseur>.yaml`) ---------------------------


def load_index(text: str | None, version: int) -> dict[str, Any]:
    """Les entrées par fichier d'un index de parseur, vides si la version change."""
    if not text:
        return {}
    try:
        data = load_schema(text)
    except SchemaReadError:
        return {}
    if isinstance(data, dict) and data.get("version") == version:
        files = data.get("files")
        return files if isinstance(files, dict) else {}
    return {}


def _table(entries: dict[str, Any]) -> Constants:
    values: dict[str, str | int] = {}
    enums: list[str] = []
    for entry in entries.values():
        if isinstance(entry, dict):
            values.update(entry.get("constants") or {})
            enums += entry.get("enums") or []
    return Constants(values, enums)


@dataclass
class ConstantsRun:
    """L'index des constantes d'un passage : son texte, la table de la source, et les
    fichiers inchangés à relire parce qu'une constante ou une énumération qu'ils
    nomment a changé."""

    text: str
    table: Constants
    stale: set[str]


def constants_index(
    previous_text: str | None,
    files: dict[str, bytes],
    crcs: dict[str, str],
    force: bool,
    *,
    language: str,
    version: int,
    read: Callable[[str, bytes], dict[str, Any]],
) -> ConstantsRun:
    """L'index des constantes d'un parseur : par fichier, son empreinte et ce que
    `read` y trouve — `constants` (nom qualifié → valeur), `enums` (noms qualifiés),
    `uses` (noms employés là où une constante change ce qu'on lit). Un fichier
    inchangé reprend son entrée sans relecture ; un fichier est à relire s'il emploie
    le nom final d'une constante dont la valeur change, ou d'une énumération qui
    apparaît ou disparaît."""
    previous = load_index(previous_text, version)
    entries: dict[str, Any] = {}
    for path in sorted(files):
        old = previous.get(path)
        if not force and isinstance(old, dict) and old.get("checksum") == crcs.get(path):
            entries[path] = old
            continue
        entries[path] = {"checksum": crcs.get(path, ""), **read(path, files[path])}
    before, after = _table(previous), _table(entries)
    changed = {
        name.rsplit(".", 1)[-1]
        for name in set(before.values) | set(after.values)
        if before.values.get(name) != after.values.get(name)
    }
    changed |= {name.rsplit(".", 1)[-1] for name in before.enums ^ after.enums}
    stale = {
        path for path, entry in entries.items() if changed.intersection(entry.get("uses") or [])
    }
    text = dump_schema({"language": language, "version": version, "files": entries})
    return ConstantsRun(text=text, table=after, stale=stale)
