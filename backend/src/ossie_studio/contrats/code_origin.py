"""D'où vient, dans le code, un contrat reconstruit par la collecte (ticket docflow
9ec29768).

La collecte écrit dans chaque contrat reconstruit (`sources/code_contracts.py`) ce que le
code déclare : dans `info`, la classe (`x-ossie-class`, fichier de schéma raw), ou le
fichier des fonctions libres (`x-ossie-file`), le module (`x-ossie-module`) et la source
(`x-ossie-source-name`) ; sur chaque opération, la méthode (`x-ossie-function`), son
fichier et sa ligne (`x-ossie-source`), ses rôles et politiques ; à la racine, les points
d'entrée non placés (`x-ossie-unplaced`) et écartés (`x-ossie-collisions`). Ce module les
lit et les rend à l'écran, avec les liens vers la forge que l'appelant calcule
(`ForgeLinker`) : l'écran ne fabrique jamais d'adresse de forge.

**La source** : celle de la version marquée depuis raw quand il y en a une ; sinon (une
copie déposée d'un document reconstruit) `x-ossie-source-name`, que la collecte écrit
depuis ce ticket — une copie plus ancienne n'a pas de source connue : le fichier et la
ligne restent affichés en texte, sans lien vers la forge ni vers l'explorateur raw.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ossie_studio.contrats.compare_read import openapi_method_key
from ossie_studio.contrats.format import (
    FORMAT_OPENAPI,
    Contract,
    ContractVersion,
    version_content_path,
)
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.forges.source_links import ForgeLinker
from ossie_studio.sources.code_contracts import CODE_CONTRACT_SUFFIX, ORIGIN, SOURCE_NAME_KEY
from ossie_studio.sources.paths import is_valid_source_slug

_HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


@dataclass(frozen=True)
class CodePlace:
    """Un point d'entrée dans le code : sa méthode, son fichier et sa ligne."""

    name: str = ""
    file: str = ""
    line: int | None = None

    def payload(self, link: ForgeLinker | None) -> dict[str, Any]:
        return {
            "function": self.name,
            "file": self.file,
            "line": self.line,
            "forge_url": link(self.file, self.line) if link is not None and self.file else None,
        }


@dataclass(frozen=True)
class CodeOperation:
    verb: str
    path: str
    place: CodePlace
    roles: tuple[str, ...] = ()
    policies: tuple[str, ...] = ()
    route_attribute: str = ""

    def payload(self, link: ForgeLinker | None) -> dict[str, Any]:
        return {
            **self.place.payload(link),
            "roles": list(self.roles),
            "policies": list(self.policies),
            "route_attribute": self.route_attribute,
        }


@dataclass(frozen=True)
class CodeOrigin:
    """Ce qu'un contrat reconstruit dit de son origine dans le code."""

    source: str = ""
    class_file: str = ""
    file: str = ""
    module_file: str = ""
    operations: tuple[CodeOperation, ...] = ()
    unplaced: tuple[tuple[CodePlace, str, str], ...] = ()  # (point, verbe, raison)
    collisions: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def main_file(self) -> str:
        """Le fichier que « Ouvrir dans la forge » ouvre en tête de la version : celui des
        fonctions libres, sinon celui de la classe — le fichier de ses méthodes, le plus
        cité (une classe partielle peut s'étendre sur plusieurs fichiers)."""
        if self.file:
            return self.file
        counts: dict[str, int] = {}
        for op in self.operations:
            if op.place.file:
                counts[op.place.file] = counts.get(op.place.file, 0) + 1
        return max(counts, key=lambda f: counts[f]) if counts else ""

    def payload(self, link: ForgeLinker | None) -> dict[str, Any]:
        main = self.main_file
        return {
            "source": self.source,
            "class_file": self.class_file,
            "file": self.file,
            "module_file": self.module_file,
            "main_file": main,
            "main_forge_url": link(main, None) if link is not None and main else None,
            # Clé : « VERBE chemin », comme les opérations de la lecture facile.
            "operations": {f"{op.verb} {op.path}": op.payload(link) for op in self.operations},
            "unplaced": [
                {**place.payload(link), "verb": verb, "reason": reason}
                for place, verb, reason in self.unplaced
            ],
            "collisions": [
                {
                    "verb": c["verb"],
                    "path": c["path"],
                    "kept": c["kept"].payload(link),
                    "dropped": [d.payload(link) for d in c["dropped"]],
                }
                for c in self.collisions
            ],
        }

    def method_payload(self, method_key: str, link: ForgeLinker | None) -> dict[str, Any] | None:
        """La méthode de la comparaison `method_key` (`compare_read.openapi_method_key`),
        avec ses liens et ceux de la classe ; None si le contrat ne l'a pas."""
        for op in self.operations:
            if openapi_method_key(op.verb, op.path) == method_key:
                return {
                    **op.payload(link),
                    "source": self.source,
                    "class_file": self.class_file,
                }
        return None


def _str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _strings(value: object) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _place(value: object) -> CodePlace:
    data = value if isinstance(value, Mapping) else {}
    line = data.get("line")
    return CodePlace(
        _str(data.get("name")),
        _str(data.get("file")),
        line if isinstance(line, int) and not isinstance(line, bool) and line > 0 else None,
    )


def _roles(op: Mapping[str, Any]) -> tuple[str, ...]:
    """Les rôles cités, à plat : ceux de `x-ossie-roles` (écrits quand les combinaisons
    sont trop nombreuses pour `security`), sinon ceux des exigences `security`. L'écran
    les liste ; le détail « et / ou » reste lisible dans l'onglet Swagger."""
    out: list[str] = []
    groups = op.get("x-ossie-roles")
    if isinstance(groups, list):
        for group in groups:
            out += _strings(group)
    else:
        for requirement in op.get("security") or []:
            if isinstance(requirement, Mapping):
                for roles in requirement.values():
                    out += _strings(roles)
    return tuple(dict.fromkeys(out))


def _operation(verb: str, path: str, op: Mapping[str, Any]) -> CodeOperation:
    source = op.get("x-ossie-source")
    place = _place(source)
    return CodeOperation(
        verb.upper(),
        path,
        CodePlace(_str(op.get("x-ossie-function")), place.file, place.line),
        _roles(op),
        tuple(_strings(op.get("x-ossie-policies"))),
        _str(op.get("x-ossie-route-attribute")),
    )


def is_code_document(doc: object) -> bool:
    info = doc.get("info") if isinstance(doc, Mapping) else None
    return isinstance(info, Mapping) and info.get("x-ossie-origin") == ORIGIN


# `x-ossie-origin: code` dans le texte d'un fichier déposé, YAML ou JSON, guillemets ou non.
_ORIGIN_TEXT = re.compile(rb"""["']?x-ossie-origin["']?\s*:\s*["']?code\b""")


def version_from_code(
    root: Path, raw: RawContracts | None, contract: Contract, version: ContractVersion
) -> bool:
    """La version est-elle reconstruite depuis le code (ticket 17e78b64 : la fiche propose
    alors de générer la description) ? Une version marquée depuis raw l'est quand elle
    pointe un `*.code.openapi.yaml`, que seule la reconstruction écrit (toujours avec
    `x-ossie-origin: code`) : aucune lecture en base. Une copie déposée l'est quand son
    texte porte la marque : recherche dans les octets plutôt que lecture du YAML, la
    fiche d'un contrat de quelques Mo ne doit pas tout charger pour un bouton."""
    if contract.format != FORMAT_OPENAPI or version.written:
        return False
    if not version.deposited:
        return version.path.endswith(CODE_CONTRACT_SUFFIX)
    rel = version_content_path(root, raw, contract, version)
    if rel is None:
        return False
    try:
        return _ORIGIN_TEXT.search((root / rel).read_bytes()) is not None
    except OSError:
        return False


def read_code_origin(doc: object, source: str = "") -> CodeOrigin | None:
    """L'origine d'un document reconstruit depuis le code ; None pour un autre document
    (un OpenAPI déposé n'a rien de nouveau à l'écran). `source` : celle de la version
    marquée depuis raw, qui l'emporte sur celle que le document nomme."""
    if not isinstance(doc, Mapping) or not is_code_document(doc):
        return None
    info: Mapping[str, Any] = doc["info"]
    named = source or _str(info.get(SOURCE_NAME_KEY))
    operations: list[CodeOperation] = []
    paths = doc.get("paths")
    for path, item in paths.items() if isinstance(paths, Mapping) else ():
        if not isinstance(item, Mapping):
            continue
        for verb in _HTTP_METHODS:
            op = item.get(verb)
            if isinstance(op, Mapping):
                operations.append(_operation(verb, str(path), op))
    unplaced = tuple(
        (_place(u), _str(u.get("verb")), _str(u.get("reason")))
        for u in doc.get("x-ossie-unplaced") or []
        if isinstance(u, Mapping)
    )
    collisions = tuple(
        {
            "verb": _str(c.get("verb")),
            "path": _str(c.get("path")),
            "kept": _place(c.get("kept")),
            "dropped": [_place(d) for d in c.get("dropped") or []],
        }
        for c in doc.get("x-ossie-collisions") or []
        if isinstance(c, Mapping)
    )
    return CodeOrigin(
        source=named if is_valid_source_slug(named) else "",
        class_file=_str(info.get("x-ossie-class")),
        file=_str(info.get("x-ossie-file")),
        module_file=_str(info.get("x-ossie-module")),
        operations=tuple(operations),
        unplaced=unplaced,
        collisions=collisions,
    )
