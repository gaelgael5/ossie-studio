"""Journal d'audit (ticket docflow cf4434da) : brique, lecture, droits.

Les points d'audit des connexions et des connecteurs OIDC sont éprouvés dans
leurs propres fichiers (test_connections.py, test_oidc_connectors.py), avec
leurs doublures de forge et de fournisseur d'identité.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.audit.git_history import governance_events
from ossie_studio.audit.service import (
    AuditFilters,
    SensitiveDetailError,
    actor_label,
    clean_detail,
    db_list_audit,
)
from ossie_studio.models import User
from ossie_studio.spaces.workdir import PathCommit
from tests.conftest import bootstrap_admin, create_plain_user, db_fetchval, login
from tests.space_fixture import make_api_space

SECRET_VALUE = "valeur-ultra-confidentielle-42"


@pytest.fixture
async def admin_client(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


async def _events(client: AsyncClient, **params: str) -> list[dict]:  # type: ignore[type-arg]
    response = await client.get("/api/audit", params=params)
    assert response.status_code == 200, response.text
    return response.json()["events"]  # type: ignore[no-any-return]


async def test_creer_modifier_supprimer_un_secret_trois_lignes(admin_client: AsyncClient) -> None:
    body = {"slug": "jeton", "label": "Jeton", "category": "github", "value": SECRET_VALUE}
    assert (await admin_client.post("/api/secrets", json=body)).status_code == 201
    r = await admin_client.put("/api/secrets/jeton/label", json={"label": "Jeton forge"})
    assert r.status_code == 200
    r = await admin_client.put("/api/secrets/jeton/value", json={"value": "autre-" + SECRET_VALUE})
    assert r.status_code == 200
    assert (await admin_client.delete("/api/secrets/jeton")).status_code == 204

    events = await _events(admin_client, type="secret")
    assert [(e["action"], e["object_id"]) for e in events] == [
        ("deleted", "jeton"),
        ("updated", "jeton"),
        ("updated", "jeton"),
        ("created", "jeton"),
    ]
    created = events[-1]
    assert created["object_label"] == "Jeton" and created["detail"] == {"category": "github"}
    assert created["actor_id"] and "@" in created["actor_label"]
    assert created["origin"] == "db"
    # Jamais la valeur, nulle part dans la réponse.
    response = await admin_client.get("/api/audit")
    assert SECRET_VALUE not in response.text


async def test_action_refusee_aucune_ligne(admin_client: AsyncClient, app: FastAPI) -> None:
    body = {"slug": "jeton", "label": "Jeton", "category": "github", "value": SECRET_VALUE}
    assert (await admin_client.post("/api/secrets", json=body)).status_code == 201
    # Slug déjà pris : l'action échoue, la transaction est annulée, pas de ligne.
    assert (await admin_client.post("/api/secrets", json=body)).status_code == 409
    # Suppression d'un secret absent : rien n'a changé, pas de ligne.
    assert (await admin_client.delete("/api/secrets/absent")).status_code == 404
    assert await db_fetchval(app, "SELECT count(*) FROM audit_log") == 1


async def test_profil_cree_modifie_supprime(admin_client: AsyncClient) -> None:
    r = await admin_client.post(
        "/api/profiles", json={"name": "Lecteurs", "description": "", "capabilities": []}
    )
    assert r.status_code == 201, r.text
    profile_id = r.json()["id"]
    r = await admin_client.put(
        f"/api/profiles/{profile_id}",
        json={"name": "Lecteurs", "description": "", "capabilities": ["sources:read"]},
    )
    assert r.status_code == 200, r.text
    assert (await admin_client.delete(f"/api/profiles/{profile_id}")).status_code == 204
    events = await _events(admin_client, type="profile")
    assert [e["action"] for e in events] == ["deleted", "updated", "created"]
    assert events[1]["detail"] == {"capabilities": ["sources:read"]}


async def test_filtres_pagination_et_etat_vide(admin_client: AsyncClient) -> None:
    assert await _events(admin_client) == []
    for i in range(3):
        body = {"slug": f"s{i}", "label": f"S{i}", "category": "github", "value": SECRET_VALUE}
        assert (await admin_client.post("/api/secrets", json=body)).status_code == 201
    page = (await admin_client.get("/api/audit", params={"limit": "2"})).json()
    assert [e["object_id"] for e in page["events"]] == ["s2", "s1"]
    assert page["next"]
    rest = (
        await admin_client.get("/api/audit", params={"limit": "2", "before": page["next"]})
    ).json()
    assert [e["object_id"] for e in rest["events"]] == ["s0"] and rest["next"] is None
    assert await _events(admin_client, actor="personne-inconnue") == []
    future = datetime(2999, 1, 1, tzinfo=UTC).isoformat()
    assert await _events(admin_client, since=future) == []
    # Ticket aaead33a : sans fuseau (appel direct), même règle : lue comme UTC.
    assert await _events(admin_client, since="2999-01-01T00:00:00") == []
    assert len(await _events(admin_client, since="2000-01-01")) == 3
    malformed = await admin_client.get("/api/audit", params={"since": "hier"})
    assert malformed.status_code == 422


async def test_lignes_immuables(app: FastAPI, admin_client: AsyncClient) -> None:
    body = {"slug": "jeton", "label": "Jeton", "category": "github", "value": SECRET_VALUE}
    assert (await admin_client.post("/api/secrets", json=body)).status_code == 201
    async with app.state.pool.acquire() as conn:
        with pytest.raises(asyncpg.RaiseError):
            await conn.execute("UPDATE audit_log SET actor_label = 'x'")
        with pytest.raises(asyncpg.RaiseError):
            await conn.execute("DELETE FROM audit_log")


async def test_empreinte_figee_survit_au_compte(app: FastAPI, admin_client: AsyncClient) -> None:
    # Pas de clé étrangère vers users : la ligne garde son empreinte lisible.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO audit_log (actor_id, actor_label, action, object_type, object_id)"
            " VALUES ($1, 'Ancien <ancien@example.org>', 'created', 'team', 't1')",
            uuid.uuid4(),
        )
    [event] = await _events(admin_client, type="team")
    assert event["actor_label"] == "Ancien <ancien@example.org>"


@pytest.fixture
async def user_client(admin_client: AsyncClient, app: FastAPI) -> AsyncIterator[AsyncClient]:
    await create_plain_user(app, "simple@example.org", "mot-de-passe-simple")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as second:
        await login(second, "simple@example.org", "mot-de-passe-simple")
        yield second


async def test_sans_audit_read_403(user_client: AsyncClient) -> None:
    assert (await user_client.get("/api/audit")).status_code == 403


async def test_aucune_route_d_ecriture(admin_client: AsyncClient) -> None:
    for method in ("post", "put", "delete", "patch"):
        response = await getattr(admin_client, method)("/api/audit")
        assert response.status_code == 405


# --- unités ---------------------------------------------------------------------


def test_detail_refuse_les_cles_sensibles() -> None:
    assert clean_detail({"category": "github", "count": 2, "tags": ["a"]}) == {
        "category": "github",
        "count": 2,
        "tags": ["a"],
    }
    for key in ("value", "secret_slug", "token", "password", "private_key", "Passphrase"):
        with pytest.raises(SensitiveDetailError):
            clean_detail({key: "x"})
    with pytest.raises(SensitiveDetailError):
        clean_detail({"nested": {"a": 1}})


def test_empreinte_de_l_auteur() -> None:
    user = User(
        id=uuid.uuid4(),
        email="camille@example.org",
        password_hash=None,
        role="admin",
        is_bootstrap=False,
        created_at=datetime.now(UTC),
        display_name="Camille D.",
    )
    assert actor_label(user) == "Camille D. <camille@example.org>"
    assert actor_label(None) == "system"


def test_evenements_de_gouvernance_depuis_git() -> None:
    commits = [
        PathCommit(
            "b" * 40,
            "Camille",
            "2026-11-23T10:00:00+00:00",
            "gouvernance : certification",
            (("A", "governance/certifications/or.yaml"), ("M", "governance/tags/rgpd.yaml")),
        ),
        PathCommit(
            "a" * 40,
            "Système",
            "2026-11-22T09:00:00+00:00",
            "amorçage",
            (("A", "governance/classifications/classification.yaml"), ("A", "README.md")),
        ),
    ]
    events = governance_events(commits, AuditFilters())
    assert [(e.action, e.object_type, e.object_id) for e in events] == [
        ("created", "certification", "or"),
        ("updated", "governed_tag", "rgpd"),
        ("created", "classification_scheme", "classification"),
    ]
    assert events[0].origin == "git" and events[0].detail["commit"] == "b" * 12
    only = governance_events(commits, AuditFilters(object_type="governed_tag"))
    assert [e.object_id for e in only] == ["rgpd"]


@pytest.mark.parametrize("field", ["since", "until", "before"])
def test_filtre_de_date_sans_fuseau_compris_comme_utc(field: str) -> None:
    """Ticket aaead33a : une date sans fuseau (`?since=2026-12-05T08:30:00`) comparée à
    celle d'un commit (`git log %aI`, avec fuseau) levait `TypeError`, donc un 500."""
    commit = PathCommit(
        "c" * 40, "Ana", "2026-12-05T10:00:00+01:00", "tag", (("M", "governance/tags/pii.yaml"),)
    )
    # Le commit est à 09:00 UTC : 08:30 le précède, 09:30 le suit (valeurs discriminantes,
    # fausses si la date naïve était lue à l'heure de Paris).
    early, late = datetime(2026, 12, 5, 8, 30), datetime(2026, 12, 5, 9, 30)
    kept_with_early = {"since": 1, "until": 0, "before": 0}[field]
    build = {
        "since": lambda m: AuditFilters(since=m),
        "until": lambda m: AuditFilters(until=m),
        "before": lambda m: AuditFilters(before=m),
    }[field]
    for moment, expected in ((early, kept_with_early), (late, 1 - kept_with_early)):
        filters = build(moment)
        assert len(governance_events([commit], filters)) == expected, (field, moment)
        assert getattr(filters, field) == moment.replace(tzinfo=UTC)


async def test_filtre_auteur_litteral_sans_jokers(app: FastAPI) -> None:
    """Ticket f1d77c93 : `_`, `%` et `\\` saisis dans le filtre d'auteur sont cherchés tels
    quels (avant : jokers d'ILIKE et caractère d'échappement), sans tenir compte de la
    casse ; c'est déjà la règle des lignes venues de Git (`governance_events`)."""
    labels = ["a_b@exemple.org", "axb@exemple.org", "taux 100% <x>", "C:\\temp\\x <y>"]
    async with app.state.pool.acquire() as conn:
        for label in labels:
            await conn.execute(
                "INSERT INTO audit_log (actor_label, action, object_type, object_id) "
                "VALUES ($1, 'created', 'secret', 's')",
                label,
            )

        async def actors(text: str) -> list[str]:
            found = await db_list_audit(conn, AuditFilters(actor=text), 50)
            return sorted(e.actor_label for e in found)

        assert await actors("a_b") == ["a_b@exemple.org"]
        assert await actors("A_B") == ["a_b@exemple.org"]
        assert await actors("%") == ["taux 100% <x>"]
        assert await actors("_") == ["a_b@exemple.org"]
        assert await actors("C:\\temp") == ["C:\\temp\\x <y>"]
        assert await actors("x\\") == []  # barre finale : aucune erreur SQL
        assert len(await actors("")) == 4


# --- Ticket M7 (b29a5965) : l'historique Git d'un espace exige de le lire -----------------------


async def _auditor(app: FastAPI, email: str, capabilities: str) -> None:
    await create_plain_user(app, email, "mot-de-passe-auditeur")
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"auditeur-{uuid.uuid4().hex[:6]}",
            capabilities.split(","),
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE email = $1", email, profile)


async def test_historique_git_refuse_sans_lecture_de_l_espace(
    app: FastAPI, client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    space = await make_api_space(client, app, tmp_path)
    read: list[str] = []
    real_log = app.state.workdir_manager.path_log

    async def spying_log(*args: object, **kwargs: object) -> object:
        read.append(str(args[5]))
        return await real_log(*args, **kwargs)

    monkeypatch.setattr(app.state.workdir_manager, "path_log", spying_log)
    params = {"space_id": space.space_id, "branch_id": space.branch_id}
    await _auditor(app, "auditrice@example.org", "audit:read")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ana:
        await login(ana, "auditrice@example.org", "mot-de-passe-auditeur")
        hidden = await ana.get("/api/audit", params=params)
        assert hidden.status_code == 404
        assert hidden.json()["error"] == "branch_not_found"
        assert read == []
        # Sans espace regardé, le journal en base reste rendu.
        assert (await ana.get("/api/audit")).status_code == 200

    await _auditor(app, "lectrice@example.org", "audit:read,spaces:read")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bea:
        await login(bea, "lectrice@example.org", "mot-de-passe-auditeur")
        seen = await bea.get("/api/audit", params=params)
        assert seen.status_code == 200, seen.text
        assert read


# --- Ticket F5 : l'historique suit les droits des modules (décision de Gael, 27/12/2026) ------

_INTERNAL_MODEL: dict[str, object] = {
    "title": "Remises",
    "type": "object",
    "x-key": ["code"],
    "x-interne": True,
    "required": ["code"],
    "properties": {"code": {"type": "string"}},
}
_ORDINARY_MODEL = {k: v for k, v in _INTERNAL_MODEL.items() if k != "x-interne"}


async def _import_row(app: FastAPI, branch_id: object, name: str) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO audit_log (actor_label, action, object_type, object_id, object_label,"
            " detail) VALUES ('robot', 'updated', 'referentiel_import', $1, $2, '{}'::jsonb)",
            f"{branch_id}/{name}/mensuel",
            f"{name} - mensuel",
        )


async def _labels(http: AsyncClient, **params: str) -> list[str]:
    response = await http.get("/api/audit", params=params)
    assert response.status_code == 200, response.text
    return sorted(e["object_label"] for e in response.json()["events"])


async def test_historique_cache_ce_que_les_modules_cachent(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    from ossie_studio.referentiels.model import dump_model
    from ossie_studio.referentiels.repo import model_path
    from tests.space_fixture import forge_edit

    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            model_path("remises"): dump_model(_INTERNAL_MODEL),
            model_path("pays"): dump_model(_ORDINARY_MODEL),
            "cartographie/objets/fournisseur/fou-globex.yaml": "cle: FOU-GLOBEX\n",
        },
    )
    for name in ("remises", "pays"):
        await _import_row(app, space.branch_id, name)
    await _import_row(app, uuid.uuid4(), "orpheline")
    git = {"space_id": str(space.space_id), "branch_id": str(space.branch_id)}

    await _auditor(app, "lectrice@example.org", "audit:read,spaces:read,referentiels:read")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bea:
        await login(bea, "lectrice@example.org", "mot-de-passe-auditeur")
        seen = await _labels(bea, **git)
        assert "pays" in seen and "pays - mensuel" in seen
        assert not [label for label in seen if "remises" in label or "FOU-GLOBEX" in label]
        assert "orpheline - mensuel" not in seen
        imports = await _labels(bea, type="referentiel_import")
        assert imports == ["pays - mensuel"]

    await _auditor(app, "sans-espace@example.org", "audit:read")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as eve:
        await login(eve, "sans-espace@example.org", "mot-de-passe-auditeur")
        assert await _labels(eve, type="referentiel_import") == []

    await _auditor(
        app,
        "controleuse@example.org",
        "audit:read,spaces:read,referentiels:read,referentiels:internal_read,cartographie:read",
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as cle:
        await login(cle, "controleuse@example.org", "mot-de-passe-auditeur")
        seen = await _labels(cle, **git)
        assert {"remises", "pays", "FOU-GLOBEX", "remises - mensuel"} <= set(seen)
        assert "orpheline - mensuel" not in seen

    # Un administrateur voit tout, comme avant, lignes orphelines comprises.
    admin = await _labels(space.client, type="referentiel_import")
    assert admin == ["orpheline - mensuel", "pays - mensuel", "remises - mensuel"]


async def test_referentiel_supprime_cache_sans_le_droit_interne(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    """Critère 3 : un référentiel supprimé depuis ne dit plus s'il était interne ; il est
    caché à qui n'a pas `referentiels:internal_read`."""
    from ossie_studio.referentiels.model import dump_model
    from ossie_studio.referentiels.repo import model_path
    from tests.space_fixture import forge_edit

    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, {model_path("ancien"): dump_model(_ORDINARY_MODEL)})
    forge_edit(space, {model_path("ancien"): None})
    git = {"space_id": str(space.space_id), "branch_id": str(space.branch_id)}
    await _auditor(app, "lectrice@example.org", "audit:read,spaces:read,referentiels:read")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bea:
        await login(bea, "lectrice@example.org", "mot-de-passe-auditeur")
        assert "ancien" not in await _labels(bea, **git)
    assert "ancien" in await _labels(space.client, **git)


async def test_pagination_ne_mene_pas_a_une_page_vide(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    """Critère 4 : les lignes cachées ne comptent pas dans la page."""
    from ossie_studio.referentiels.model import dump_model
    from ossie_studio.referentiels.repo import model_path
    from tests.space_fixture import forge_edit

    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, {model_path("pays"): dump_model(_ORDINARY_MODEL)})
    await _import_row(app, space.branch_id, "pays")
    for _ in range(3):
        await _import_row(app, uuid.uuid4(), "orpheline")
    await _auditor(app, "lectrice@example.org", "audit:read,spaces:read,referentiels:read")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bea:
        await login(bea, "lectrice@example.org", "mot-de-passe-auditeur")
        page = await bea.get("/api/audit", params={"type": "referentiel_import", "limit": "1"})
        body = page.json()
        assert [e["object_label"] for e in body["events"]] == ["pays - mensuel"]
        assert body["next"] is None
