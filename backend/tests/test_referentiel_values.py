"""Vérifier les valeurs des propriétés liées à un référentiel (ticket docflow 4cbb5f50,
qui reprend e6fc0715). Décisions de Gael du 29/11/2026 : valeurs déclarées dans raw,
écart dans les deux sens, Curation et publication (avertissement)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import model_path, values_path
from ossie_studio.referentiels.values import dump_values
from ossie_studio.sources.asset_files import load_asset, write_asset
from ossie_studio.sources.asset_rules import AssetChecksRule
from ossie_studio.sources.raw_reads import RawState
from ossie_studio.sources.referentiel_links import read_targets
from ossie_studio.sources.referentiel_values import (
    _resolver,
    cited_paths,
    declared_values,
    value_checks,
)
from tests.linked_assets import (
    LEAK_NAME,
    LEAK_SOURCE,
    LINK_FORMS,
    PLAIN_NAME,
    PLAIN_SOURCE,
    has_plain,
    linked_assets,
)
from tests.raw_helpers import forge_collect
from tests.space_fixture import make_api_space
from tests.test_curation_referentiel_links import _fresh_caches  # noqa: F401
from tests.test_raw_explorer import _git_files

STATUTS: dict[str, Any] = {
    "title": "Statuts de commande",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "libelle": {"type": "string"}},
}
VALEURS = [{"code": "OUVERTE"}, {"code": "FACTUREE"}, {"code": "ABANDONNEE"}]
LINK = {"x-referentiel": {"schema": model_path("statuts"), "property": "code"}}
# L'énumération du code, telle qu'un parseur l'écrit : un schéma qui porte `enum`.
ENUM = {"$id": "statut.schema.yaml", "title": "Statut", "x-kind": "enum",
        "enum": ["OUVERTE", "FACTUREE", "CONFIRMEE"]}  # fmt: skip


def test_valeurs_declarees_selon_leur_forme() -> None:
    def resolve(ref: str) -> Any:
        return ENUM if ref == "statut.schema.yaml" else None

    assert declared_values({"type": "string", "enum": ["A", "B"]}, resolve) == ["A", "B"]
    assert declared_values({"$ref": "statut.schema.yaml"}, resolve) == ENUM["enum"]
    assert declared_values({"type": "array", "items": {"enum": ["X"]}}, resolve) == ["X"]
    assert declared_values({"anyOf": [{"$ref": "statut.schema.yaml"}, {"type": "null"}]}, resolve)
    assert declared_values({"type": "string"}, resolve) is None
    assert declared_values({"$ref": "absent.schema.yaml"}, resolve) is None


# Le raw de l'espace, en base (ticket 8e38a05e) : l'énumération n'est pas retenue et
# aucun fichier n'est sous `raw/` dans la vue.
RAW = RawState(
    files={"app": {"statut.schema.yaml": "e", "order.schema.yaml": "o"}},
    texts={("app", "statut.schema.yaml"): dump_schema(ENUM)},
)


def _space(root: Path) -> str:
    """Un référentiel « statuts », l'énumération dans le raw (`RAW`, non retenue) et un
    asset dont la propriété `statut` pointe vers elle et est liée au référentiel."""
    (root / model_path("statuts")).parent.mkdir(parents=True, exist_ok=True)
    (root / model_path("statuts")).write_text(dump_model(STATUTS), encoding="utf-8")
    (root / values_path("statuts")).write_text(dump_values(STATUTS, VALEURS), encoding="utf-8")
    order = {
        "$id": "order.schema.yaml",
        "title": "Order",
        "type": "object",
        "properties": {
            "statut": {"$ref": "statut.schema.yaml", **LINK},
            "canal": {"type": "string", "enum": ["WEB"], **LINK},  # aucune valeur connue
        },
    }
    (root / "sources/app/assets").mkdir(parents=True)
    write_asset(root / "sources/app/assets/order.schema.yaml", order)
    return "sources/app/assets/order.schema.yaml"


def test_ecart_dans_les_deux_sens(tmp_path: Path) -> None:
    _space(tmp_path)
    asset = load_asset(tmp_path / "sources/app/assets/order.schema.yaml")
    targets = read_targets(tmp_path)
    assert cited_paths(asset, targets) == {"statut.schema.yaml"}  # à charger en base
    checks = value_checks(tmp_path, "app", asset, targets, raw=RAW.text)
    statut = checks["statut"]
    assert (statut.referentiel, statut.property) == ("statuts", "code")
    assert statut.missing == ["CONFIRMEE"]  # déclarée, absente du référentiel
    assert statut.unused == ["ABANDONNEE"]  # du référentiel, jamais déclarée
    assert checks["canal"].missing == ["WEB"]


def test_publication_avertit_des_valeurs_absentes(tmp_path: Path) -> None:
    rel = _space(tmp_path)
    rule = AssetChecksRule()
    # La passe charge en base ce que la règle lira, puis la lie à l'état raw.
    assert rule.raw_wanted(tmp_path) == {"app": {"statut.schema.yaml"}}
    found = [
        f for f in rule.bind(RAW).check(tmp_path)
        if f.message_code == "asset_referentiel_values_missing"
    ]  # fmt: skip
    assert {(f.path, f.level, f.args["field"], f.args["values"]) for f in found} == {
        (rel, "warning", "statut", "CONFIRMEE"),
        (rel, "warning", "canal", "WEB"),
    }


async def test_curation_montre_l_ecart_sur_la_propriete(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    space = await make_api_space(client, app, tmp_path)
    files = _git_files()
    files[model_path("statuts")] = dump_model(STATUTS)
    files[values_path("statuts")] = dump_values(STATUTS, VALEURS)
    files["sources/app/raw/statut.schema.yaml"] = dump_schema(ENUM)
    files["sources/app/raw/order.schema.yaml"] = dump_schema(
        {"$id": "order.schema.yaml", "title": "Order", "type": "object", "x-kind": "class",
         "properties": {"statut": {"$ref": "statut.schema.yaml"}, "montant": {"type": "number"}}}
    )  # fmt: skip
    await forge_collect(space.app, space, files)
    base = f"{space.base}/sources/app/curation"
    r = await space.client.post(f"{base}/retain", json={"path": "order.schema.yaml"})
    assert r.status_code == 200, r.text
    r = await space.client.put(
        f"{base}/referentiel-link",
        json={"path": "order.schema.yaml", "referentiel": "statuts", "links": {"statut": "code"}},
    )
    assert r.status_code == 200, r.text
    detail = await space.client.get(
        f"{space.base}/curation-assets/asset", params={"source": "app", "path": "order.schema.yaml"}
    )
    assert detail.status_code == 200, detail.text
    props = {p["name"]: p for p in detail.json()["properties"]}
    assert props["statut"]["referentiel_values"] == {
        "referentiel": "statuts",
        "property": "code",
        "declared": ["OUVERTE", "FACTUREE", "CONFIRMEE"],
        "missing": ["CONFIRMEE"],
        "unused": ["ABANDONNEE"],
    }
    assert props["montant"]["referentiel_values"] is None


# --- Asset cité atteint à travers un lien symbolique (ticket aa40657e) -----------------


@pytest.mark.parametrize("form", LINK_FORMS)
def test_resolveur_asset_en_lien_symbolique_absent(tmp_path: Path, form: str) -> None:
    # `_resolver` lisait l'asset cité dans `assets/` en suivant le lien : le schéma d'un
    # fichier du serveur fournissait l'énumération comparée au référentiel.
    tree = linked_assets(tmp_path, form)
    assert _resolver(tree.root, LEAK_SOURCE, None)(LEAK_NAME) is None
    assert tree.intact()


@pytest.mark.parametrize("form", [f for f in LINK_FORMS if has_plain(f)])
def test_resolveur_asset_ordinaire_voisin_d_un_lien_lu(tmp_path: Path, form: str) -> None:
    tree = linked_assets(tmp_path, form)
    found = _resolver(tree.root, PLAIN_SOURCE, None)(PLAIN_NAME)
    assert isinstance(found, dict) and found["title"] == "Commande"
