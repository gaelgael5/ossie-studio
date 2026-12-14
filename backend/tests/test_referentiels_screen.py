"""Écran « Référentiels » côté serveur (ticket 829a86a7) : créer un référentiel,
enregistrer son modèle (objets et tableaux d'objets, clé composée), aperçu de
l'effet sur les valeurs, refus nommés, racine en lecture seule, droits,
historique et journal d'audit."""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.referentiels.model import SEPARATOR, dump_model
from ossie_studio.referentiels.repo import model_path, values_path
from ossie_studio.referentiels.values import dump_values
from ossie_studio.spaces.branch_service import KIND_CHILD, db_create_branch
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space

PASSWORD = "motdepasse-solide"

MODEL: dict[str, Any] = {
    "title": "Dégressifs",
    "type": "object",
    "x-key": ["pays", "canal"],
    "required": ["pays", "canal", "libelle"],
    "properties": {
        "pays": {"type": "string"},
        "canal": {"type": "string"},
        "libelle": {"type": "string"},
        "paliers": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["montant_min", "reduction_pct"],
                "properties": {
                    "montant_min": {"type": "number"},
                    "reduction_pct": {"type": "integer"},
                },
            },
        },
    },
}
VALUES: list[dict[str, Any]] = [
    {
        "pays": "FR",
        "canal": "web",
        "libelle": "Web",
        "paliers": [{"montant_min": 1, "reduction_pct": 2}],
    },
    {"pays": "FR", "canal": "magasin", "libelle": "Magasin"},
    {"pays": "BE", "canal": "web", "libelle": "Web BE"},
]


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/referentiels{rest}"


def _publish(space: ApiSpace) -> None:
    forge_edit(
        space,
        {
            model_path("degressifs"): dump_model(MODEL),
            values_path("degressifs"): dump_values(MODEL, VALUES),
        },
    )


# --- Critère 2 : créer, modéliser (tableau d'objets, clé de deux propriétés) ----------------


async def test_creer_puis_modeliser(space: ApiSpace) -> None:
    created = await space.client.post(
        _url(space), json={"label": "Dégressifs", "slug": "degressifs"}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["model"]["x-key"] == ["code"]
    assert body["model_path"] == "referentiels/degressifs/modele.schema.yaml"
    assert body["unpublished"] is True

    saved = await space.client.put(_url(space, "/degressifs/modele"), json={"model": MODEL})
    assert saved.status_code == 200, saved.text
    assert saved.json()["revision"].startswith("draft:")
    detail = (await space.client.get(_url(space, "/degressifs"))).json()
    assert detail["model"] == MODEL
    assert detail["model_yaml"] == dump_model(MODEL)
    assert detail["readonly"] is False
    listing = (await space.client.get(_url(space))).json()
    assert [(r["name"], r["key"], r["unpublished"]) for r in listing["referentiels"]] == [
        ("degressifs", ["pays", "canal"], True)
    ]
    # Rien n'est publié : le brouillon seul porte le référentiel.
    assert forge_read(space, model_path("degressifs")) is None

    taken = await space.client.post(_url(space), json={"label": "Autre", "slug": "degressifs"})
    assert taken.status_code == 409
    assert taken.json()["error"] == "referentiel_name_taken"
    bad = await space.client.post(_url(space), json={"label": " ", "slug": "Pas Bon"})
    assert bad.status_code == 400
    assert set(bad.json()["error_args"]["fields"]) == {"label_required", "slug_invalid"}


# --- Critère 4 : la clé reste simple et obligatoire -----------------------------------------


async def test_cle_facultative_ou_non_simple_refusee(space: ApiSpace) -> None:
    _publish(space)
    optional = copy.deepcopy(MODEL)
    optional["required"] = ["pays", "libelle"]
    refused = await space.client.put(_url(space, "/degressifs/modele"), json={"model": optional})
    assert refused.status_code == 400
    assert refused.json()["error"] == "model_invalid"
    codes = {p["code"] for p in refused.json()["error_args"]["problems"]}
    assert codes == {"key_property_optional"}

    array_key = {**MODEL, "x-key": ["pays", "paliers"]}
    refused = await space.client.put(_url(space, "/degressifs/modele"), json={"model": array_key})
    assert {p["code"] for p in refused.json()["error_args"]["problems"]} == {
        "key_property_not_simple"
    }


# --- Critère 5 : retirer une propriété quand des valeurs existent -----------------------------


async def test_retirer_une_propriete_apercu_puis_enregistrement(space: ApiSpace) -> None:
    _publish(space)
    without = copy.deepcopy(MODEL)
    del without["properties"]["paliers"]
    preview = await space.client.post(
        _url(space, "/degressifs/modele/apercu"), json={"model": without}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["ok"] is True
    assert preview.json()["values"] == 3 and preview.json()["valid"] == 3
    assert preview.json()["removed"] == [{"property": "paliers", "values": 1}]

    # Une propriété imbriquée retirée est aussi comptée.
    nested = copy.deepcopy(MODEL)
    del nested["properties"]["paliers"]["items"]["properties"]["reduction_pct"]
    nested["properties"]["paliers"]["items"]["required"] = ["montant_min"]
    deep = (
        await space.client.post(_url(space, "/degressifs/modele/apercu"), json={"model": nested})
    ).json()
    assert deep["removed"] == [{"property": f"paliers[]{SEPARATOR}reduction_pct", "values": 1}]

    saved = await space.client.put(_url(space, "/degressifs/modele"), json={"model": without})
    assert saved.status_code == 200, saved.text
    # Les valeurs du brouillon n'ont plus la propriété retirée.
    detail = (await space.client.get(_url(space, "/degressifs"))).json()
    assert "paliers" not in detail["model"]["properties"]


async def test_apercu_d_une_propriete_requise_ajoutee(space: ApiSpace) -> None:
    _publish(space)
    stricter = copy.deepcopy(MODEL)
    stricter["properties"]["zone"] = {"type": "string"}
    stricter["required"] = [*stricter["required"], "zone"]
    preview = (
        await space.client.post(_url(space, "/degressifs/modele/apercu"), json={"model": stricter})
    ).json()
    assert preview["ok"] is False and preview["valid"] == 0
    assert preview["problem_count"] == 3
    refused = await space.client.put(_url(space, "/degressifs/modele"), json={"model": stricter})
    assert refused.status_code == 400
    assert refused.json()["error"] == "values_invalid"


# --- Critère 6 : nouvelle clé non unique --------------------------------------------------------


async def test_nouvelle_cle_non_unique_doublons_listes(space: ApiSpace) -> None:
    _publish(space)
    by_country = {**MODEL, "x-key": ["pays"]}
    preview = (
        await space.client.post(
            _url(space, "/degressifs/modele/apercu"), json={"model": by_country}
        )
    ).json()
    assert preview["duplicates"] == ["FR"]
    refused = await space.client.put(_url(space, "/degressifs/modele"), json={"model": by_country})
    assert refused.status_code == 400
    problems = refused.json()["error_args"]["problems"]
    assert {
        "path": "FR",
        "code": "key_duplicate",
        "detail": "FR",
        "index": 2,
        "field": "",
    } in problems


# --- Renommer une propriété du modèle : les valeurs suivent (ticket a5d937cd) -------------------

PAYS: dict[str, Any] = {
    "title": "Pays",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "libelle": {"type": "string"}},
}
PAYS_VALUES: list[dict[str, Any]] = [
    {"code": "DE", "libelle": "Allemagne"},
    {"code": "FR", "libelle": "France"},
]


def _publish_pays(space: ApiSpace, model: dict[str, Any], values_text: str | None = None) -> None:
    forge_edit(
        space,
        {
            model_path("pays"): dump_model(model),
            values_path("pays"): values_text or dump_values(model, PAYS_VALUES),
        },
    )


def _renamed(model: dict[str, Any], old: str, new: str) -> dict[str, Any]:
    """Le modèle avec `old` renommée en `new` : même position, même définition, clé et
    propriétés requises mises à jour (ce qu'envoie l'éditeur visuel)."""

    def swap(names: list[str]) -> list[str]:
        return [new if name == old else name for name in names]

    return {
        **model,
        "x-key": swap(model["x-key"]),
        "required": swap(model["required"]),
        "properties": {(new if k == old else k): v for k, v in model["properties"].items()},
    }


async def test_renommer_une_propriete_les_valeurs_et_les_reglages_suivent(space: ApiSpace) -> None:
    _publish_pays(space, PAYS)
    settings = {"libelle": {"controle": "icone"}}
    first = await space.client.put(
        _url(space, "/pays/modele"), json={"model": PAYS, "proprietes": settings}
    )
    assert first.status_code == 200, first.text

    renamed = _renamed(PAYS, "libelle", "nom")
    seen = await space.client.post(_url(space, "/pays/modele/apercu"), json={"model": renamed})
    assert seen.status_code == 200, seen.text
    # L'aperçu annonce un renommage, pas une perte.
    assert seen.json()["ok"] is True and seen.json()["removed"] == []
    assert (seen.json()["values"], seen.json()["valid"]) == (2, 2)
    assert seen.json()["renamed"] == [{"from": "libelle", "to": "nom", "values": 2}]

    saved = await space.client.put(_url(space, "/pays/modele"), json={"model": renamed})
    assert saved.status_code == 200, saved.text
    assert saved.json()["proprietes"] == {"nom": {"controle": "icone"}}
    values = (await space.client.get(_url(space, "/pays/valeurs"))).json()["values"]
    assert values == [{"code": "DE", "nom": "Allemagne"}, {"code": "FR", "nom": "France"}]

    # Renommer ET changer la définition n'est pas un renommage : les valeurs de la
    # propriété sont retirées, et l'aperçu l'annonce, comme avant.
    retyped = _renamed(renamed, "nom", "rang")
    retyped["properties"]["rang"] = {"type": "integer"}
    lost = (
        await space.client.post(_url(space, "/pays/modele/apercu"), json={"model": retyped})
    ).json()
    assert lost["removed"] == [{"property": "nom", "values": 2}] and lost["renamed"] == []
    assert (await space.client.put(_url(space, "/pays/modele"), json={"model": retyped})).is_success
    values = (await space.client.get(_url(space, "/pays/valeurs"))).json()["values"]
    assert values == [{"code": "DE"}, {"code": "FR"}]


async def test_renommer_une_propriete_obligatoire_puis_la_cle_s_enregistre(space: ApiSpace) -> None:
    required = {**PAYS, "required": ["code", "libelle"]}
    _publish_pays(space, required)
    by_name = _renamed(required, "libelle", "nom")
    assert by_name["required"] == ["code", "nom"]
    saved = await space.client.put(_url(space, "/pays/modele"), json={"model": by_name})
    assert saved.status_code == 200, saved.text

    # La clé : `code` devient `iso`, `x-key` mis à jour dans le même enregistrement.
    by_iso = _renamed(by_name, "code", "iso")
    assert by_iso["x-key"] == ["iso"]
    seen = (
        await space.client.post(_url(space, "/pays/modele/apercu"), json={"model": by_iso})
    ).json()
    assert seen["ok"] is True and seen["valid"] == 2 and seen["duplicates"] == []
    saved = await space.client.put(_url(space, "/pays/modele"), json={"model": by_iso})
    assert saved.status_code == 200, saved.text
    values = (await space.client.get(_url(space, "/pays/valeurs"))).json()["values"]
    assert values == [{"iso": "DE", "nom": "Allemagne"}, {"iso": "FR", "nom": "France"}]
    # L'unicité tient sous le nouveau nom de la clé.
    twice = [*values, {"iso": "FR", "nom": "Doublon"}]
    refused = await space.client.put(_url(space, "/pays/valeurs"), json={"values": twice})
    assert refused.status_code == 400 and refused.json()["error"] == "values_invalid"
    codes = {p["code"] for p in refused.json()["error_args"]["problems"]}
    assert codes == {"key_duplicate"}


async def test_renommer_avec_des_valeurs_illisibles_le_refus_reste(space: ApiSpace) -> None:
    _publish_pays(space, PAYS, values_text='{"pas": "une liste"}')
    renamed = _renamed(PAYS, "libelle", "nom")
    seen = await space.client.post(_url(space, "/pays/modele/apercu"), json={"model": renamed})
    saved = await space.client.put(_url(space, "/pays/modele"), json={"model": renamed})
    refusal = {"error": "referentiel_unreadable", "error_args": {"name": "pays"}}
    assert (seen.status_code, seen.json()) == (saved.status_code, saved.json()) == (409, refusal)


# --- Critère 7 : racine du dépôt en lecture seule -----------------------------------------------


async def test_racine_en_lecture_seule(app: FastAPI, space: ApiSpace) -> None:
    _publish(space)
    async with app.state.pool.acquire() as conn:
        root = await db_create_branch(
            conn, uuid.UUID(space.space_id), "main", "main", KIND_CHILD, git_ref="main"
        )
    base = f"/api/spaces/{space.space_id}/branches/{root.id}/referentiels"
    # Bug e7deb2b9 : la racine s'écrit dans le brouillon, la liste n'est pas en lecture seule.
    assert (await space.client.get(base)).json()["readonly"] is False
    answer = await space.client.put(f"{base}/degressifs/modele", json={"model": MODEL})
    assert answer.json().get("error") != "branch_root_readonly", answer.text


# --- Critère 8 : droits, historique, journal d'audit ---------------------------------------------


async def test_droits_consulter_et_modifier(app: FastAPI, space: ApiSpace) -> None:
    _publish(space)
    await create_plain_user(app, "ana@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur-ref', '{spaces:read,referentiels:read}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, reader)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ana:
        await login(ana, "ana@example.org", PASSWORD)
        assert (await ana.get(_url(space))).status_code == 200
        denied = await ana.post(_url(space), json={"label": "X", "slug": "x"})
        assert denied.status_code == 403
        # L'API de lecture publiée demande le même droit « consulter ».
        published = await ana.get(f"/api/spaces/{space.space_id}/referentiels")
        assert published.status_code == 200
        async with app.state.pool.acquire() as conn:
            await conn.execute(
                "UPDATE profiles SET capabilities = '{spaces:read}' WHERE id = $1", reader
            )
        assert (await ana.get(_url(space))).status_code == 403
        assert (await ana.get(f"/api/spaces/{space.space_id}/referentiels")).status_code == 403


async def test_historique_et_journal_d_audit(space: ApiSpace) -> None:
    _publish(space)
    history = (await space.client.get(_url(space, "/degressifs/historique"))).json()["commits"]
    assert len(history) == 1 and history[0]["author"]
    audit = await space.client.get(
        "/api/audit",
        params={"space_id": space.space_id, "branch_id": space.branch_id, "type": "referentiel"},
    )
    assert audit.status_code == 200, audit.text
    events = audit.json()["events"]
    assert [(e["object_type"], e["object_id"], e["action"]) for e in events] == [
        ("referentiel", "degressifs", "created")
    ]
    assert "referentiel" in audit.json()["types"]
    # Valeurs publiées relues telles quelles.
    raw = forge_read(space, values_path("degressifs"))
    assert raw is not None and len(json.loads(raw)) == 3


# --- Ticket 0373780f : liste indexée --------------------------------------------------------


async def test_liste_indexee_relue_sans_relire_la_branche(
    space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La liste est rendue de l'index tant que ni la tête publiée ni `referentiels/`
    dans le brouillon ne bougent ; toute modification s'y voit aussitôt."""
    from ossie_studio.referentiels import published
    from ossie_studio.spaces.workdir import WorkdirManager

    monkeypatch.setattr(WorkdirManager, "HEAD_FETCH_MIN_SECONDS", 0.0)
    reads = 0
    real = published.summaries

    def counted(root: Path) -> list[dict[str, Any]]:
        nonlocal reads
        reads += 1
        return real(root)

    monkeypatch.setattr(published, "summaries", counted)
    _publish(space)
    first = (await space.client.get(_url(space))).json()["referentiels"]
    second = (await space.client.get(_url(space))).json()["referentiels"]
    assert first == second
    assert [(r["name"], r["unpublished"]) for r in first] == [("degressifs", False)]
    assert reads == 1

    # Un référentiel créé dans le brouillon : visible tout de suite, « non publié ».
    created = await space.client.post(_url(space), json={"label": "Pays", "slug": "pays"})
    assert created.status_code == 201, created.text
    listing = (await space.client.get(_url(space))).json()["referentiels"]
    assert [(r["name"], r["unpublished"]) for r in listing] == [
        ("degressifs", False),
        ("pays", True),
    ]
    assert reads == 2

    # Un référentiel modifié dans le brouillon : l'index est refait.
    changed = await space.client.put(
        _url(space, "/degressifs/modele"), json={"model": {**MODEL, "title": "Dégressifs 2"}}
    )
    assert changed.status_code == 200, changed.text
    titles = {
        r["name"]: r["title"] for r in (await space.client.get(_url(space))).json()["referentiels"]
    }
    assert titles["degressifs"] == "Dégressifs 2"
    assert reads == 3

    # Un commit sur la forge (autre contributeur) : la tête bouge, la liste suit.
    forge_edit(space, {model_path("zones"): dump_model({**MODEL, "title": "Zones"})})
    names = [r["name"] for r in (await space.client.get(_url(space))).json()["referentiels"]]
    assert names == ["degressifs", "pays", "zones"]
    assert reads == 4


async def test_liste_indexee_insensible_au_reste_du_brouillon(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ossie_studio.drafts.store import db_get_draft
    from ossie_studio.referentiels import published

    reads = 0
    real = published.summaries

    def counted(root: Path) -> list[dict[str, Any]]:
        nonlocal reads
        reads += 1
        return real(root)

    monkeypatch.setattr(published, "summaries", counted)
    await space.client.post(_url(space), json={"label": "Pays", "slug": "pays"})
    await space.client.get(_url(space))
    assert reads == 1
    # Un objet hors de `referentiels/` ajouté au brouillon (une collecte de source,
    # un tag posé) : la révision du brouillon change, pas la liste.
    async with app.state.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT user_id FROM drafts WHERE branch_id = $1", uuid.UUID(space.branch_id)
        )
        draft = await db_get_draft(conn, row["user_id"], uuid.UUID(space.branch_id))
        assert draft is not None
        await conn.execute(
            "INSERT INTO draft_objects (draft_id, path, base_blob, content) "
            "VALUES ($1, $2, NULL, $3)",
            draft.id,
            "raw/autre.schema.json",
            b"{}",
        )
        await conn.execute("UPDATE drafts SET revision = revision + 1 WHERE id = $1", draft.id)
    await space.client.get(_url(space))
    assert reads == 1
