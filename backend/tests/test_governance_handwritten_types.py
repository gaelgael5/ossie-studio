"""Défaut D4 (campagne du 24/12/2026) : un fichier de gouvernance écrit à la main avec un
mauvais type (`links` en liste, `properties` en texte, `levels: 3`) faisait lever les
lecteurs, donc échouer la validation de tout l'espace et répondre 500 aux écrans de
gouvernance. Il est désormais lu (champ vide), nommé par la validation, et le reste de
l'espace fonctionne."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.drafts.validation import run_rules
from ossie_studio.governance.repo import read_schemes, read_tags
from ossie_studio.governance.rules import GovernanceRule
from tests.space_fixture import Rebased, forge_edit, make_api_space

TAGS = "governance/tags"
SCHEMES = "governance/classifications"


def _put(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text)


def _named(view: Path) -> set[tuple[str, str, str]]:
    return {
        (f.path, f.message_code, f.args.get("field", ""))
        for f in run_rules(view, [GovernanceRule()])
    }


@pytest.mark.parametrize(
    ("text", "field"),
    [
        ("id: pii\nlinks:\n  - https://example.com/doc\n", "links"),
        ("id: pii\nproperties: confidentiel\n", "properties"),
        ("id: pii\nlinks: 3\n", "links"),
    ],
)
def test_tag_au_champ_de_mauvais_type_lu_et_nomme(tmp_path: Path, text: str, field: str) -> None:
    _put(tmp_path, f"{TAGS}/ok.yaml", "id: ok\n")
    _put(tmp_path, f"{TAGS}/pii.yaml", text)
    tags = {t.id: t for t in read_tags(tmp_path)}
    assert set(tags) == {"ok", "pii"}
    assert tags["pii"].links == {} or field != "links"
    assert tags["pii"].properties == {} or field != "properties"
    named = _named(tmp_path)
    assert (f"{TAGS}/pii.yaml", "governance_field_type_invalid", field) in named
    assert not any(path == f"{TAGS}/ok.yaml" for path, _code, _field in named)


@pytest.mark.parametrize("levels", ["3", "abc", "{a: 1}"])
def test_classification_aux_niveaux_de_mauvais_type_lue_et_nommee(
    tmp_path: Path, levels: str
) -> None:
    _put(
        tmp_path,
        f"{SCHEMES}/ok.yaml",
        "id: ok\nname: OK\nlevels:\n  - {name: Bas, short_name: B}\n",
    )
    _put(tmp_path, f"{SCHEMES}/s.yaml", f"id: s\nname: S\nlevels: {levels}\n")
    schemes = {s.id: s for s in read_schemes(tmp_path)}
    assert set(schemes) == {"ok", "s"}
    assert schemes["s"].levels == []
    assert [lv.name for lv in schemes["ok"].levels] == ["Bas"]
    assert (f"{SCHEMES}/s.yaml", "governance_field_type_invalid", "levels") in _named(tmp_path)


@pytest.mark.parametrize("text", ["", "id: 3\n", "id: [a]\n", "info: texte libre\n"])
def test_autres_formes_ecrites_a_la_main_sans_exception(tmp_path: Path, text: str) -> None:
    _put(tmp_path, f"{TAGS}/x.yaml", text)
    _put(tmp_path, f"{SCHEMES}/x.yaml", text + "display_order: true\n")
    read_tags(tmp_path)
    read_schemes(tmp_path)
    assert not any(code.startswith("rule_crashed") for _p, code, _f in _named(tmp_path))


def test_un_champ_vide_n_est_pas_fautif(tmp_path: Path) -> None:
    _put(tmp_path, f"{TAGS}/a.yaml", "id: a\nlinks:\nproperties: {}\n")
    _put(tmp_path, f"{SCHEMES}/a.yaml", "id: a\nname: A\nlevels: []\n")
    assert not any(code == "governance_field_type_invalid" for _p, code, _f in _named(tmp_path))


@pytest.fixture
async def admin(client: AsyncClient, app: FastAPI, tmp_path: Path) -> Rebased:
    return Rebased(client, await make_api_space(client, app, tmp_path))


async def test_ecrans_de_gouvernance_repondent_avec_le_fichier_fautif(admin: Rebased) -> None:
    forge_edit(
        admin.space,
        {
            f"{TAGS}/pii.yaml": "id: pii\nlinks:\n  - https://example.com/doc\n",
            f"{TAGS}/sain.yaml": "id: sain\n",
            f"{SCHEMES}/s.yaml": "id: s\nname: S\nlevels: 3\n",
        },
    )
    tags = await admin.get("/api/governance/tags")
    assert tags.status_code == 200, tags.text
    stored = {t["id"] for t in tags.json()["tags"] if t["stored"]}
    assert {"pii", "sain"} <= stored
    schemes = await admin.get("/api/governance/classifications")
    assert schemes.status_code == 200, schemes.text
    created = await admin.post("/api/governance/tags", json={"id": "gouvernance/autre"})
    assert created.status_code == 201, created.text
