"""Lecteur TypeScript : la taille de ce que les alias de type ajoutent est bornée (ticket
953e418e).

Un alias de type non objet n'a pas de schéma à lui : son corps est recopié à chaque emploi.
Des alias qui s'emploient les uns les autres multipliaient donc le résultat à chaque niveau,
jusqu'à épuiser la mémoire pour un fichier de quelques centaines d'octets.
"""

from __future__ import annotations

import threading
from typing import Any

import pytest
import yaml

from ossie_studio.parsers import typescript
from ossie_studio.parsers.base import ParsedObject
from ossie_studio.parsers.typescript import TypeScriptParser


def _parse(text: str) -> list[ParsedObject]:
    return TypeScriptParser().parse({"src/rayon.ts": text.encode()})


def _fast(text: str, seconds: float = 1.0) -> list[ParsedObject]:
    """Les objets lus dans `text` ; échec s'ils ne sont pas rendus en `seconds` (le calcul
    est joué dans un fil : une lecture sans borne ne retient pas la suite de tests)."""
    box: list[Any] = []

    def run() -> None:
        try:
            box.append(_parse(text))
        except BaseException as exc:
            box.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), f"toujours en lecture après {seconds:g} s"
    if isinstance(box[0], BaseException):
        raise box[0]
    return box[0]  # type: ignore[no-any-return]


def _size(objects: list[ParsedObject]) -> int:
    return sum(len(o.schema) + len(o.extend or "") for o in objects)


def _properties(objects: list[ParsedObject], key: str = "src-rayon-rayon") -> dict[str, Any]:
    schema = next(o.schema for o in objects if o.key == key)
    return yaml.safe_load(schema)["properties"]  # type: ignore[no-any-return]


def _nested(levels: int, width: int = 10) -> str:
    """L'entrée du ticket : chaque alias emploie `width` fois l'alias du niveau inférieur."""
    lines = ["export type A0 = string;"]
    for level in range(1, levels + 1):
        lines.append(f"export type A{level} = [{', '.join([f'A{level - 1}'] * width)}];")
    lines.append(f"export interface Rayon {{ p: A{levels}; titre: string; q: A1 }}")
    return "\n".join(lines) + "\n"


# --- Critères 1 et 2 : des alias imbriqués ------------------------------------------------


@pytest.mark.parametrize("levels", [5, 6, 12, 40])
def test_alias_imbriques_lus_vite_et_sans_gonfler(levels: int) -> None:
    objects = _fast(_nested(levels))
    assert _size(objects) < 1_000_000
    properties = _properties(objects)
    # L'alias trop grand est rendu tel qu'écrit, non résolu ; le reste ne change pas.
    assert properties["p"] == {"x-unresolved-type": f"A{levels}", "x-visibility": "public"}
    assert properties["titre"] == {"type": "string", "x-visibility": "public"}
    assert properties["q"]["prefixItems"] == [{"type": "string"}] * 10


def test_alias_generiques_imbriques() -> None:
    """La même forme par des alias génériques, avec un argument différent à chaque emploi."""
    lines = ["export type G0<T> = [T];"]
    for level in range(1, 7):
        uses = ", ".join(f"G{level - 1}<[T, '{i}']>" for i in range(10))
        lines.append(f"export type G{level}<T> = [{uses}];")
    lines.append("export interface Rayon { p: G6<string>; q: G0<number> }")
    objects = _fast("\n".join(lines))
    assert _size(objects) < 1_000_000
    properties = _properties(objects)
    assert properties["p"] == {"x-unresolved-type": "G6<string>", "x-visibility": "public"}
    assert properties["q"]["prefixItems"] == [{"type": "number"}]


# --- La somme des emplois est bornée elle aussi -------------------------------------------


def _many_uses(parts: int, uses: int, *, generic: bool = False) -> str:
    """Un seul grand alias, employé par beaucoup de propriétés."""
    body = ", ".join(["string"] * parts)
    head, use = ("Fiche<T>", "Fiche<string>") if generic else ("Fiche", "Fiche")
    fields = " ".join(f"p{i}: {use};" for i in range(uses))
    return (
        f"export type {head} = [{body}];\nexport type Code = string | null;\n"
        f"export interface Rayon {{ {fields} code: Code }}\n"
    )


@pytest.mark.parametrize("generic", [False, True])
def test_grand_alias_employe_partout(generic: bool) -> None:
    """Chaque emploi tient dans la borne, pas leur somme : le grand alias est rendu non
    résolu partout, de la même façon ; un petit alias du même fichier est toujours lu."""
    text = _many_uses(3000, 3000, generic=generic)
    objects = _fast(text, 5.0)
    assert _size(objects) < 20 * len(text)
    properties = _properties(objects)
    rendered = {str(properties[f"p{i}"]) for i in range(3000)}
    assert len(rendered) == 1 and "x-unresolved-type" in rendered.pop()
    assert properties["code"] == {"type": ["string", "null"], "x-visibility": "public"}


@pytest.mark.parametrize(
    "body",
    [
        "keyof {" + "a" * 20_000 + ": string }",
        " | ".join(f"'valeur numéro {i}'" for i in range(800)),
        "[{ " + "b" * 20_000 + ": string }]",
    ],
    ids=["texte", "valeurs", "nom-de-champ"],
)
def test_long_texte_recopie_compte_dans_la_taille(body: str) -> None:
    """Un corps court en nombre de types peut être long en texte : il se recopie aussi."""
    fields = " ".join(f"p{i}: Gros;" for i in range(2000))
    text = f"export type Gros = {body};\nexport interface Rayon {{ {fields} }}\n"
    assert _size(_fast(text, 5.0)) < 100 * len(text)


def test_corps_d_un_alias_generique_examine_une_fois(monkeypatch: pytest.MonkeyPatch) -> None:
    """Le corps d'un alias générique dit si un paramètre y reste en texte : la réponse ne
    dépend pas de l'emploi (ticket 019bc7ab)."""
    examined: list[str] = []
    original = typescript._uses_param_as_text

    def spy(ref: Any, params: set[str]) -> bool:
        if ref.kind == "tuple":
            examined.append(",".join(sorted(params)))
        return original(ref, params)

    monkeypatch.setattr(typescript, "_uses_param_as_text", spy)
    fields = " ".join(f"p{i}: Fiche<string>; q{i}: Cote<string, number>;" for i in range(50))
    properties = _properties(
        _parse(
            "export type Fiche<É> = [É, keyof Livre];\n"
            "export type Cote<A, B> = [B, A];\n"
            "export type Champs<T> = [T, keyof T];\n"
            "export type Jamais<T> = [T];\n"
            f"export interface Rayon {{ {fields} c: Champs<string>; d: Champs<number> }}\n"
        )
    )
    assert sorted(examined) == ["A,B", "T", "É"]
    for i in range(50):
        assert properties[f"p{i}"]["prefixItems"] == [
            {"type": "string"},
            {"x-unresolved-type": "keyof Livre"},
        ]
        assert properties[f"q{i}"]["prefixItems"] == [{"type": "number"}, {"type": "string"}]
    assert properties["c"]["x-unresolved-type"] == "Champs<string>"
    assert properties["d"]["x-unresolved-type"] == "Champs<number>"


def test_alias_a_nombreux_parametres_examine_en_temps_lineaire() -> None:
    """Le texte gardé d'un alias est découpé une fois en noms, et non cherché une fois par
    paramètre : 600 paramètres et 600 parties en texte se lisent en moins d'une seconde
    (ticket 019bc7ab, reste à faire)."""
    count = 600
    params = ", ".join(f"P{i}" for i in range(count))
    parts = ", ".join(f"keyof X{i}" for i in range(count))
    objects = _fast(
        f"export type G<{params}> = [{parts}];\n"
        f"export interface Rayon {{ g: G<{', '.join(['string'] * count)}> }}\n"
    )
    items = _properties(objects)["g"]["prefixItems"]
    assert len(items) == count
    assert items[0] == {"x-unresolved-type": "keyof X0"}


@pytest.mark.parametrize(
    ("alias", "resolved"),
    [
        ("export type G<T> = [T, keyof T];", False),
        ("export type G<T> = [T, keyof Tx];", True),
        ("export type G<T> = [T, keyof X<T>];", False),
        ("export type G<É> = [É, keyof Ét];", True),
        ("export type G<É> = [É, keyof Livre[É]];", False),
        ("export type G<$T> = [$T, keyof $T];", False),
        ("export type G<T> = [T, keyof $T];", True),
        ("export type G<T> = [T, keyof T$];", True),
    ],
)
def test_parametre_nomme_dans_un_texte(alias: str, resolved: bool) -> None:
    """Un paramètre est reconnu dans un texte gardé quand il y est écrit comme un nom
    entier, lettres accentuées et `$` compris (ticket 019bc7ab)."""
    arg = "string"
    prop = _properties(_parse(f"{alias}\nexport interface Rayon {{ g: G<{arg}> }}\n"))["g"]
    assert ("x-unresolved-type" not in prop) is resolved, prop


def test_methodes_bornees_comme_les_champs() -> None:
    text = _nested(8) + "export class Caisse { ranger(p: A8): A8 { return p; } }\n"
    objects = _fast(text)
    entry = yaml.safe_load(next(o.extend for o in objects if o.extend))["methods"][0]
    assert entry["parameters"][0]["schema"] == {"x-unresolved-type": "A8"}
    assert entry["returns"]["schema"] == {"x-unresolved-type": "A8"}


# --- Critère 3 : cas limites --------------------------------------------------------------


def test_alias_en_cycle_sans_exception() -> None:
    text = (
        "export type Soi = Soi;\nexport type Un = Deux;\nexport type Deux = Un;\n"
        "export interface Rayon { a: Soi; b: Un; c: Deux; titre: string }\n"
    )
    properties = _properties(_fast(text))
    assert set(properties) == {"a", "b", "c", "titre"}
    assert all("type" not in properties[name] for name in "abc")


def test_alias_qui_se_cite_en_eventail_sans_exception() -> None:
    """Un type récursif à beaucoup de branches s'arrêtait à la profondeur, pas à la taille."""
    branches = " | ".join(f"['op{i}', Expr, Expr]" for i in range(20))
    text = f"export type Expr = number | {branches};\nexport interface Rayon {{ p: Expr }}\n"
    properties = _properties(_fast(text))
    assert properties["p"] == {"x-unresolved-type": "Expr", "x-visibility": "public"}


def test_fichier_vide() -> None:
    assert _parse("") == []


# --- Critère 4 : un alias ordinaire ne change pas -----------------------------------------


def test_alias_ordinaires_developpes_comme_avant() -> None:
    text = (
        "export type Référence = string;\n"
        "export type Prix = { montant: number }[];\n"
        "export type Ligne = [Référence, Prix];\n"
        "export type Page<T> = T[] | null;\n"
        "export interface Rayon { une: Ligne; page: Page<Ligne>; seule: Référence }\n"
    )
    properties = _properties(_parse(text))
    price = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"montant": {"type": "number", "x-visibility": "public"}},
            "required": ["montant"],
        },
    }
    line = {"type": "array", "prefixItems": [{"type": "string"}, price]}
    assert properties["une"] == {**line, "x-visibility": "public"}
    assert properties["seule"] == {"type": "string", "x-visibility": "public"}
    assert properties["page"]["items"] == line


def test_type_recursif_courant_developpe_comme_avant() -> None:
    """Le type JSON récursif, courant dans un dépôt : employé cent fois, il est encore lu."""
    fields = " ".join(f"p{i}: Json;" for i in range(100))
    text = (
        "export type Json = string | number | boolean | null | Json[] | Record<string, Json>;\n"
        f"export interface Rayon {{ {fields} }}\n"
    )
    properties = _properties(_fast(text, 5.0))
    assert all("oneOf" in properties[f"p{i}"] for i in range(100))
