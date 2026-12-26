"""Lecteur TypeScript : une longue union est lue (ticket 6c071dc5, B1-quinquies).

La grammaire rend `a | b | c` en unions emboîtées à gauche. Le lecteur s'appelait lui-même
une fois par valeur : vers mille valeurs, Python s'arrêtait (`RecursionError`) et le
fichier entier n'était pas lu, même ses objets qui n'emploient pas l'union.
"""

from __future__ import annotations

import random
from typing import Any

import pytest
import yaml

from ossie_studio.parsers import typescript
from ossie_studio.parsers.typescript import TypeScriptParser
from ossie_studio.sources.collect_core import TechManifest, run_collection
from tests.test_source_alias_typescript import _fast, _parse, _properties


def _values(count: int) -> list[str]:
    return [f"i{i}" for i in range(count)]


def _union(values: list[str]) -> str:
    return " | ".join(f"'{v}'" for v in values)


def _rayon(objects: list[Any]) -> dict[str, Any]:
    schema = next(o.schema for o in objects if o.key == "src-rayon-rayon")
    return yaml.safe_load(schema)  # type: ignore[no-any-return]


@pytest.mark.parametrize("count", [1000, 5000])
def test_longue_union_dans_un_alias_et_dans_un_champ(count: int) -> None:
    values = _values(count)
    objects = _fast(
        f"export type Icone = {_union(values)};\n"
        f"export interface Rayon {{ icone: Icone; direct: {_union(values)} }}\n"
        "export interface Caisse { titre: string }\n"
    )
    properties = _properties(objects)
    assert properties["icone"]["enum"] == values
    assert properties["direct"]["enum"] == values
    assert any(o.key == "src-rayon-caisse" for o in objects)


def test_fichier_lu_par_la_collecte() -> None:
    """Le scénario du ticket : la collecte écrit tous les objets du fichier, sans erreur."""
    text = (
        f"export type Icone = {_union(_values(1500))};\n"
        "export interface Rayon { icone: Icone }\n"
        "export interface Caisse { titre: string }\n"
    )
    plan = run_collection(
        {"a.ts": text.encode(), "b.ts": b"export interface Livre { titre: string }"},
        (TypeScriptParser(),),
        TechManifest(),
        {},
    )
    assert plan.errors == []
    assert sorted(plan.writes) == [
        "a-caisse.schema.yaml",
        "a-rayon.schema.yaml",
        "b-livre.schema.yaml",
    ]


def test_null_et_undefined_au_milieu_d_une_longue_union() -> None:
    values = _values(5000)
    with_null = _union(values[:2500]) + " | null | " + _union(values[2500:])
    with_undefined = _union(values[:2500]) + " | undefined | " + _union(values[2500:])
    rayon = _rayon(
        _fast(f"export interface Rayon {{ n: {with_null}; u: {with_undefined}; t: string }}\n")
    )
    assert rayon["properties"]["n"]["enum"] == [*values, None]
    assert rayon["properties"]["u"]["enum"] == values
    assert rayon["required"] == ["t"]


def test_union_de_50000_valeurs_lue_en_temps_lineaire() -> None:
    values = _values(50_000)
    properties = _properties(
        _fast(f"export interface Rayon {{ direct: {_union(values)} }}\n", seconds=5.0)
    )
    assert properties["direct"]["enum"] == values


# --- Le même résultat qu'avant ------------------------------------------------------------

_OPERANDS = (
    "'a'",
    "'b'",
    "1",
    "null",
    "undefined",
    "Livre",
    "Caisse",
    "string",
    "number[]",
    "Livre[]",
    "('c' | Livre)",
    "('d' | null)",
    "(Livre | undefined)",
    "('e' | 'f')[]",
    "Livre & Caisse",
    "{ n: number }",
)


def _recursive(src: bytes, node: Any) -> Any:
    """L'ancienne lecture, un appel par niveau, gardée comme référence."""
    return typescript._union_ref([typescript._type_ref(src, c) for c in node.named_children])


def _mixed_unions() -> list[str]:
    draw = random.Random(6071)  # noqa: S311 — tirage rejouable, pas un secret
    unions = ["('a' | 'b') | (Livre | null) | 'c'", "| 'a' | 'b'", "null | undefined"]
    for _ in range(60):
        unions.append(" | ".join(draw.choice(_OPERANDS) for _ in range(draw.randint(2, 8))))
    return unions


def _schemas(union: str) -> list[tuple[str, str]]:
    objects = _parse(
        "export interface Livre { t: string }\n"
        "export interface Caisse { n: number }\n"
        f"export type A = {union};\n"
        f"export interface Rayon {{ d: {union}; a: A; o?: {union} }}\n"
    )
    return [(o.key, o.schema) for o in objects]


def test_unions_melees_meme_resultat_qu_avant(monkeypatch: pytest.MonkeyPatch) -> None:
    unions = _mixed_unions()
    current = [_schemas(u) for u in unions]
    monkeypatch.setattr(typescript, "_union_chain", _recursive)
    before = [_schemas(u) for u in unions]
    for union, now, then in zip(unions, current, before, strict=True):
        assert now == then, union
