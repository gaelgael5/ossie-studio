"""Les codes de problème que le serveur émet vers l'écran ont un texte (ticket G2, epic
0dcc66bc).

L'écran traduit un constat de validation par `cartoProblem_<code>` (règle `carto`, et les
refus de la cartographie qui listent leurs problèmes) ou `validation_<code>` (les autres
règles) ; sans texte, il affiche le code brut. La liste de ces codes est partagée avec
l'écran (`frontend/src/problemCodes.json`), comme celle des codes d'erreur d'API
(`errorCodes.json`) : ce test vérifie qu'elle reflète le serveur, `frontend/src/i18n.test.ts`
qu'elle a ses textes en français et en anglais.

Ce qui est relevé, par un parcours `ast` comme `_carto_codes_raised` de `test_errors.py` :
- `cartoProblem` : les codes littéraux passés à `Problem(...)` dans `cartographie/` ;
- `validation` : les codes littéraux (ou constantes de module) passés à `Finding(...)` dans
  tout le serveur, à `_crash_finding(...)` (une règle qui a levé) et à l'aide `add(...)` de
  la règle de gouvernance, plus les codes de `ROUTED` ci-dessous.

Ce qui ne l'est pas, faute de se lire dans le source :
- les codes construits à l'exécution : `f"{kind}_invalid"`, `f"{kind}_missing"`,
  `f"{kind}_unreadable"` (`cartographie/diagram.py`, un texte par genre de fichier),
  `f"value_{validator}"` (`referentiels/values.py`, un par mot-clé du schéma) ;
- les codes passés par une variable (`Problem(path, code)`, `Finding(..., p.code, ...)`) :
  leur valeur vient d'un autre relevé, ou de `ROUTED`.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

_SOURCES = Path(__file__).resolve().parents[1] / "src" / "ossie_studio"
_SHARED = Path(__file__).resolve().parents[2] / "frontend" / "src" / "problemCodes.json"

# Problèmes hors de la cartographie qu'une règle rend tels quels en constat
# (`Finding(..., p.code, ...)`), donc sous `validation_<code>`.
ROUTED = {
    # `ReferentielRule` : un fichier de valeurs qui n'est pas une liste.
    "values_not_list",
    # `ImportRule` : l'opération d'un import d'API trop longue.
    "import_rest_operation_invalid",
}


def _module_of(file: Path) -> str:
    return ".".join(("ossie_studio", *file.relative_to(_SOURCES).with_suffix("").parts))


def _own_constants(tree: ast.Module) -> dict[str, str]:
    """Les constantes de texte de niveau module d'un fichier (`NOM = "code"`)."""
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        value = node.value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            out.update({t.id: value.value for t in targets if isinstance(t, ast.Name)})
    return out


def _trees() -> dict[str, tuple[Path, ast.Module]]:
    return {
        _module_of(file): (file, ast.parse(file.read_text(encoding="utf-8")))
        for file in _SOURCES.rglob("*.py")
    }


def _constants_of(module: str, tree: ast.Module, own: dict[str, dict[str, str]]) -> dict[str, str]:
    """Les constantes visibles dans un module : les siennes, et celles qu'il importe
    nommément (`from ossie_studio.x import NOM`). Deux modules peuvent donner le même nom à
    deux codes différents : le nom se résout dans le module qui l'emploie."""
    out = dict(own[module])
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module in own:
            for alias in node.names:
                value = own[node.module].get(alias.name)
                if value is not None:
                    out[alias.asname or alias.name] = value
    return out


def _code(node: ast.expr, constants: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    return None


def _calls(folder: Path, name: str, position: int) -> set[str]:
    """Les codes lisibles passés en `position` aux appels de `name` sous `folder`."""
    trees = _trees()
    own = {module: _own_constants(tree) for module, (_, tree) in trees.items()}
    codes: set[str] = set()
    for module, (file, tree) in trees.items():
        if not file.is_relative_to(folder):
            continue
        constants = _constants_of(module, tree, own)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if getattr(node.func, "id", getattr(node.func, "attr", None)) != name:
                continue
            arg = node.args[position] if len(node.args) > position else None
            if arg is None:
                arg = next(
                    (k.value for k in node.keywords if k.arg in {"code", "message_code"}), None
                )
            code = _code(arg, constants) if arg is not None else None
            if code:
                codes.add(code)
    return codes


def carto_problem_codes() -> set[str]:
    return _calls(_SOURCES / "cartographie", "Problem", 1)


def validation_codes() -> set[str]:
    findings = _calls(_SOURCES, "Finding", 3)
    crashes = _calls(_SOURCES / "drafts", "_crash_finding", 3)
    governance = _calls(_SOURCES / "governance", "add", 1)
    return findings | crashes | governance | ROUTED


def _shared() -> dict[str, list[str]]:
    return json.loads(_SHARED.read_text(encoding="utf-8"))


def test_le_releve_voit_les_appels() -> None:
    assert {"object_key_mismatch", "relation_self", "type_slug_invalid"} <= carto_problem_codes()
    assert {
        "rule_crashed",
        "rule_crashed_unlocated",
        "dataset_description_missing",
    } <= validation_codes()
    assert "governance_field_type_invalid" in validation_codes()


def test_la_liste_partagee_reflete_les_codes_de_probleme_du_serveur() -> None:
    """Un code ajouté au serveur doit entrer dans `problemCodes.json` (et y recevoir ses
    textes, vérifiés côté écran) ; un code retiré doit en sortir."""
    shared = _shared()
    assert sorted(shared["cartoProblem"]) == sorted(carto_problem_codes())
    assert sorted(shared["validation"]) == sorted(validation_codes())
