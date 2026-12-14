"""Droits par genre sur les domaines, datasets, assets et types de diagramme (ticket
6aee9bd6) : le même mécanisme que la cartographie (ticket e33f145d), étendu à d'autres
genres. Les critères d'acceptation sont cités."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.authz.diagram_types import BPMN, CLASSES, DIAGRAM_TYPES, DiagramType
from ossie_studio.authz.kind_rights import (
    ASSET,
    CREATE,
    DATASET,
    DELETE,
    DOMAIN,
    REVIEW,
    RULES,
    UPDATE,
    KindRights,
    KindRightsInvalidError,
    ProfileGrant,
    clean_kind_rights,
    diagram_kind,
)
from ossie_studio.domains.documents import Domain, write_domain
from ossie_studio.domains.manual import DatasetInput, FieldInput, save_manual_dataset
from tests.conftest import bootstrap_admin
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

# Le jeu d'essai des droits par type de la cartographie : importé, pas recopié.
from tests.test_kind_rights_cartographie import _as, _profile, _set_lea, _team_member
from tests.test_mcp_document_writes import LIMITED, _write
from tests.test_mcp_document_writes import space as mcp_space  # noqa: F401

CUR_READ = ["spaces:read", "curation:read"]
CUR_ALL = ["spaces:read", "curation:read", "curation:write", "curation:review", "curation:rules"]
CARTO_READ = ["spaces:read", "cartographie:read"]


def _rights(caps: set[str], kinds: dict[str, tuple[str, ...]] | None = None) -> KindRights:
    return KindRights((ProfileGrant(frozenset(caps), kinds or {}),))


# --- Règle (fonctions pures) ----------------------------------------------------------


def test_sans_reglage_chaque_genre_suit_la_capacite_d_avant() -> None:
    curation = _rights({"curation:write", "curation:review"})
    assert curation.allows(DOMAIN, CREATE) and curation.allows(DATASET, DELETE)
    assert curation.allows(ASSET, REVIEW) and not curation.allows(ASSET, RULES)
    # Le diagramme de classes suivait `curation:write`, les autres `cartographie:write`.
    assert curation.allows(diagram_kind(CLASSES), UPDATE)
    assert not curation.allows(diagram_kind(BPMN), CREATE)
    carto = _rights({"cartographie:write"})
    assert carto.allows(diagram_kind(BPMN), CREATE)
    assert not carto.allows(diagram_kind(CLASSES), UPDATE)
    assert not carto.allows(DATASET, UPDATE)


def test_reglage_d_un_genre_non_type() -> None:
    rights = _rights({"curation:read"}, {DATASET: (UPDATE,)})
    assert rights.allows(DATASET, UPDATE) and not rights.allows(DATASET, CREATE)
    assert not rights.allows(DOMAIN, CREATE)
    assert rights.names(DATASET) and not rights.names(DOMAIN)


def test_payload_dit_le_repli_propre_du_diagramme_de_classes() -> None:
    payload = _rights({"curation:write"}).payload()
    type_defaults = payload["type_defaults"]
    defaults = payload["defaults"]
    assert isinstance(type_defaults, dict) and isinstance(defaults, dict)
    assert type_defaults[diagram_kind(CLASSES)] == [CREATE, UPDATE, DELETE]
    assert payload["kinds"] == {}
    assert defaults["diagramme"] == []
    assert defaults[ASSET] == [CREATE, UPDATE, DELETE]


def test_nettoyage_des_genres_non_types() -> None:
    assert clean_kind_rights({ASSET: [RULES, REVIEW, REVIEW], DATASET: []}) == {
        ASSET: [REVIEW, RULES],
        DATASET: [],
    }
    for bad in (
        {"dataset:article": [UPDATE]},  # genre non typé avec un type
        {"diagramme": [CREATE]},  # genre typé sans type
        {DOMAIN: ["view"]},  # pas de « voir » sur ces genres
        {DATASET: [REVIEW]},  # relire : seulement sur les assets
    ):
        with pytest.raises(KindRightsInvalidError):
            clean_kind_rights(bad)


# --- API --------------------------------------------------------------------------------


def _domain_files(tmp: Path) -> dict[str, str | None]:
    """Un domaine « logistique » avec un dataset manuel « Article », écrit par la brique des
    domaines puis poussé sur la forge (visible de tout brouillon)."""
    root = tmp / "domaine-forge"
    domain = Domain(name="logistique")
    save_manual_dataset(
        domain, DatasetInput("Article", consultable=False, fields=[FieldInput("etape")])
    )
    write_domain(root, domain)
    return {
        str(path.relative_to(root)): path.read_text(encoding="utf-8")
        for path in root.rglob("*")
        if path.is_file()
    }


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, _domain_files(tmp_path))
    return space


def _domains(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/domains{rest}"


async def _member(app: FastAPI, email: str, *teams: tuple[list[str], dict[str, list[str]]]) -> None:
    await _team_member(app, email, *[await _profile(app, caps, kinds) for caps, kinds in teams])


async def test_critere_2_modifier_dataset_seulement(app: FastAPI, space: ApiSpace) -> None:
    await _member(app, "ada@example.org", (CUR_READ, {DATASET: [UPDATE]}))
    async with _as(app, "ada@example.org") as ada:
        renamed = await ada.put(
            _domains(space, "/logistique/datasets/Article"),
            json={"name": "Produit", "consultable": False, "fields": [{"name": "etape"}]},
        )
        assert renamed.status_code == 200, renamed.text
        created = await ada.post(
            _domains(space, "/logistique/datasets"),
            json={"name": "Suivi", "consultable": False, "fields": [{"name": "x"}]},
        )
        assert (created.status_code, created.json()["error"]) == (403, "kind_forbidden")
        assert created.json()["error_args"] == {"kind": DATASET, "action": CREATE}
        deleted = await ada.delete(_domains(space, "/logistique/datasets/Produit"))
        assert (deleted.status_code, deleted.json()["error"]) == (403, "kind_forbidden")
        # Domaine : aucun réglage, le repli `curation:write` manque → le refus d'avant.
        domain = await ada.post(_domains(space), json={"name": "ventes"})
        assert (domain.status_code, domain.json()["error"]) == (403, "forbidden")
        # Regrouper en créant le domaine, c'est aussi créer un domaine.
        grouped = await ada.post(
            _domains(space, "/ventes/assets"),
            json={"assets": [{"source": "s", "path": "a.json"}], "create": True},
        )
        assert grouped.status_code == 403
        rights = (await ada.get(f"/api/spaces/{space.space_id}/kind-rights")).json()
        assert rights["kinds"][DATASET] == [UPDATE]
        assert rights["defaults"][DOMAIN] == []


async def test_regrouper_dans_un_nouveau_domaine_sans_droit_domaine(
    app: FastAPI, space: ApiSpace
) -> None:
    """« ajouter » sur Dataset ne suffit pas quand le regroupement crée le domaine."""
    await _member(app, "bob@example.org", (CUR_READ, {DATASET: [CREATE]}))
    async with _as(app, "bob@example.org") as bob:
        grouped = await bob.post(
            _domains(space, "/ventes/assets"),
            json={"assets": [{"source": "s", "path": "a.json"}], "create": True},
        )
        assert (grouped.status_code, grouped.json()["error"]) == (403, "forbidden")
        # Dans un domaine existant, le contrôle du domaine ne joue pas : l'asset inconnu
        # est refusé plus loin (404), pas par les droits.
        existing = await bob.post(
            _domains(space, "/logistique/assets"),
            json={"assets": [{"source": "s", "path": "a.json"}]},
        )
        assert existing.status_code == 404, existing.text


async def test_critere_3_ajouter_processus_bpmn_seulement(app: FastAPI, space: ApiSpace) -> None:
    await _member(app, "cyd@example.org", (CARTO_READ, {diagram_kind(BPMN): [CREATE]}))
    carto = f"{space.base}/cartographie"
    async with _as(app, "cyd@example.org") as cyd:
        created = await cyd.post(
            f"{carto}/processus", json={"key": "PRC-RETOURS", "name": "Retours"}
        )
        assert created.status_code == 201, created.text
        model = await cyd.put(f"{carto}/modeles/principal", json={"modele": {}, "graphique": {}})
        assert (model.status_code, model.json()["error"]) == (403, "forbidden")
        decision = await cyd.delete(f"{carto}/decisions/DMN-REMISE")
        assert (decision.status_code, decision.json()["error"]) == (403, "forbidden")
        process = await cyd.delete(f"{carto}/processus/PRC-RETOURS")
        assert (process.status_code, process.json()["error"]) == (403, "kind_forbidden")


async def test_critere_4_relire_asset_seulement(app: FastAPI, space: ApiSpace) -> None:
    await _member(app, "dan@example.org", (CUR_READ, {ASSET: [REVIEW]}))
    curation = f"{space.base}/sources/crm/curation"
    async with _as(app, "dan@example.org") as dan:
        review = await dan.get(f"{curation}/review")
        # Passé le contrôle des droits : la source n'existe pas, ce n'est plus un 403.
        assert review.status_code != 403, review.text
        rules = await dan.get(f"{curation}/rules")
        assert (rules.status_code, rules.json()["error"]) == (403, "kind_forbidden")
        put_rules = await dan.put(f"{curation}/rules", json={"rules": []})
        assert put_rules.status_code == 403
        retain = await dan.post(f"{curation}/retain", json={"path": "a.json"})
        assert (retain.status_code, retain.json()["error"]) == (403, "kind_forbidden")


async def test_critere_5_union_de_deux_equipes(app: FastAPI, space: ApiSpace) -> None:
    await _member(
        app,
        "eve@example.org",
        (CUR_READ, {DATASET: [UPDATE]}),
        (CUR_READ, {DATASET: [DELETE]}),
    )
    async with _as(app, "eve@example.org") as eve:
        deleted = await eve.delete(_domains(space, "/logistique/datasets/Article"))
        assert deleted.status_code == 204, deleted.text


async def test_critere_1_sans_reglage_comme_avant(app: FastAPI, space: ApiSpace) -> None:
    await _member(app, "fay@example.org", (CUR_ALL, {}))
    await _member(app, "gus@example.org", (CUR_READ, {}))
    async with _as(app, "fay@example.org") as fay:
        assert (await fay.post(_domains(space), json={"name": "ventes"})).status_code == 201
    async with _as(app, "gus@example.org") as gus:
        refused = await gus.post(_domains(space), json={"name": "achats"})
        assert (refused.status_code, refused.json()["error"]) == (403, "forbidden")


async def test_critere_7_type_de_diagramme_enregistre_apparait(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        DIAGRAM_TYPES, "gantt", DiagramType("gantt", "Diagramme de Gantt", "cartographie:write")
    )
    body = (await admin_client.get("/api/profiles/kinds")).json()
    genres = {g["genre"]: g for g in body["genres"]}
    rows = {row["kind"]: row for row in genres["diagramme"]["kinds"]}
    assert rows["diagramme:gantt"]["label"] == "Diagramme de Gantt"
    assert rows[diagram_kind(CLASSES)]["actions"] == [UPDATE]
    assert rows[diagram_kind(CLASSES)]["fallback"][UPDATE] == "curation:write"
    assert [r["kind"] for r in genres[ASSET]["kinds"]] == [ASSET]
    assert genres[ASSET]["actions"] == [CREATE, UPDATE, DELETE, REVIEW, RULES]


@pytest.fixture
async def admin_client(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


# --- MCP : mêmes contrôles que l'API ----------------------------------------------------


async def test_mcp_creation_de_domaine_refusee_par_reglage(
    app: FastAPI,
    mcp_space: ApiSpace,  # noqa: F811
) -> None:
    await _set_lea(app, CUR_ALL, {DOMAIN: [UPDATE]})
    doc: dict[str, Any] = {
        "document_type": "domaine",
        "identity": {"name": "ventes"},
        "content": {"label": "Ventes"},
    }
    error, body = await _write(app, mcp_space, [doc], token=LIMITED)
    assert error
    [problem] = body["errors"]
    assert (problem["code"], problem["kind"], problem["action"]) == (
        "kind_forbidden",
        DOMAIN,
        CREATE,
    )
