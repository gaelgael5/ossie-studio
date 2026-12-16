"""Contrôle des fiches et « Tout régénérer » par l'API (epic bc81f597, ticket 79eb7c44) :
le contrôle lit la branche publiée et n'écrit rien ; la reconstruction corrige le brouillon
de la personne, jamais la branche ; elle demande le droit de modifier la cartographie.

Le calcul et la comparaison sont éprouvés dans `test_cartographie_fiche_check.py` ; ici, la
branche publiée réelle (forge factice), produite par une première publication."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space, set_credential
from tests.test_kind_rights_cartographie import READ, _as, _profile, _team_member
from tests.test_publication_branches import _publish
from tests.test_publication_fiches import ALL, FILES, _add_gabarit, _draft_paths, fiche

ZERO = {"a_jour": 3, "differentes": 0, "manquantes": 0, "en_trop": 0}


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    """L'espace après la première publication du gabarit : la base porte ses fiches."""
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    await _add_gabarit(space)
    await set_credential(app, space)
    response = await _publish(space)
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "merged"
    return space


def _url(sp: ApiSpace, action: str) -> str:
    return f"{sp.base}/cartographie/fiches/{action}"


async def _check(sp: ApiSpace, type_slug: str | None = None) -> dict[str, Any]:
    params = {"type": type_slug} if type_slug else {}
    response = await sp.client.get(_url(sp, "controle"), params=params)
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def _regenerate(sp: ApiSpace, type_slug: str | None = None) -> Any:
    return await sp.client.post(_url(sp, "regeneration"), json={"type": type_slug})


async def test_espace_a_jour_apres_publication(app: FastAPI, sp: ApiSpace) -> None:
    """Critère 1 : sur un espace à jour, rien de différent, manquant ou en trop."""
    checked = await _check(sp)
    assert checked["total"] == ZERO
    assert [(g["type"], g["gabarit"]) for g in checked["gabarits"]] == [
        ("application", "indexation")
    ]
    regenerated = await _regenerate(sp)
    assert regenerated.json() == {
        "ecrites": [],
        "supprimees": [],
        "types_refuses": [],
        "revision": None,
    }
    assert await _draft_paths(app) == []


async def test_ecarts_comptes_puis_corriges_dans_le_brouillon(app: FastAPI, sp: ApiSpace) -> None:
    """Critères 2, 3, 4 et 6 : une fiche retouchée à la main, une fiche supprimée et une
    fiche sans objet sont comptées ; le contrôle n'écrit rien ; « Tout régénérer » corrige
    le brouillon, pas la branche ; relancé, il ne change rien."""
    expected = forge_read(sp, fiche("paiement"))
    forge_edit(
        sp,
        {
            fiche("paiement"): "---\nretouchée à la main\n",
            fiche("annuaire"): None,
            fiche("fantome"): "---\n",
        },
    )
    checked = await _check(sp)
    assert checked["total"] == {"a_jour": 1, "differentes": 1, "manquantes": 1, "en_trop": 1}
    assert await _draft_paths(app) == []  # critère 6
    regenerated = await _regenerate(sp)
    assert regenerated.status_code == 200, regenerated.text
    body = regenerated.json()
    assert body["ecrites"] == [fiche("annuaire"), fiche("paiement")]
    assert body["supprimees"] == [fiche("fantome")]
    assert body["revision"]
    assert await _draft_paths(app) == sorted(
        [fiche("annuaire"), fiche("fantome"), fiche("paiement")]
    )
    # La branche publiée n'a pas bougé : le contrôle voit toujours les mêmes écarts.
    assert (await _check(sp))["total"]["differentes"] == 1
    assert forge_read(sp, fiche("paiement")) == "---\nretouchée à la main\n"
    again = await _regenerate(sp)
    assert again.json() == {"ecrites": [], "supprimees": [], "types_refuses": [], "revision": None}
    # Publiée, la correction rétablit la fiche de la base.
    published = await _publish(sp, "Fiches régénérées")
    assert published.status_code == 200, published.text
    assert forge_read(sp, fiche("paiement")) == expected
    assert forge_read(sp, fiche("fantome")) is None
    assert (await _check(sp))["total"] == ZERO


async def test_depuis_l_onglet_d_un_type(app: FastAPI, sp: ApiSpace) -> None:
    """Critère 5 : la portée d'un type ne compte et ne touche que ses fiches."""
    forge_edit(sp, {fiche("paiement"): "---\nretouchée\n"})
    flux = await _check(sp, "flux")
    assert flux == {
        "gabarits": [],
        "total": {"a_jour": 0, "differentes": 0, "manquantes": 0, "en_trop": 0},
    }
    regenerated = await _regenerate(sp, "flux")
    assert regenerated.json()["ecrites"] == [] and await _draft_paths(app) == []
    application = await _check(sp, "application")
    assert application["total"]["differentes"] == 1
    assert (await _regenerate(sp, "application")).json()["ecrites"] == [fiche("paiement")]
    missing = await sp.client.get(_url(sp, "controle"), params={"type": "inconnu"})
    assert (missing.status_code, missing.json()["error"]) == (404, "carto_type_not_found")


async def test_sans_droit_d_ecriture(app: FastAPI, sp: ApiSpace) -> None:
    """Critère 7 : le contrôle se lance, « Tout régénérer » est refusé."""
    forge_edit(sp, {fiche("paiement"): "---\nretouchée\n"})
    await _team_member(app, "lea@example.org", await _profile(app, READ, {}))
    async with _as(app, "lea@example.org") as lea:
        checked = await lea.get(_url(sp, "controle"))
        assert checked.status_code == 200, checked.text
        assert checked.json()["total"]["differentes"] == 1
        refused = await lea.post(_url(sp, "regeneration"), json={"type": None})
        assert refused.status_code == 403
    assert await _draft_paths(app) == []
    assert all(forge_read(sp, path) is not None for path in ALL)
