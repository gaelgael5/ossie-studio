"""Usages des niveaux de classification (ticket docflow 71b8151e, reste de e9759db9) :
« utilisé par : n assets · n champs » sur chaque niveau, et réécriture des assets qui
portent un niveau quand on le renomme, dans le même enregistrement du brouillon."""

from __future__ import annotations

from pathlib import Path

import yaml
from fastapi import FastAPI

from ossie_studio.governance import actions, repo
from ossie_studio.governance.classification_rules import (
    effect_errors,
    parse_rule,
    read_classification_rules,
    rule_path,
    write_classification_rule,
)
from ossie_studio.governance.usage import classification_usages, rename_level
from ossie_studio.sources.asset_files import load_asset, write_asset
from tests.space_fixture import ApiSpace
from tests.test_curation_referentiel_links import ASSET, _fresh_caches, sp  # noqa: F401

SCHEME_YAML = """id: sens
name: Sensibilité
levels:
  - {name: Public, short_name: PUB, rank: 1}
  - {name: Interne, short_name: INT, rank: 2}
"""


def _write(root: Path, name: str, asset: dict) -> Path:
    file = root / "sources/app/assets" / name
    file.parent.mkdir(parents=True, exist_ok=True)
    write_asset(file, {"$id": name, "title": name, "type": "object", **asset})
    return file


def test_compte_et_renomme_objet_champs_et_listes(tmp_path: Path) -> None:
    a = _write(tmp_path, "a.schema.yaml", {
        "x-classification": {"sens": "Interne"},
        "properties": {"email": {"type": "string", "x-classification": {"sens": "Interne"}},
                       "nom": {"type": "string", "x-classification": {"tags": ["X", "Interne"]}}},
    })  # fmt: skip
    b = _write(tmp_path, "b.schema.yaml", {"x-classification": {"sens": "Public"}})
    usages = classification_usages(tmp_path)
    levels = usages.levels
    assert (levels[("sens", "Interne")].assets, levels[("sens", "Interne")].fields) == (1, 1)
    assert (levels[("sens", "Public")].assets, levels[("sens", "Public")].fields) == (1, 0)
    assert levels[("tags", "Interne")].fields == 1  # même nom, autre schéma : compté à part
    assert levels[("tags", "X")].fields == 1
    # Par schéma, un champ multi-valeurs compte une fois.
    assert (usages.schemes["sens"].assets, usages.schemes["sens"].fields) == (2, 1)
    assert (usages.schemes["tags"].assets, usages.schemes["tags"].fields) == (0, 1)

    assert rename_level(tmp_path, "sens", "Interne", "Usage interne") == 1
    asset = load_asset(a)
    assert asset["x-classification"] == {"sens": "Usage interne"}
    assert asset["properties"]["email"]["x-classification"] == {"sens": "Usage interne"}
    # L'autre schéma n'est pas touché, ni l'asset qui ne porte pas le niveau.
    assert asset["properties"]["nom"]["x-classification"] == {"tags": ["X", "Interne"]}
    assert load_asset(b)["x-classification"] == {"sens": "Public"}

    assert rename_level(tmp_path, "tags", "X", "Y") == 1
    assert load_asset(a)["properties"]["nom"]["x-classification"] == {"tags": ["Y", "Interne"]}


async def test_utilise_par_et_renommage_reecrit_les_assets(sp: ApiSpace, app: FastAPI) -> None:  # noqa: F811
    url = f"{sp.base}/governance/classifications"
    r = await sp.client.post(f"{url}/import", json={"yaml": SCHEME_YAML})
    assert r.status_code == 201, r.text
    r = await sp.client.put(
        f"{sp.base}/sources/app/curation/classify",
        json={
            "path": ASSET,
            "obj": {"sens": ["Interne"]},
            "fields": {"statut": {"sens": ["Interne"]}},
        },
    )
    assert r.status_code == 200, r.text

    scheme = next(s for s in (await sp.client.get(url)).json()["schemes"] if s["id"] == "sens")
    levels = {lv["name"]: lv for lv in scheme["levels"]}
    assert (levels["Interne"]["used_assets"], levels["Interne"]["used_fields"]) == (1, 1)
    assert (levels["Public"]["used_assets"], levels["Public"]["used_fields"]) == (0, 0)
    assert (scheme["used_assets"], scheme["used_fields"]) == (1, 1)

    level = levels["Interne"]
    body = {k: level[k] for k in ("name", "short_name", "rank", "description", "color")}
    r = await sp.client.put(
        f"{url}/sens/levels/{level['id']}", json=body | {"name": "Usage interne"}
    )
    assert r.status_code == 200, r.text

    scheme = next(s for s in (await sp.client.get(url)).json()["schemes"] if s["id"] == "sens")
    levels = {lv["name"]: lv for lv in scheme["levels"]}
    assert (levels["Usage interne"]["used_assets"], levels["Usage interne"]["used_fields"]) == (
        1,
        1,
    )
    # Aucune valeur orpheline : le journal ne signale pas de classification invalide.
    assert (await sp.client.get(f"{url}/invalid-values")).json()["values"] == []


# --- Les règles de classification suivent le renommage (ticket 3f9c7583) ---------


def _rule(root: Path, rule_id: str, scheme: str, values: list[str], **extra: object) -> Path:
    data = {"id": rule_id, "name": rule_id, "when": {"field": ["*email*"]}, "scheme": scheme,
            "values": values, **extra}  # fmt: skip
    rule, errors = parse_rule(rule_id, data)
    assert rule is not None, errors
    write_classification_rule(root, rule)
    return root / rule_path(rule_id)


def _level_id(root: Path, scheme_id: str, name: str) -> str:
    scheme = next(s for s in repo.read_schemes(root) if s.id == scheme_id)
    return next(lv.id for lv in scheme.levels if lv.name == name)


def _values(file: Path) -> list[str]:
    values: list[str] = yaml.safe_load(file.read_text(encoding="utf-8"))["values"]
    return values


def test_renommer_un_niveau_reecrit_les_regles_qui_le_posent(tmp_path: Path) -> None:
    levels = [{"name": "Donnée personnelle", "short_name": "DP"}]
    actions.create_scheme(tmp_path, {"name": "RGPD", "id": "rgpd"}, levels)
    emails = _rule(tmp_path, "emails", "rgpd", ["Donnée personnelle"])
    level_id = _level_id(tmp_path, "rgpd", "Donnée personnelle")
    actions.update_level(tmp_path, "rgpd", level_id, {"name": "Données personnelles"})
    assert _values(emails) == ["Données personnelles"]
    schemes = repo.read_schemes(tmp_path)
    [found] = read_classification_rules(tmp_path)
    assert found.rule is not None and effect_errors(found.rule, schemes) == []


def test_renommer_multi_valeurs_ordre_garde_autre_schema_intact_desactivee_suit(
    tmp_path: Path,
) -> None:
    levels = [{"name": n, "short_name": n[:3].upper()} for n in ("Alpha", "Beta", "Gamma")]
    actions.create_scheme(tmp_path, {"name": "Multi", "id": "multi", "multi_value": True}, levels)
    actions.create_scheme(tmp_path, {"name": "Autre", "id": "autre"}, [levels[1]])
    several = _rule(tmp_path, "plusieurs", "multi", ["Alpha", "Beta", "Gamma"])
    disabled = _rule(tmp_path, "eteinte", "multi", ["Beta"], enabled=False)
    other = _rule(tmp_path, "autre-schema", "autre", ["Beta"])
    actions.update_level(tmp_path, "multi", _level_id(tmp_path, "multi", "Beta"), {"name": "Bêta"})
    assert _values(several) == ["Alpha", "Bêta", "Gamma"]
    assert _values(disabled) == ["Bêta"]
    assert yaml.safe_load(disabled.read_text(encoding="utf-8"))["enabled"] is False
    assert _values(other) == ["Beta"]


def test_regle_invalide_ou_illisible_non_reecrite_renommage_passe(tmp_path: Path) -> None:
    levels = [{"name": "Interne", "short_name": "INT"}]
    actions.create_scheme(tmp_path, {"name": "Sens", "id": "sens"}, levels)
    broken = tmp_path / rule_path("cassee")
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("{cassé: [", encoding="utf-8")
    # Valeur inconnue du schéma : la règle est déjà invalide, elle reste telle quelle.
    unknown = _rule(tmp_path, "inconnue", "sens", ["Interne", "Fantôme"])
    before = {f: f.read_bytes() for f in (broken, unknown)}
    level_id = _level_id(tmp_path, "sens", "Interne")
    actions.update_level(tmp_path, "sens", level_id, {"name": "Usage interne"})
    assert {f: f.read_bytes() for f in (broken, unknown)} == before
    assert _level_id(tmp_path, "sens", "Usage interne") == level_id


def test_renommer_vers_le_meme_nom_n_ecrit_aucune_regle(tmp_path: Path) -> None:
    levels = [{"name": "Interne", "short_name": "INT"}]
    actions.create_scheme(tmp_path, {"name": "Sens", "id": "sens"}, levels)
    rule = _rule(tmp_path, "interne", "sens", ["Interne"])
    stamp = rule.stat().st_mtime_ns
    level_id = _level_id(tmp_path, "sens", "Interne")
    actions.update_level(tmp_path, "sens", level_id, {"name": "Interne"})
    assert rule.stat().st_mtime_ns == stamp
