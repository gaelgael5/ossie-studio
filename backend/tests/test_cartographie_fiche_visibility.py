"""Fiche refusée sans droit de voir son type (ticket 11e4a372) : l'objet reste dans les
listes, sa fiche répond 403 ; une relation est visible dès qu'une de ses extrémités l'est.
Les critères d'acceptation sont cités."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.authz.kind_rights import KindRights, ProfileGrant
from ossie_studio.cartographie.visibility import CartoVisibility
from ossie_studio.errors import ApiError
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_kind_rights_cartographie import READ, SRV, _as, _profile, _team_member

TYPES = {
    "application": ("Application", "ApplicationComponent"),
    "serveur": ("Serveur", "Node"),
    "flux": ("Flux", "Flow"),
}


def _object(type_slug: str, key: str, source: str = "", cible: str = "") -> tuple[str, str]:
    text = f"cle: {key}\ntype: {type_slug}\nnom: {key}\n"
    if source:
        text += f"source: {source}\ncible: {cible}\n"
    return f"cartographie/objets/{type_slug}/{key.lower()}.yaml", text


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    files = {
        f"cartographie/types/{slug}.schema.yaml": f"title: {t}\nx-archimate: {a}\ntype: object\n"
        for slug, (t, a) in TYPES.items()
    }
    files.update(
        dict(
            [
                _object("application", "APP-A"),
                _object("serveur", "SRV-1"),
                _object("serveur", "SRV-2"),
                # Visible par l'Application.
                _object("flux", "FLX-AS", "application/APP-A", "serveur/SRV-1"),
                # Entre deux Serveurs : visible par personne qui ne voit pas les Serveurs.
                _object("flux", "FLX-SS", "serveur/SRV-1", "serveur/SRV-2"),
            ]
        )
    )
    forge_edit(space, files)
    return space


async def _blind_to_servers(app: FastAPI, email: str) -> None:
    """Une personne qui lit la cartographie mais dont l'équipe retire « voir » sur Serveur."""
    await _team_member(app, email, await _profile(app, READ, {SRV: []}))


async def test_critere_1_liste_montre_le_serveur_fiche_refusee(
    app: FastAPI, space: ApiSpace
) -> None:
    await _blind_to_servers(app, "ana@example.org")
    async with _as(app, "ana@example.org") as ana:
        listed = await ana.get(f"{space.base}/cartographie/objets")
        assert listed.status_code == 200, listed.text
        by_ref = {o["ref"]: o for o in listed.json()["objects"]}
        assert by_ref["serveur/SRV-1"]["viewable"] is False
        assert by_ref["application/APP-A"]["viewable"] is True
        refused = await ana.get(f"{space.base}/cartographie/objets/serveur/SRV-1")
        assert refused.status_code == 403
        assert refused.json()["error"] == "kind_forbidden"
        assert refused.json()["error_args"] == {"kind": SRV, "action": "view"}
        assert "name" not in refused.json() and "relations" not in refused.json()
        history = await ana.get(f"{space.base}/cartographie/objets/serveur/SRV-1/historique")
        assert (history.status_code, history.json()["error"]) == (403, "kind_forbidden")
        # Un objet inconnu garde son 404.
        missing = await ana.get(f"{space.base}/cartographie/objets/serveur/SRV-9")
        assert missing.status_code == 404


async def test_critere_3_relation_vers_serveur_visible_extremite_marquee(
    app: FastAPI, space: ApiSpace
) -> None:
    await _blind_to_servers(app, "bob@example.org")
    async with _as(app, "bob@example.org") as bob:
        fiche = await bob.get(f"{space.base}/cartographie/objets/application/APP-A")
        assert fiche.status_code == 200, fiche.text
        (relation,) = fiche.json()["relations"]["outgoing"]
        assert relation["ref"] == "flux/FLX-AS"
        assert relation["other"]["viewable"] is False
        # La fiche de la relation s'ouvre (une extrémité visible) ; le Serveur est marqué.
        rel = await bob.get(f"{space.base}/cartographie/objets/flux/FLX-AS")
        assert rel.status_code == 200, rel.text
        ends = rel.json()["ends"]
        assert (ends["source"]["viewable"], ends["target"]["viewable"]) == (True, False)


async def test_critere_4_relation_entre_deux_serveurs_absente(
    app: FastAPI, space: ApiSpace
) -> None:
    await _blind_to_servers(app, "cyd@example.org")
    async with _as(app, "cyd@example.org") as cyd:
        listed = await cyd.get(f"{space.base}/cartographie/objets")
        refs = {o["ref"] for o in listed.json()["objects"]}
        assert "flux/FLX-AS" in refs
        assert "flux/FLX-SS" not in refs
        fiche = await cyd.get(f"{space.base}/cartographie/objets/flux/FLX-SS")
        assert fiche.status_code == 403
        assert fiche.json()["error_args"] == {
            "kind": "cartographie-relation:flux",
            "action": "view",
        }
        liaisons = (await cyd.get(f"{space.base}/cartographie/liaisons")).json()
        shown = {
            r["ref"] for cell in liaisons["reliees"] for t in cell["types"] for r in t["relations"]
        } | {r["ref"] for r in liaisons["hors_matrice"]}
        assert shown == {"flux/FLX-AS"}


async def test_critere_5_sans_reglage_aucun_changement(app: FastAPI, space: ApiSpace) -> None:
    await _team_member(app, "dan@example.org", await _profile(app, READ, {}))
    async with _as(app, "dan@example.org") as dan:
        listed = await dan.get(f"{space.base}/cartographie/objets")
        objects = listed.json()["objects"]
        assert {o["ref"] for o in objects} >= {"flux/FLX-SS", "serveur/SRV-1"}
        assert all(o["viewable"] for o in objects)
        fiche = await dan.get(f"{space.base}/cartographie/objets/serveur/SRV-1")
        assert fiche.status_code == 200, fiche.text


# --- La règle seule, sans base -------------------------------------------------------


@dataclass(frozen=True)
class _Obj:
    type: str
    source: str | None = None
    target: str | None = None

    @property
    def is_relation(self) -> bool:
        return self.source is not None or self.target is not None


def _visibility(objects: dict[str, _Obj], kinds: dict[str, tuple[str, ...]]) -> CartoVisibility:
    grant = ProfileGrant(frozenset({"cartographie:read"}), kinds)
    return CartoVisibility(KindRights((grant,)), lambda v: objects.get(v) if v else None)


def test_visibility_relation_de_relation_suit_les_extremites() -> None:
    objects = {
        "serveur/S": _Obj("serveur"),
        "application/A": _Obj("application"),
        "flux/F": _Obj("flux", "serveur/S", "application/A"),
        "association/X": _Obj("association", "flux/F", "serveur/S"),
    }
    vis = _visibility(objects, {SRV: ()})
    assert vis.ref("flux/F") and vis.ref("association/X")
    assert not vis.ref("serveur/S")


def test_visibility_relations_circulaires_non_visibles_sans_debordement() -> None:
    objects = {
        "flux/A": _Obj("flux", "flux/B", "serveur/S"),
        "flux/B": _Obj("flux", "flux/A", "serveur/S"),
        "serveur/S": _Obj("serveur"),
    }
    assert not _visibility(objects, {SRV: ()}).ref("flux/A")


def test_visibility_extremite_absente_ne_rend_pas_visible() -> None:
    objects = {
        "flux/F": _Obj("flux", "serveur/S", "application/ABSENTE"),
        "serveur/S": _Obj("serveur"),
    }
    vis = _visibility(objects, {SRV: ()})
    assert not vis.ref("flux/F")
    with pytest.raises(ApiError) as refused:
        vis.require("flux/F")
    assert refused.value.code == "kind_forbidden"


def test_visibility_sans_reglage_par_type_tout_est_visible() -> None:
    vis = _visibility({}, {"cartographie-relation:flux": ()})
    assert not vis.active
    assert vis.ref("serveur/INCONNU")
