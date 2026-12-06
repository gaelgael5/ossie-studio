"""Droits par genre (ticket e33f145d) : la règle d'évaluation (`authz/kind_rights.py`),
pure, et le réglage porté par un profil (API des profils, migration 0082)."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from ossie_studio.authz.diagram_types import CLASSES
from ossie_studio.authz.kind_rights import (
    ASSET,
    CARTO_OBJECT,
    CARTO_RELATION,
    CREATE,
    DATASET,
    DELETE,
    DIAGRAM,
    DOMAIN,
    UPDATE,
    VIEW,
    KindRights,
    KindRightsInvalidError,
    ProfileGrant,
    carto_kind,
    clean_kind_rights,
    diagram_kind,
)
from tests.conftest import bootstrap_admin

APP = carto_kind("application", False)
SRV = carto_kind("serveur", False)
FLUX = carto_kind("flux", True)
COMPO = carto_kind("composition", True)
READ = frozenset({"cartographie:read"})
WRITE = frozenset({"cartographie:read", "cartographie:write"})


def _rights(*grants: ProfileGrant) -> KindRights:
    return KindRights(grants)


# --- Règle d'évaluation ---------------------------------------------------------------


def test_sans_reglage_le_repli_est_celui_d_avant() -> None:
    reader, writer = _rights(ProfileGrant(READ, {})), _rights(ProfileGrant(WRITE, {}))
    assert reader.allows(APP, VIEW) and not reader.allows(APP, CREATE)
    assert not reader.allows(FLUX, CREATE)
    assert all(writer.allows(k, a) for k in (APP, FLUX) for a in (CREATE, UPDATE, DELETE))
    assert not reader.any_named() and not reader.restricts(CARTO_OBJECT)


def test_cle_nommee_restreint_dans_son_profil() -> None:
    rights = _rights(ProfileGrant(WRITE, {APP: (VIEW, UPDATE), SRV: ()}))
    assert rights.allows(APP, UPDATE) and not rights.allows(APP, CREATE)
    assert not rights.allows(APP, DELETE) and not rights.allows(SRV, VIEW)
    # Un type que le profil ne nomme pas suit ses capacités.
    assert rights.allows(carto_kind("donnee", False), DELETE)
    assert rights.names(APP) and not rights.names(FLUX)
    assert rights.restricts(CARTO_OBJECT) and not rights.restricts(CARTO_RELATION)


def test_cle_nommee_etend_un_profil_lecteur() -> None:
    rights = _rights(ProfileGrant(READ, {APP: (VIEW, UPDATE)}))
    assert rights.allows(APP, UPDATE) and not rights.allows(SRV, UPDATE)


def test_union_des_profils() -> None:
    rights = _rights(
        ProfileGrant(READ, {APP: (VIEW,)}),
        ProfileGrant(READ, {APP: (VIEW, DELETE)}),
    )
    assert rights.allows(APP, DELETE)
    # Un profil qui ne nomme pas la clé apporte son repli : `write` donne tout.
    assert _rights(ProfileGrant(READ, {APP: ()}), ProfileGrant(WRITE, {})).allows(APP, DELETE)


def test_administrateur_permet_tout() -> None:
    rights = _rights(ProfileGrant(frozenset(), {}, is_admin=True), ProfileGrant(READ, {APP: ()}))
    assert rights.allows(APP, DELETE) and rights.allows(FLUX, CREATE)
    assert not KindRights().allows(APP, VIEW)


def test_payload_dit_les_replis_et_les_cles_nommees() -> None:
    payload = _rights(ProfileGrant(READ, {FLUX: (CREATE,)})).payload()
    defaults = payload["defaults"]
    assert isinstance(defaults, dict)
    assert (defaults[CARTO_OBJECT], defaults[CARTO_RELATION]) == ([VIEW], [])
    assert payload["kinds"] == {FLUX: [CREATE]}
    # Le diagramme de classes a son propre repli (`curation:write`, ticket 6aee9bd6) :
    # `defaults["diagramme"]` ne dirait pas vrai pour lui.
    assert payload["type_defaults"] == {diagram_kind(CLASSES): []}


def test_nettoyage_ordonne_et_refuse_le_mal_forme() -> None:
    assert clean_kind_rights({APP: [UPDATE, VIEW, VIEW], FLUX: []}) == {
        APP: [VIEW, UPDATE],
        FLUX: [],
    }
    for bad in (
        {"inconnu:application": [VIEW]},
        {CARTO_OBJECT: [VIEW]},  # genre typé sans type
        {"cartographie-objet:Pas Un Slug": [VIEW]},
        {FLUX: [VIEW]},  # pas de « voir » sur une relation
    ):
        with pytest.raises(KindRightsInvalidError):
            clean_kind_rights(bad)


# --- Réglage porté par un profil (API) --------------------------------------------------


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


async def test_profil_cree_et_modifie_avec_reglage(admin: AsyncClient) -> None:
    created = await admin.post(
        "/api/profiles",
        json={
            "name": "Urbanistes",
            "capabilities": ["cartographie:read"],
            "kind_rights": {APP: [UPDATE, VIEW]},
        },
    )
    assert created.status_code == 201, created.text
    profile = created.json()
    assert profile["kind_rights"] == {APP: [VIEW, UPDATE]}
    # Sans `kind_rights` (écran d'avant), le réglage en place est gardé.
    kept = await admin.put(
        f"/api/profiles/{profile['id']}", json={"name": "Urbanistes", "capabilities": []}
    )
    assert kept.status_code == 200 and kept.json()["kind_rights"] == {APP: [VIEW, UPDATE]}
    cleared = await admin.put(
        f"/api/profiles/{profile['id']}",
        json={"name": "Urbanistes", "capabilities": [], "kind_rights": {}},
    )
    assert cleared.json()["kind_rights"] == {}
    listed = (await admin.get("/api/profiles")).json()
    assert {g["genre"] for g in listed["genres"]} == {
        CARTO_OBJECT,
        CARTO_RELATION,
        DIAGRAM,
        DOMAIN,
        DATASET,
        ASSET,
    }


async def test_reglage_mal_forme_refuse(admin: AsyncClient) -> None:
    refused = await admin.post(
        "/api/profiles",
        json={"name": "X", "capabilities": [], "kind_rights": {"inconnu:x": ["view"]}},
    )
    assert refused.status_code == 400
    assert refused.json()["error_args"]["fields"] == ["kind_rights_invalid"]


async def test_copie_garde_le_reglage(admin: AsyncClient) -> None:
    created = await admin.post(
        "/api/profiles", json={"name": "Source", "kind_rights": {FLUX: ["create"]}}
    )
    copy = await admin.post(f"/api/profiles/{created.json()['id']}/duplicate")
    assert copy.status_code == 201 and copy.json()["kind_rights"] == {FLUX: ["create"]}


async def test_types_proposes_vide_sans_index(admin: AsyncClient) -> None:
    body = (await admin.get("/api/profiles/kinds")).json()
    assert [g["genre"] for g in body["genres"]][:2] == [CARTO_OBJECT, CARTO_RELATION]
    # Sans index, aucun type de cartographie ; les genres du ticket 6aee9bd6 ont leurs
    # lignes fixes (test_kind_rights_curation.py).
    assert all(g["kinds"] == [] for g in body["genres"][:2])
    relation = body["genres"][1]
    assert relation["actions"] == [CREATE, UPDATE, DELETE]
    assert relation["fallback"][CREATE] == "cartographie:write"
