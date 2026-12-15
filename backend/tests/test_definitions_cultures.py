"""Les cultures gérées par l'application (Réglages, section « Cultures ») : le fichier
`definitions/_modele/cultures.yaml`, son API et la règle de publication.

Gael, 15/12/2026 : « Dans les réglages ajoute une section pour selectionner les cultures
que l'on veut gérer dans l'application. apres ca dans la liste n'affiche que ce qui est
déclaré comme géré. le choix des cultures est à mettre dans le git. »
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.authz.paths import write_capabilities
from ossie_studio.definitions.format import read_definitions
from ossie_studio.definitions.managed_cultures import (
    CULTURES_PATH,
    ManagedCulturesError,
    read_managed_cultures,
    save_managed_cultures,
)
from ossie_studio.definitions.rules import DefinitionRule
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_definitions_model import _as


def _write(root: Path, text: str) -> None:
    (root / CULTURES_PATH).parent.mkdir(parents=True, exist_ok=True)
    (root / CULTURES_PATH).write_text(text, encoding="utf-8")


def test_sans_fichier_aucune_restriction(tmp_path: Path) -> None:
    assert read_managed_cultures(tmp_path).cultures == ()


def test_enregistre_puis_relit_sous_la_forme_usuelle(tmp_path: Path) -> None:
    assert save_managed_cultures(tmp_path, ["FR-fr", "en-gb", "pt"]) == ("fr-FR", "en-GB", "pt")
    text = (tmp_path / CULTURES_PATH).read_text(encoding="utf-8")
    assert text.endswith("cultures:\n  - fr-FR\n  - en-GB\n  - pt\n")
    assert read_managed_cultures(tmp_path).cultures == ("fr-FR", "en-GB", "pt")


def test_liste_vide_retire_le_fichier(tmp_path: Path) -> None:
    save_managed_cultures(tmp_path, ["fr-FR"])
    assert save_managed_cultures(tmp_path, []) == ()
    assert not (tmp_path / CULTURES_PATH).exists()
    # Rejouer sur une vue sans fichier ne casse rien.
    assert save_managed_cultures(tmp_path, []) == ()


@pytest.mark.parametrize(
    ("raw", "code", "culture"),
    [
        (["fr-FR", "pas un code"], "managed_culture_invalid", "pas un code"),
        (["fr-FR", "FR-fr"], "managed_culture_duplicate", "fr-FR"),
    ],
)
def test_ecriture_refuse_code_invalide_ou_en_double(
    tmp_path: Path, raw: list[str], code: str, culture: str
) -> None:
    with pytest.raises(ManagedCulturesError) as caught:
        save_managed_cultures(tmp_path, raw)
    assert (caught.value.code, caught.value.args_dict) == (code, {"culture": culture})
    assert not (tmp_path / CULTURES_PATH).exists()


def test_lecture_ignore_et_signale_les_entrees_abimees(tmp_path: Path) -> None:
    _write(tmp_path, "cultures:\n  - fr-FR\n  - 12\n  - fr-fr\n  - en-GB\n")
    found = read_managed_cultures(tmp_path)
    assert found.cultures == ("fr-FR", "en-GB")
    assert found.problems == (
        ("managed_culture_invalid", {"culture": "12"}),
        ("managed_culture_duplicate", {"culture": "fr-FR"}),
    )
    rule = [(f.path, f.message_code, f.level, f.args) for f in DefinitionRule().check(tmp_path)]
    assert rule == [
        (CULTURES_PATH, "managed_culture_invalid", "error", {"culture": "12"}),
        (CULTURES_PATH, "managed_culture_duplicate", "error", {"culture": "fr-FR"}),
    ]


def test_liste_mal_formee_signalee_sans_bloquer(tmp_path: Path) -> None:
    _write(tmp_path, "cultures: fr-FR\n")
    found = read_managed_cultures(tmp_path)
    assert found.cultures == ()
    assert [code for code, _ in found.problems] == ["managed_cultures_unreadable"]


def test_yaml_illisible_signale_une_seule_fois(tmp_path: Path) -> None:
    """La règle « fichier lisible » le signale déjà : la règle des définitions se tait."""
    _write(tmp_path, "cultures: [fr-FR\n")
    assert [c for c, _ in read_managed_cultures(tmp_path).problems] == [
        "managed_cultures_unreadable"
    ]
    assert DefinitionRule().check(tmp_path) == []


def test_le_fichier_n_est_jamais_lu_comme_une_definition(tmp_path: Path) -> None:
    save_managed_cultures(tmp_path, ["fr-FR"])
    glossary = read_definitions(tmp_path)
    assert (glossary.definitions, glossary.problems) == ([], [])


def test_ecrire_demande_le_droit_du_modele_des_definitions() -> None:
    assert write_capabilities(CULTURES_PATH) == ("cartographie:write",)


# --- API ---------------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace) -> str:
    return f"{space.base}/definitions/-/cultures"


async def test_enregistrer_dans_le_brouillon_puis_publier(app: FastAPI, space: ApiSpace) -> None:
    empty = await space.client.get(_url(space))
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"path": CULTURES_PATH, "cultures": [], "problems": [], "state": None}
    saved = await space.client.put(_url(space), json={"cultures": ["fr-FR", "en-gb"]})
    assert saved.status_code == 200, saved.text
    assert (saved.json()["cultures"], saved.json()["state"]) == (["fr-FR", "en-GB"], "created")
    assert saved.json()["revision"]
    assert (await space.client.get(_url(space))).json()["cultures"] == ["fr-FR", "en-GB"]
    # Une définition hors des cultures gérées reste acceptée : seules les listes filtrent.
    created = await space.client.post(
        f"{space.base}/definitions",
        json={"key": "livre-de-poche", "term": "Paperback", "text": "x", "culture": "en-US"},
    )
    assert created.status_code == 201, created.text


async def test_refus_par_l_api(space: ApiSpace) -> None:
    refused = await space.client.put(_url(space), json={"cultures": ["fr-FR", "x y"]})
    assert (refused.status_code, refused.json()) == (
        422,
        {"error": "managed_culture_invalid", "error_args": {"culture": "x y"}},
    )
    twice = await space.client.put(_url(space), json={"cultures": ["en", "EN"]})
    assert (twice.status_code, twice.json()["error"]) == (422, "managed_culture_duplicate")
    assert (await space.client.get(_url(space))).json()["cultures"] == []


async def test_liste_publiee_vue_par_tous(app: FastAPI, space: ApiSpace) -> None:
    forge_edit(space, {CULTURES_PATH: "cultures:\n  - de-DE\n  - pas-un-code-du-tout\n"})
    reader = await _as(app, "ana@example.org", ["spaces:read", "definitions:read"])
    try:
        got = (await reader.get(_url(space))).json()
        assert got["cultures"] == ["de-DE"]
        assert got["problems"] == [
            {"code": "managed_culture_invalid", "args": {"culture": "pas-un-code-du-tout"}}
        ]
    finally:
        await reader.aclose()


async def test_droits(app: FastAPI, space: ApiSpace) -> None:
    """Lire : `definitions:read`. Écrire : `cartographie:write` avec `definitions:read`."""
    reader = await _as(app, "ana@example.org", ["spaces:read", "definitions:read"])
    mapper = await _as(app, "bob@example.org", ["spaces:read", "cartographie:write"])
    body = {"cultures": ["fr-FR"]}
    try:
        assert (await reader.get(_url(space))).status_code == 200
        assert (await reader.put(_url(space), json=body)).status_code == 403
        assert (await mapper.get(_url(space))).status_code == 403
        assert (await mapper.put(_url(space), json=body)).status_code == 403
    finally:
        await reader.aclose()
        await mapper.aclose()
