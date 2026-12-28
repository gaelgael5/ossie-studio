"""Connexion dbt Cloud par service token (ticket 6bddc167).

Aucun compte réel : les réponses de dbt Cloud sont simulées (`tests/dbt_cloud_account.py`).
"""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.databases import dbt_cloud
from ossie_studio.databases.base import DbEngineError
from ossie_studio.databases.dbt_cloud import DbtAccess, normalize_url
from ossie_studio.databases.registry import secret_destination
from tests.conftest import bootstrap_admin, create_plain_user, login
from tests.dbt_cloud_account import (
    ACCESS_URL,
    ACCOUNT_ID,
    ACCOUNT_NAME,
    DISCOVERY_URL,
    TOKEN,
    FakeDbtAccount,
)
from tests.space_connection_helpers import insert_bare_space

ENGINE = "dbt-cloud"
# L'espace où l'administrateur déclare ses connexions (ticket 88bc0595).
SPACE = uuid.UUID("00000000-0000-4000-8000-00000000a004")


@pytest.fixture
def account(monkeypatch: pytest.MonkeyPatch) -> FakeDbtAccount:
    fake = FakeDbtAccount()
    monkeypatch.setattr(dbt_cloud, "transport", fake.transport())
    return fake


@pytest.fixture
async def admin(client: AsyncClient, app: FastAPI) -> AsyncClient:
    await bootstrap_admin(client)
    async with app.state.pool.acquire() as conn:
        await insert_bare_space(conn, "Librairie", space_id=SPACE)
    return client


async def _secret(client: AsyncClient, slug: str = "dbt-jeton", value: str = TOKEN) -> str:
    r = await client.post(
        "/api/secrets",
        json={"slug": slug, "label": "Jeton dbt", "category": ENGINE, "value": value},
    )
    assert r.status_code == 201, r.text
    return slug


def _params(**over: str) -> dict[str, str]:
    return {
        "account_id": ACCOUNT_ID,
        "access_url": ACCESS_URL,
        "discovery_url": DISCOVERY_URL,
        **over,
    }


async def _create(
    client: AsyncClient,
    secret_slug: str = "dbt-jeton",  # noqa: S107 — un slug, pas un secret
    label: str = "dbt Acme",
    params: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        "/api/db-connections",
        json={"space_id": str(SPACE),
            "label": label,
            "engine": ENGINE,
            "params": params if params is not None else _params(),
            "secret_slug": secret_slug,
        },
    )


async def _listed(client: AsyncClient) -> list[dict[str, object]]:
    r = await client.get("/api/db-connections")
    assert r.status_code == 200, r.text
    rows: list[dict[str, object]] = r.json()["connections"]
    return rows


# --- Vérifiée puis enregistrée ----------------------------------------------------------


async def test_connexion_verifiee_puis_enregistree(
    admin: AsyncClient, account: FakeDbtAccount
) -> None:
    await _secret(admin)
    r = await _create(admin)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["engine"] == ENGINE
    assert created["target"] == ACCESS_URL
    assert created["identity"] == f"{ACCOUNT_NAME} ({ACCOUNT_ID})"
    assert created["server_version"] == "enterprise"
    assert created["details"] == {
        "account_id": ACCOUNT_ID,
        "account_name": ACCOUNT_NAME,
        "plan": "enterprise",
        "discovery_url": DISCOVERY_URL,
        # Les environnements de déploiement seulement : pas celui de développement.
        "environments": "2",
    }
    [row] = await _listed(admin)
    assert row["last_status"] == "valid"
    assert row["last_checked_at"]
    # Le jeton part dans l'en-tête, vers les deux API, et nulle part ailleurs.
    assert set(account.authorizations) == {f"Bearer {TOKEN}"}
    assert any(str(q.url) == DISCOVERY_URL for q in account.requests)


async def test_adresses_saisies_sans_schema_ou_avec_barre_finale(
    admin: AsyncClient, account: FakeDbtAccount
) -> None:
    await _secret(admin)
    params = _params(access_url="acme1.us1.dbt.com/", discovery_url=f"{DISCOVERY_URL}/")
    r = await _create(admin, params=params)
    assert r.status_code == 201, r.text
    assert r.json()["target"] == ACCESS_URL
    assert r.json()["details"]["discovery_url"] == DISCOVERY_URL


@pytest.mark.parametrize(
    ("setup", "params", "code"),
    [
        ("admin_down", {}, "dbt_unreachable"),
        ("discovery_down", {}, "dbt_discovery_unreachable"),
        ("status_404", {}, "dbt_account_not_found"),
        ("status_403", {}, "dbt_token_forbidden"),
        ("developer", {}, "dbt_discovery_unavailable"),
        ("discovery_403", {}, "dbt_discovery_unavailable"),
        ("discovery_denied", {}, "dbt_discovery_unavailable"),
        ("discovery_503", {}, "dbt_unavailable"),
        ("", {"access_url": "http://acme1.us1.dbt.com"}, "dbt_url_invalid"),
        ("", {"discovery_url": "https://example.org/graphql"}, "dbt_url_invalid"),
        ("", {"access_url": "https://user:pw@acme1.us1.dbt.com"}, "dbt_url_invalid"),
        ("", {"account_id": "acme"}, "dbt_account_id_invalid"),
    ],
)
async def test_refus_distincts_et_rien_n_est_enregistre(
    admin: AsyncClient,
    account: FakeDbtAccount,
    setup: str,
    params: dict[str, str],
    code: str,
) -> None:
    await _secret(admin)
    if setup == "admin_down":
        account.unreachable = {"acme1.us1.dbt.com"}
    elif setup == "discovery_down":
        account.unreachable = {"acme1.metadata.us1.dbt.com"}
    elif setup.startswith("status_"):
        account.status = int(setup.removeprefix("status_"))
    elif setup == "developer":
        account.plan = "developer"
    elif setup in ("discovery_403", "discovery_503"):
        account.discovery_status = int(setup.removeprefix("discovery_"))
    elif setup == "discovery_denied":
        account.discovery_errors = [{"message": "Not authorized to access this environment"}]
    r = await _create(admin, params=_params(**params))
    assert r.status_code == 400, r.text
    assert r.json()["error"] == code
    assert await _listed(admin) == []


async def test_jeton_refuse(admin: AsyncClient, account: FakeDbtAccount) -> None:
    await _secret(admin, value="dbtc_un_autre_jeton")
    r = await _create(admin)
    assert (r.status_code, r.json()["error"]) == (400, "dbt_token_refused")
    assert await _listed(admin) == []


async def test_secret_d_une_autre_categorie_refuse(
    admin: AsyncClient, account: FakeDbtAccount
) -> None:
    r = await admin.post(
        "/api/secrets",
        json={"slug": "pg", "label": "PG", "category": "postgres", "value": TOKEN},
    )
    assert r.status_code == 201
    r = await _create(admin, secret_slug="pg")
    assert (r.status_code, r.json()["error"]) == (400, "db_connection_secret_invalid")
    assert account.requests == []


async def test_secret_eprouve_avant_d_etre_range(
    admin: AsyncClient, account: FakeDbtAccount
) -> None:
    """« + » de la popup : le jeton est essayé avec les paramètres saisis avant d'être
    rangé ; un jeton refusé n'est jamais stocké."""
    body = {
        "slug": "dbt-moi",
        "label": "Mon jeton dbt",
        "category": ENGINE,
        "verify": {"engine": ENGINE, "params": _params()},
    }
    refused = await admin.post("/api/me/secrets", json={**body, "value": "dbtc_faux"})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "dbt_token_refused"
    ok = await admin.post("/api/me/secrets", json={**body, "value": TOKEN})
    assert ok.status_code == 201, ok.text
    assert ok.json()["identity"] == f"{ACCOUNT_NAME} ({ACCOUNT_ID})"


async def test_parametres_non_prevus_ecartes(admin: AsyncClient, account: FakeDbtAccount) -> None:
    await _secret(admin)
    r = await _create(admin, params={**_params(), "account_name": "Autre nom", "extra": "x"})
    assert r.status_code == 201, r.text
    # Le nom du compte vient de dbt, jamais de l'écran.
    assert r.json()["details"]["account_name"] == ACCOUNT_NAME


# --- Tester, et environnements visibles --------------------------------------------------


async def test_tester_signale_un_jeton_revoque(admin: AsyncClient, account: FakeDbtAccount) -> None:
    await _secret(admin)
    cid = (await _create(admin)).json()["id"]
    r = await admin.post(f"/api/db-connections/{cid}/test")
    assert r.json()["last_status"] == "valid"
    account.valid_tokens = set()  # révoqué ou expiré chez dbt
    r = await admin.post(f"/api/db-connections/{cid}/test")
    assert r.status_code == 200
    assert r.json()["last_status"] == "error"
    assert r.json()["last_error_code"] == "dbt_token_refused"
    [row] = await _listed(admin)
    assert row["last_error_code"] == "dbt_token_refused"


async def test_environnements_ranges_par_projet(
    admin: AsyncClient, account: FakeDbtAccount
) -> None:
    await _secret(admin)
    cid = (await _create(admin)).json()["id"]
    r = await admin.get(f"/api/db-connections/{cid}/schemas")
    assert r.status_code == 200, r.text
    assert r.json()["schemas"] == [
        {"name": "Entrepôt", "tables": 1},
        {"name": "Finance", "tables": 1},
    ]


async def test_toutes_les_pages_d_environnements(account: FakeDbtAccount) -> None:
    account.environments = [
        {"id": 1000 + n, "name": f"env-{n:03}", "project_id": 11, "type": "deployment"}
        for n in range(250)
    ]
    engine = dbt_cloud.DbtCloudEngine()
    found = await engine.list_environments(_params(), TOKEN)
    assert len(found) == 250
    assert {e.id for e in found} == {str(1000 + n) for n in range(250)}
    assert {e.project_name for e in found} == {"Entrepôt"}


async def test_menu_des_moteurs_propose_dbt_cloud(admin: AsyncClient) -> None:
    body = (await admin.get("/api/db-connections/engines")).json()
    engine = next(e for e in body["engines"] if e["engine"] == ENGINE)
    assert engine["secret_category"] == ENGINE
    assert engine["secret_kind"] == "masked"
    assert engine["target_field"] == "access_url"
    assert [f["name"] for f in engine["fields"]] == ["account_id", "access_url", "discovery_url"]
    defaults = {f["name"]: f["default"] for f in engine["fields"]}
    assert defaults["access_url"] == "https://cloud.getdbt.com"
    assert defaults["discovery_url"] == "https://metadata.cloud.getdbt.com/graphql"


# --- Garde-fous ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "keep_path", "expected"),
    [
        ("https://cloud.getdbt.com", False, "https://cloud.getdbt.com"),
        ("emea.dbt.com", False, "https://emea.dbt.com"),
        ("https://ACME1.US1.dbt.com/", False, "https://acme1.us1.dbt.com"),
        ("https://acme1.metadata.us1.dbt.com/graphql/", True, DISCOVERY_URL),
    ],
)
def test_adresses_acceptees(value: str, keep_path: bool, expected: str) -> None:
    assert normalize_url(value, keep_path=keep_path) == expected


@pytest.mark.parametrize(
    "value",
    [
        "http://cloud.getdbt.com",
        "https://cloud.getdbt.com:8443",
        "https://dbt.com.example.org",
        "https://example.org",
        "https://getdbt.com.example.org/graphql",
        "https://cloud.getdbt.com/?next=x",
        "ftp://cloud.getdbt.com",
    ],
)
def test_adresses_refusees(value: str) -> None:
    with pytest.raises(DbEngineError) as caught:
        normalize_url(value, keep_path=True)
    assert caught.value.code == "dbt_url_invalid"


def test_le_jeton_ne_s_affiche_pas() -> None:
    access = DbtAccess.from_params(_params(), TOKEN)
    assert TOKEN not in repr(access)


def test_changer_l_une_des_adresses_deplace_le_secret() -> None:
    base = secret_destination(ENGINE, _params())
    assert base == "https://acme1.us1.dbt.com https://acme1.metadata.us1.dbt.com"
    assert (
        secret_destination(ENGINE, _params(discovery_url="https://acme1.metadata.us1.dbt.com/v2"))
        == base
    )
    assert (
        secret_destination(
            ENGINE, _params(discovery_url="https://autre.metadata.us1.dbt.com/graphql")
        )
        != base
    )
    assert secret_destination(ENGINE, _params(access_url="https://emea.dbt.com")) != base
    assert secret_destination(ENGINE, _params(access_url="http://x")) is None


async def test_aucun_jeton_ne_sort(
    admin: AsyncClient, account: FakeDbtAccount, capsys: pytest.CaptureFixture[str]
) -> None:
    await _secret(admin)
    capsys.readouterr()
    seen: list[str] = []

    async def keep(r: httpx.Response) -> httpx.Response:
        seen.append(r.text + json.dumps(dict(r.headers)))
        return r

    cid = (await keep(await _create(admin))).json()["id"]
    await keep(await admin.get("/api/db-connections"))
    await keep(await admin.post(f"/api/db-connections/{cid}/test"))
    await keep(await admin.get(f"/api/db-connections/{cid}/schemas"))
    await keep(await admin.get("/api/secrets"))
    account.valid_tokens = set()
    await keep(await admin.post(f"/api/db-connections/{cid}/test"))
    account.valid_tokens = {TOKEN}
    account.discovery_status = 403
    await keep(await _create(admin, label="Autre"))
    await keep(await admin.get("/api/audit"))
    output = capsys.readouterr()
    haystack = "\n".join([*seen, output.out, output.err])
    assert TOKEN not in haystack


async def test_rien_n_est_ecrit_dans_le_compte(admin: AsyncClient, account: FakeDbtAccount) -> None:
    await _secret(admin)
    cid = (await _create(admin)).json()["id"]
    await admin.post(f"/api/db-connections/{cid}/test")
    await admin.get(f"/api/db-connections/{cid}/schemas")
    # L'administration n'est que lue ; la Discovery API ne reçoit que des requêtes de
    # lecture (aucune mutation GraphQL).
    admin_calls = [q for q in account.requests if q.url.host == "acme1.us1.dbt.com"]
    assert admin_calls and {q.method for q in admin_calls} == {"GET"}
    for q in account.requests:
        if q.url.host != "acme1.us1.dbt.com":
            assert q.method == "POST"
            assert "mutation" not in json.loads(q.content)["query"]


async def test_non_administrateur_refuse_partout(
    admin: AsyncClient, app: FastAPI, account: FakeDbtAccount
) -> None:
    await _secret(admin)
    cid = (await _create(admin)).json()["id"]
    await create_plain_user(app, "simple@example.org", "mot-de-passe-simple")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as user:
        await login(user, "simple@example.org", "mot-de-passe-simple")
        refused = [
            await user.get("/api/db-connections"),
            await user.get("/api/db-connections/engines"),
            await user.post(f"/api/db-connections/{cid}/test"),
            await user.get(f"/api/db-connections/{cid}/schemas"),
            await user.delete(f"/api/db-connections/{cid}"),
            await _create(user),
        ]
    assert [r.status_code for r in refused] == [403] * len(refused)
