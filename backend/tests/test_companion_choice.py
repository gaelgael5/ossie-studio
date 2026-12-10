"""Choix du moteur dans le volet et sessions Claude côté serveur (ticket 9ab86ed6).

Le moteur Claude est simulé ici (la session de `test_companions.FakeSession`) : ce qui est
vérifié, c'est ce que le serveur lui donne — connexion, clé retenue, en-tête d'identité,
modèle — et ce qu'il refuse, quoi qu'envoie le navigateur. Le vrai programme Claude Code
est éprouvé dans `test_companion_claude.py`.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.companions.catalog import CLAUDE, GITHUB_COPILOT
from ossie_studio.companions.claude import ClaudeRuntime
from ossie_studio.companions.runtime import SessionSpec
from ossie_studio.companions.service import db_accept
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, bootstrap_admin, login
from tests.test_companions import (
    GOOD,
    FakeRuntime,
    FakeSession,
    _browser,
    _events,
    _link,
    _person,
    _profile_id,
    _say,
    _tool_result,
)

CHOICE = "/api/me/companion-choice"
CONNECTIONS = "/api/admin/companion-connections"
CLE = "sk-ant-api03-CLE-COMMUNE-0123456789"
NOUVELLE_CLE = "sk-ant-api03-CLE-REMPLACEE-9876543210"
MODEL = "claude-bedrock-sonnet"


class FakeClaude(ClaudeRuntime):
    """Le vrai contrat du moteur Claude (aucun contrôle d'accès avant d'ouvrir), une
    session simulée à la place du programme Claude Code."""

    def __init__(self, app: FastAPI) -> None:
        super().__init__()
        self.app = app
        self.sessions: list[FakeSession] = []

    async def open(self, spec: SessionSpec) -> FakeSession:  # type: ignore[override]
        session = FakeSession(self.app, spec)
        self.sessions.append(session)
        return session


@pytest.fixture
def claude(app: FastAPI) -> FakeClaude:
    fake = FakeClaude(app)
    app.state.companion_runtimes[CLAUDE] = fake
    return fake


@pytest.fixture
def copilot(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


async def _admin(app: FastAPI) -> AsyncClient:
    http = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await bootstrap_admin(http)
    await login(http, ADMIN_EMAIL, ADMIN_PASSWORD)
    return http


async def _connection(admin: AsyncClient, label: str = "Anthropic direct", **fields: Any) -> str:
    body: dict[str, Any] = {
        "label": label,
        "protocol": "anthropic",
        "base_url": "http://litellm:4000",
        "key": CLE,
        "models": [MODEL, "claude-autre"],
        "identity_header": "x-litellm-customer-id",
    }
    body.update(fields)
    response = await admin.post(CONNECTIONS, json=body)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _accept(app: FastAPI, *companions: str) -> None:
    async with app.state.pool.acquire() as conn:
        for companion_id in companions:
            await db_accept(conn, companion_id, None)


async def _ana(app: FastAPI, email: str = "ana@example.org") -> AsyncClient:
    await _person(app, email, ["spaces:read"])
    return await _browser(app, email)


async def _choose(
    http: AsyncClient, connection_id: str | None, model: str = MODEL
) -> httpx.Response:
    body: dict[str, Any] = {"companion_id": CLAUDE, "connection_id": connection_id, "model": model}
    return await http.put(CHOICE, json=body)


async def _ready(app: FastAPI) -> tuple[AsyncClient, AsyncClient, str]:
    """Claude accepté, une connexion avec clé commune, Ana qui l'a choisie."""
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    connection_id = await _connection(admin)
    ana = await _ana(app)
    response = await _choose(ana, connection_id)
    assert response.status_code == 200, response.text
    return admin, ana, connection_id


# --- Sessions : ce que le serveur donne au moteur ---------------------------------------


async def test_sans_choix_la_session_ne_s_ouvre_pas_et_le_volet_demande_de_choisir(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    await _connection(admin)
    ana = await _ana(app)
    response = await _say(ana, "bonjour", companion=CLAUDE)
    assert response.status_code == 409
    assert response.json()["error"] == "companion_choice_required"
    assert claude.sessions == []


async def test_la_session_recoit_la_connexion_la_cle_l_identite_et_le_modele(
    app: FastAPI, claude: FakeClaude
) -> None:
    _, ana, connection_id = await _ready(app)
    events = _events(await _say(ana, "bonjour", companion=CLAUDE))
    # La session simulée renvoie d'abord le secret qu'elle a reçu : la clé commune.
    assert [e["text"] for e in events if e["type"] == "delta"] == [CLE, "bonjour"]
    (session,) = claude.sessions
    spec = session.spec
    assert spec.companion_id == CLAUDE
    assert spec.model == MODEL
    assert spec.connection is not None
    assert str(spec.connection.connection_id) == connection_id
    assert spec.connection.base_url == "http://litellm:4000"
    assert spec.connection.identity_header == "x-litellm-customer-id"
    assert spec.connection.identity_value == "ana@example.org"


async def test_sans_nom_d_en_tete_aucune_identite_n_est_donnee(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    connection_id = await _connection(admin, identity_header="")
    ana = await _ana(app)
    assert (await _choose(ana, connection_id)).status_code == 200
    _events(await _say(ana, "bonjour", companion=CLAUDE))
    spec = claude.sessions[0].spec
    assert spec.connection is not None
    assert (spec.connection.identity_header, spec.connection.identity_value) == ("", "")


async def test_le_compagnon_claude_lit_par_la_surface_mcp_avec_le_profil_accorde(
    app: FastAPI, claude: FakeClaude
) -> None:
    _, ana, _ = await _ready(app)
    # Aucun compte à relier : le profil se choisit directement (ticket 9ab86ed6).
    mine = (await ana.get("/api/me/companions")).json()
    entry = next(c for c in mine["companions"] if c["id"] == CLAUDE)
    assert entry["needs_account"] is False
    assert entry["linked"] is True
    lecture = str(await _profile_id(app, "lecture"))
    response = await ana.put(
        f"/api/me/companions/{CLAUDE}/agent-profile", json={"agent_profile_id": lecture}
    )
    assert response.status_code == 200, response.text
    success, payload = _tool_result(_events(await _say(ana, "call list_spaces", companion=CLAUDE)))
    assert success
    assert payload["spaces"] == []


async def test_sans_profil_accorde_les_outils_sont_refuses(
    app: FastAPI, claude: FakeClaude
) -> None:
    _, ana, _ = await _ready(app)
    success, _ = _tool_result(_events(await _say(ana, "call list_spaces", companion=CLAUDE)))
    assert not success


async def test_connexion_supprimee_la_session_se_ferme_et_le_volet_demande_de_choisir(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin, ana, connection_id = await _ready(app)
    _events(await _say(ana, "bonjour", companion=CLAUDE))
    assert (await admin.delete(f"{CONNECTIONS}/{connection_id}")).status_code == 200
    response = await _say(ana, "encore", companion=CLAUDE)
    assert response.status_code == 409
    assert response.json()["error"] == "companion_choice_required"
    assert claude.sessions[0].closed
    mine = (await ana.get(CHOICE)).json()
    assert mine["valid"] is False
    assert mine["choice"]["connection_id"] is None


async def test_modele_retire_de_la_liste_autorisee_refuse_a_l_ouverture_suivante(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin, ana, connection_id = await _ready(app)
    _events(await _say(ana, "bonjour", companion=CLAUDE))
    current = next(
        c for c in (await admin.get(CONNECTIONS)).json()["connections"] if c["id"] == connection_id
    )
    update = {
        k: current[k]
        for k in ("label", "protocol", "base_url", "personal_keys", "identity_header", "portal_url")
    }
    body = {**update, "models": ["autre"]}
    response = await admin.put(f"{CONNECTIONS}/{connection_id}", json=body)
    assert response.status_code == 200, response.text
    response = await _say(ana, "encore", companion=CLAUDE)
    assert response.status_code == 409
    assert response.json()["error"] == "companion_choice_required"
    assert claude.sessions[0].closed
    assert (await ana.get(CHOICE)).json()["valid"] is False


async def test_cle_commune_remplacee_la_session_se_rouvre_avec_la_nouvelle(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin, ana, connection_id = await _ready(app)
    _events(await _say(ana, "bonjour", companion=CLAUDE))
    current = next(
        c for c in (await admin.get(CONNECTIONS)).json()["connections"] if c["id"] == connection_id
    )
    update = {
        k: current[k]
        for k in (
            "label",
            "protocol",
            "base_url",
            "personal_keys",
            "models",
            "identity_header",
            "portal_url",
        )
    }
    response = await admin.put(
        f"{CONNECTIONS}/{connection_id}", json={**update, "key": NOUVELLE_CLE}
    )
    assert response.status_code == 200, response.text
    events = _events(await _say(ana, "encore", companion=CLAUDE))
    assert next(e["text"] for e in events if e["type"] == "delta") == NOUVELLE_CLE
    assert len(claude.sessions) == 2
    assert claude.sessions[0].closed


async def test_deux_personnes_chacune_sa_session_et_son_identite(
    app: FastAPI, claude: FakeClaude
) -> None:
    _, ana, connection_id = await _ready(app)
    bob = await _ana(app, "bob@example.org")
    assert (await _choose(bob, connection_id, "claude-autre")).status_code == 200
    _events(await _say(ana, "bonjour", companion=CLAUDE))
    _events(await _say(bob, "salut", companion=CLAUDE))
    specs = {s.spec.connection.identity_value: s.spec for s in claude.sessions if s.spec.connection}
    assert set(specs) == {"ana@example.org", "bob@example.org"}
    assert specs["ana@example.org"].model == MODEL
    assert specs["bob@example.org"].model == "claude-autre"
    assert specs["ana@example.org"].mcp_token != specs["bob@example.org"].mcp_token
    # Le choix de l'une n'est pas celui de l'autre (aucune route ne désigne un autre compte).
    assert (await bob.get(CHOICE)).json()["choice"]["model"] == "claude-autre"
    assert (await ana.get(CHOICE)).json()["choice"]["model"] == MODEL


# --- Le choix : proposé, enregistré, refusé ---------------------------------------------


async def test_options_copilot_relie_et_connexions_utilisables_seulement(
    app: FastAPI, claude: FakeClaude, copilot: FakeRuntime
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE, GITHUB_COPILOT)
    with_key = await _connection(admin, "Avec clé")
    await _connection(admin, "Clés personnelles seulement", key=None, personal_keys=True)
    await _connection(admin, "OpenAI", protocol="openai", base_url="https://api.openai.com/v1")
    await _connection(admin, "Tous les modèles", models=[])
    user_id = await _person(app, "ana@example.org", ["spaces:read"])
    ana = await _browser(app, "ana@example.org")
    mine = (await ana.get(CHOICE)).json()
    assert mine["choice"] is None
    assert mine["valid"] is False
    labels = [o["label"] for o in mine["options"]]
    # Copilot non relié : pas proposé. Ni connexion sans clé pour elle, ni autre protocole.
    assert labels == ["Avec clé", "Tous les modèles"]
    first = mine["options"][0]
    assert first == {
        "companion_id": CLAUDE,
        "connection_id": with_key,
        "label": "Avec clé",
        "personal_key": False,
        "models": [MODEL, "claude-autre"],
    }
    assert mine["options"][1]["models"] is None
    assert "key" not in str(mine).replace("personal_key", "")
    await _link(app, user_id, GOOD)
    labels = [o["label"] for o in (await ana.get(CHOICE)).json()["options"]]
    assert labels == ["GitHub Copilot", "Avec clé", "Tous les modèles"]


async def test_choix_refuse_cote_serveur_quoi_qu_envoie_le_navigateur(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    connection_id = await _connection(admin)
    personal_only = await _connection(admin, "Perso", key=None, personal_keys=True)
    openai = await _connection(admin, "OpenAI", protocol="openai", base_url="https://x.test/v1")
    ana = await _ana(app)
    for target, model in (
        (str(uuid.uuid4()), MODEL),  # connexion inconnue
        (connection_id, "pas-dans-la-liste"),  # modèle non autorisé
        (connection_id, ""),  # aucun modèle
        (personal_only, MODEL),  # aucune clé pour elle
        (openai, MODEL),  # autre protocole
        (None, MODEL),  # aucune connexion
    ):
        response = await _choose(ana, target, model)
        assert response.status_code == 409, (target, model, response.text)
        assert response.json()["error"] == "companion_choice_required"
    assert (await ana.get(CHOICE)).json()["choice"] is None


async def test_choix_d_un_compagnon_non_accepte_ou_inconnu(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    connection_id = await _connection(admin)
    ana = await _ana(app)
    response = await _choose(ana, connection_id)
    assert response.status_code == 403
    response = await ana.put(CHOICE, json={"companion_id": "inconnu"})
    assert response.status_code == 404
    await _accept(app, GITHUB_COPILOT)
    bad = {"companion_id": GITHUB_COPILOT, "connection_id": connection_id}
    assert (await ana.put(CHOICE, json=bad)).status_code == 400


async def test_changer_de_choix_vide_la_conversation_et_ferme_la_session(
    app: FastAPI, claude: FakeClaude
) -> None:
    _, ana, connection_id = await _ready(app)
    _events(await _say(ana, "bonjour", companion=CLAUDE))
    conversation = f"/api/companions/{CLAUDE}/conversation"
    assert len((await ana.get(conversation)).json()["messages"]) == 2
    # Rechoisir le même : rien n'est effacé.
    assert (await _choose(ana, connection_id, MODEL)).status_code == 200
    assert len((await ana.get(conversation)).json()["messages"]) == 2
    assert not claude.sessions[0].closed
    # Un autre modèle : conversation vidée, session fermée, la suivante avec le nouveau.
    assert (await _choose(ana, connection_id, "claude-autre")).status_code == 200
    assert (await ana.get(conversation)).json()["messages"] == []
    assert claude.sessions[0].closed
    _events(await _say(ana, "re", companion=CLAUDE))
    assert claude.sessions[-1].spec.model == "claude-autre"


async def test_le_choix_survit_au_redemarrage(app: FastAPI, claude: FakeClaude) -> None:
    _, ana, connection_id = await _ready(app)
    await app.state.companion_sessions.close_all()
    mine = (await ana.get(CHOICE)).json()
    assert mine["valid"] is True
    expected = {"companion_id": CLAUDE, "connection_id": connection_id, "model": MODEL}
    assert mine["choice"] == expected


async def test_claude_pret_dans_la_liste_du_volet_s_il_y_a_une_connexion(
    app: FastAPI, claude: FakeClaude
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    ana = await _ana(app)
    listed = {c["id"]: c for c in (await ana.get("/api/companions")).json()}
    assert listed[CLAUDE]["linked"] is False
    await _connection(admin)
    listed = {c["id"]: c for c in (await ana.get("/api/companions")).json()}
    assert listed[CLAUDE]["linked"] is True


async def test_pas_de_flux_oauth_pour_claude(app: FastAPI, claude: FakeClaude) -> None:
    await _accept(app, CLAUDE)
    ana = await _ana(app)
    response = await ana.get(f"/api/companions/{CLAUDE}/oauth/start", follow_redirects=False)
    assert response.status_code == 303
    assert "companion_error=companion_unknown" in response.headers["location"]


# --- Modèles proposés pour une connexion ------------------------------------------------


async def test_modeles_autorises_sans_appel_a_la_connexion(
    app: FastAPI, claude: FakeClaude
) -> None:
    calls: list[httpx.Request] = []
    app.state.http_client_factory = lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(500))
    )
    _, ana, connection_id = await _ready(app)
    response = await ana.get(f"{CHOICE}/connections/{connection_id}/models")
    assert response.status_code == 200
    assert [m["id"] for m in response.json()["models"]] == [MODEL, "claude-autre"]
    assert calls == []


async def test_tous_les_modeles_lus_avec_la_cle_retenue(
    app: FastAPI, claude: FakeClaude
) -> None:
    calls: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"data": [{"id": "m1", "display_name": "Modèle 1"}]})

    app.state.http_client_factory = lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(answer)
    )
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    connection_id = await _connection(admin, models=[])
    ana = await _ana(app)
    response = await ana.get(f"{CHOICE}/connections/{connection_id}/models")
    assert response.status_code == 200, response.text
    assert response.json()["models"] == [{"id": "m1", "display_name": "Modèle 1"}]
    assert calls[0].headers["x-api-key"] == CLE
    assert CLE not in response.text
    # « Tous » : n'importe quel modèle annoncé peut être choisi.
    assert (await _choose(ana, connection_id, "m1")).status_code == 200


async def test_modeles_d_une_connexion_inutilisable_404(app: FastAPI, claude: FakeClaude) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE)
    personal_only = await _connection(admin, "Perso", key=None, personal_keys=True)
    ana = await _ana(app)
    for target in (personal_only, str(uuid.uuid4())):
        response = await ana.get(f"{CHOICE}/connections/{target}/models")
        assert response.status_code == 404


async def test_moteur_arrete_la_session_est_remplacee_au_message_suivant(
    app: FastAPI, claude: FakeClaude
) -> None:
    _, ana, _ = await _ready(app)
    _events(await _say(ana, "bonjour", companion=CLAUDE))
    # Ce que pose le vrai moteur quand son processus s'arrête (`ClaudeSession.broken`).
    claude.sessions[0].broken = True  # type: ignore[attr-defined]
    _events(await _say(ana, "encore", companion=CLAUDE))
    assert len(claude.sessions) == 2
    assert claude.sessions[0].closed
    # La session neuve reçoit la reprise de la conversation en tête du premier message.
    events = _events(await _say(ana, "et alors", companion=CLAUDE))
    assert len(claude.sessions) == 2
    assert [e["text"] for e in events if e["type"] == "delta"][-1] == "et alors"


async def test_cle_commune_illisible_la_connexion_n_est_pas_proposee_sans_casser_le_volet(
    app: FastAPI, claude: FakeClaude, copilot: FakeRuntime
) -> None:
    admin = await _admin(app)
    await _accept(app, CLAUDE, GITHUB_COPILOT)
    connection_id = await _connection(admin)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE secrets SET value_encrypted = $1 WHERE slug = "
            "(SELECT secret_slug FROM companion_connections WHERE id = $2)",
            b"illisible",
            uuid.UUID(connection_id),
        )
    ana = await _ana(app)
    listed = await ana.get("/api/companions")
    assert listed.status_code == 200
    assert {c["id"]: c["linked"] for c in listed.json()}[CLAUDE] is False
    assert (await ana.get(CHOICE)).json()["options"] == []
    assert (await _choose(ana, connection_id)).status_code == 409
