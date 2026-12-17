"""Droits par genre alignés (ticket 7c2b2a5e) : exposer un diagramme demande « modifier »
sur son type (`diagramme:<type>`), « Tout régénérer » demande « modifier » sur chaque type
dont des fiches sont réécrites. Exemples inventés."""

# La fixture importée d'un autre module est reprise en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

from fastapi import FastAPI

from tests.space_fixture import ApiSpace, forge_edit
from tests.test_cartographie_fiches_api import _url as fiches_url
from tests.test_cartographie_fiches_api import sp  # noqa: F401 (fixture)
from tests.test_cartographie_models import space  # noqa: F401 (fixture)
from tests.test_kind_rights_cartographie import WRITE, _as, _profile, _team_member
from tests.test_publication_fiches import fiche
from tests.test_snapshots_api import _list, _take, _volume_files

EXPOSE = [*WRITE, "diagrammes:expose"]
ARCHIMATE = "diagramme:archimate"
APP = "cartographie-objet:application"


async def test_critere_3_exposer_demande_modifier_le_type_de_diagramme(
    app: FastAPI, space: ApiSpace
) -> None:
    """« créer » seulement sur Modèle ArchiMate, malgré `cartographie:write` et le droit
    d'exposer : pas d'« Exposer » à l'écran, la prise d'un cliché est refusée sans rien
    garder. Avec « modifier » : accepté."""
    await _team_member(app, "ana@example.org", await _profile(app, EXPOSE, {ARCHIMATE: ["create"]}))
    async with _as(app, "ana@example.org") as ana:
        listed = await _list(ana, space)
        assert listed["can_expose"] is False
        refused = await _take(ana, space, fingerprint=listed["fingerprint"])
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"] == "kind_forbidden"
        assert refused.json()["error_args"] == {"kind": ARCHIMATE, "action": "update"}
        assert _volume_files(app) == []
    await _team_member(app, "bob@example.org", await _profile(app, EXPOSE, {ARCHIMATE: ["update"]}))
    async with _as(app, "bob@example.org") as bob:
        listed = await _list(bob, space)
        assert listed["can_expose"] is True
        taken = await _take(bob, space, fingerprint=listed["fingerprint"])
        assert taken.status_code == 201, taken.text


async def test_exposer_sans_reglage_comme_avant(app: FastAPI, space: ApiSpace) -> None:
    """Un profil qui ne nomme pas le type de diagramme : le repli `cartographie:write`."""
    await _team_member(app, "cleo@example.org", await _profile(app, EXPOSE, {}))
    async with _as(app, "cleo@example.org") as cleo:
        listed = await _list(cleo, space)
        assert listed["can_expose"] is True
        assert (await _take(cleo, space, fingerprint=listed["fingerprint"])).status_code == 201


async def test_regenerer_un_type_sans_modifier_refuse(app: FastAPI, sp: ApiSpace) -> None:
    """« voir » seulement sur Application : son onglet refuse « Tout régénérer » (403) ;
    sur tout l'espace, le type est ignoré et signalé, aucune fiche n'est réécrite."""
    forge_edit(sp, {fiche("paiement"): "---\nretouchée à la main\n"})
    await _team_member(app, "dan@example.org", await _profile(app, WRITE, {APP: ["view"]}))
    async with _as(app, "dan@example.org") as dan:
        one = await dan.post(fiches_url(sp, "regeneration"), json={"type": "application"})
        assert one.status_code == 403, one.text
        assert one.json()["error_args"] == {"kind": APP, "action": "update"}
        every = await dan.post(fiches_url(sp, "regeneration"), json={"type": None})
        assert every.status_code == 200, every.text
        assert every.json() == {
            "ecrites": [],
            "supprimees": [],
            "types_refuses": ["application"],
            "revision": None,
        }


async def test_regenerer_avec_modifier_sur_le_type(app: FastAPI, sp: ApiSpace) -> None:
    """Un profil qui règle Application avec « modifier » : la
    fiche retouchée est réécrite, rien n'est signalé."""
    forge_edit(sp, {fiche("paiement"): "---\nretouchée à la main\n"})
    kinds = {APP: ["view", "update"]}
    await _team_member(app, "eve@example.org", await _profile(app, WRITE, kinds))
    async with _as(app, "eve@example.org") as eve:
        every = await eve.post(fiches_url(sp, "regeneration"), json={"type": None})
        assert every.status_code == 200, every.text
        assert every.json()["ecrites"] == [fiche("paiement")]
        assert every.json()["types_refuses"] == []
