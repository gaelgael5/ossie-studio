"""Usages des niveaux de classification (ticket docflow 71b8151e, reste de e9759db9) :
« utilisé par : n assets · n champs » sur chaque niveau, et réécriture des assets qui
portent un niveau quand on le renomme, dans le même enregistrement du brouillon."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI

from ossie_studio.governance import actions, repo
from ossie_studio.governance.actions import GovernanceRefused
from ossie_studio.governance.builtin_classification_rules import builtin_classification_rules
from ossie_studio.governance.classification_rules import (
    effect_errors,
    parse_rule,
    read_classification_rules,
    rule_path,
    write_builtin_disabled,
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

    # Décision de Gael (ticket 3f9c7583) : supprimer le niveau ou le schéma utilisé est
    # refusé, en listant les assets ; le niveau inutilisé se supprime.
    r = await sp.client.delete(f"{url}/sens/levels/{levels['Usage interne']['id']}")
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "level_in_use"
    assert r.json()["error_args"]["assets"] == [f"app/{ASSET}"]
    assert r.json()["error_args"]["rules"] == []
    r = await sp.client.delete(f"{url}/sens")
    assert r.status_code == 409 and r.json()["error"] == "scheme_in_use"
    r = await sp.client.delete(f"{url}/sens/levels/{levels['Public']['id']}")
    assert r.status_code == 204, r.text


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
    # Le niveau est aussi visé par des règles fournies (`ossie-rgpd-*`) : confirmé.
    actions.update_level(
        tmp_path, "rgpd", level_id, {"name": "Données personnelles"}, confirm_builtin_rules=True
    )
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


# --- Décision de Gael (ticket 3f9c7583) : règles fournies et suppressions ------------

RGPD_LEVELS = [
    {"name": "Non personnelle", "short_name": "NP"},
    {"name": "Donnée personnelle", "short_name": "DP"},
]
# Règles fournies qui posent « Donnée personnelle » (jeu RGPD d'Ossie).
DP_BUILTIN = sorted(
    r.id for r in builtin_classification_rules() if "Donnée personnelle" in r.values
)
SENS_LEVELS = [{"name": "Public", "short_name": "PUB"}, {"name": "Interne", "short_name": "INT"}]


def _rgpd(root: Path) -> str:
    actions.create_scheme(root, {"name": "RGPD", "id": "rgpd"}, RGPD_LEVELS)
    return _level_id(root, "rgpd", "Donnée personnelle")


def _sens(root: Path) -> None:
    actions.create_scheme(root, {"name": "Sens", "id": "sens"}, SENS_LEVELS)


def _refused(fn: Callable[..., object], *args: object, **kwargs: object) -> GovernanceRefused:
    with pytest.raises(GovernanceRefused) as caught:
        fn(*args, **kwargs)
    return caught.value


def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(f.relative_to(root)): f.read_bytes() for f in root.rglob("*") if f.is_file()}


def test_renommer_niveau_vise_par_regle_fournie_sans_confirmation_refuse_rien_ecrit(
    tmp_path: Path,
) -> None:
    level_id = _rgpd(tmp_path)
    before = _snapshot(tmp_path)
    refused = _refused(
        actions.update_level, tmp_path, "rgpd", level_id, {"name": "Données personnelles"}
    )
    assert (refused.code, refused.status) == ("level_rename_breaks_builtin_rules", 409)
    assert DP_BUILTIN and refused.detail["rules"] == DP_BUILTIN
    assert refused.detail["name"] == "Donnée personnelle"
    names = refused.detail["rule_names"]
    assert isinstance(names, list) and len(names) == len(DP_BUILTIN)
    assert _snapshot(tmp_path) == before


def test_renommer_niveau_vise_par_regle_fournie_avec_confirmation_passe(tmp_path: Path) -> None:
    level_id = _rgpd(tmp_path)
    actions.update_level(
        tmp_path, "rgpd", level_id, {"name": "Données personnelles"}, confirm_builtin_rules=True
    )
    assert _level_id(tmp_path, "rgpd", "Données personnelles") == level_id


def test_modifier_sans_renommer_ou_regles_fournies_desactivees_sans_confirmation(
    tmp_path: Path,
) -> None:
    level_id = _rgpd(tmp_path)
    # Seule la couleur change : aucune règle ne cesse de s'appliquer.
    actions.update_level(tmp_path, "rgpd", level_id, {"color": "#ff0000"})
    # Toutes les règles fournies visées sont désactivées par l'espace : rien à prévenir.
    write_builtin_disabled(tmp_path, set(DP_BUILTIN))
    actions.update_level(tmp_path, "rgpd", level_id, {"name": "Données personnelles"})
    assert _level_id(tmp_path, "rgpd", "Données personnelles") == level_id


def test_renommer_niveau_d_un_autre_schema_meme_nom_sans_confirmation(tmp_path: Path) -> None:
    actions.create_scheme(tmp_path, {"name": "Autre", "id": "autre"}, RGPD_LEVELS)
    level_id = _level_id(tmp_path, "autre", "Donnée personnelle")
    actions.update_level(tmp_path, "autre", level_id, {"name": "Perso"})
    assert _level_id(tmp_path, "autre", "Perso") == level_id


def test_supprimer_niveau_utilise_par_un_asset_refuse_en_listant(tmp_path: Path) -> None:
    _sens(tmp_path)
    _write(tmp_path, "b.schema.yaml", {"x-classification": {"sens": "Public"}})
    _write(tmp_path, "a.schema.yaml", {
        "properties": {"email": {"type": "string", "x-classification": {"sens": "Interne"}}},
    })  # fmt: skip
    _write(tmp_path, "c.schema.yaml", {"x-classification": {"sens": ["Interne"]}})
    before = _snapshot(tmp_path)
    level_id = _level_id(tmp_path, "sens", "Interne")
    refused = _refused(actions.delete_level, tmp_path, "sens", level_id)
    assert (refused.code, refused.status) == ("level_in_use", 409)
    assert refused.detail["assets"] == ["app/a.schema.yaml", "app/c.schema.yaml"]
    assert refused.detail["rules"] == [] and refused.detail["count"] == 2
    assert refused.detail["name"] == "Interne"
    assert _snapshot(tmp_path) == before


def test_supprimer_niveau_utilise_par_une_regle_meme_desactivee_refuse(tmp_path: Path) -> None:
    _sens(tmp_path)
    _rule(tmp_path, "eteinte", "sens", ["Interne"], enabled=False)
    _rule(tmp_path, "publique", "sens", ["Public"])
    level_id = _level_id(tmp_path, "sens", "Interne")
    refused = _refused(actions.delete_level, tmp_path, "sens", level_id)
    assert refused.code == "level_in_use"
    assert (refused.detail["rules"], refused.detail["assets"]) == (["eteinte"], [])


def test_supprimer_niveau_vise_par_regle_fournie_active_refuse_desactivee_passe(
    tmp_path: Path,
) -> None:
    level_id = _rgpd(tmp_path)
    refused = _refused(actions.delete_level, tmp_path, "rgpd", level_id)
    assert refused.code == "level_in_use" and refused.detail["rules"] == DP_BUILTIN
    write_builtin_disabled(tmp_path, set(DP_BUILTIN))
    actions.delete_level(tmp_path, "rgpd", level_id)
    assert [lv.name for lv in actions.find_scheme(tmp_path, "rgpd").levels] == ["Non personnelle"]


def test_supprimer_niveau_inutilise_passe_meme_si_le_schema_est_utilise(tmp_path: Path) -> None:
    _sens(tmp_path)
    _write(tmp_path, "b.schema.yaml", {"x-classification": {"sens": "Public"}})
    _rule(tmp_path, "publique", "sens", ["Public"])
    actions.delete_level(tmp_path, "sens", _level_id(tmp_path, "sens", "Interne"))
    assert [lv.name for lv in actions.find_scheme(tmp_path, "sens").levels] == ["Public"]


def test_supprimer_schema_utilise_refuse_en_listant_regles_et_assets(tmp_path: Path) -> None:
    _sens(tmp_path)
    _write(tmp_path, "a.schema.yaml", {
        "properties": {"email": {"type": "string", "x-classification": {"sens": "Public"}}},
    })  # fmt: skip
    _rule(tmp_path, "publique", "sens", ["Public"])
    _rule(tmp_path, "autre", "autre", ["Public"])
    before = _snapshot(tmp_path)
    refused = _refused(actions.delete_scheme, tmp_path, "sens")
    assert (refused.code, refused.status) == ("scheme_in_use", 409)
    assert refused.detail["rules"] == ["publique"] and refused.detail["scheme_id"] == "sens"
    assert refused.detail["assets"] == ["app/a.schema.yaml"] and refused.detail["count"] == 1
    assert _snapshot(tmp_path) == before


def test_supprimer_schema_vise_par_regles_fournies_actives_refuse(tmp_path: Path) -> None:
    _rgpd(tmp_path)
    refused = _refused(actions.delete_scheme, tmp_path, "rgpd")
    assert refused.code == "scheme_in_use"
    provided = sorted(r.id for r in builtin_classification_rules() if r.scheme == "rgpd")
    assert refused.detail["rules"] == provided and refused.detail["assets"] == []
    write_builtin_disabled(tmp_path, set(provided))
    actions.delete_scheme(tmp_path, "rgpd")
    assert repo.read_schemes(tmp_path) == []


def test_supprimer_schema_inutilise_passe(tmp_path: Path) -> None:
    _sens(tmp_path)
    actions.delete_scheme(tmp_path, "sens")
    assert repo.read_schemes(tmp_path) == []
