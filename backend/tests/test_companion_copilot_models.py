"""Choix du modèle de Copilot, par personne (ticket 6f84fe9f).

Le moteur Copilot est un seul processus partagé : la liste des modèles doit être celle de
la personne, lue avec son propre jeton GitHub (`models.list` du Copilot SDK), jamais celle
d'une autre. Ici, le processus est remplacé par un faux client qui rend une liste par
jeton ; ce qui est vérifié, c'est ce que le serveur lui demande et ce qu'il en fait. Le
constat avec un vrai compte Copilot reste à faire hors des tests.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import httpx
from copilot.rpc import ModelList, ModelsListRequest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.companions import errors
from ossie_studio.companions.catalog import CLAUDE, GITHUB_COPILOT
from ossie_studio.companions.choice import db_get_choice
from ossie_studio.companions.copilot import CopilotRuntime, offered_models, session_options
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import EngineModel, ModelCatalog, SessionSpec
from ossie_studio.crypto import SecretValue
from tests.test_companions import (
    FakeRuntime,
    FakeSession,
    _accept,
    _browser,
    _events,
    _github_factory,
    _link,
    _person,
    _say,
)

CHOICE = "/api/me/companion-choice"
MODELS = f"{CHOICE}/companions/{GITHUB_COPILOT}/models"
CONVERSATION = f"/api/companions/{GITHUB_COPILOT}/conversation"


def _model(model_id: str, name: str, state: str | None = None) -> dict[str, Any]:
    model: dict[str, Any] = {
        "id": model_id,
        "name": name,
        "capabilities": {"supports": {}, "limits": {}},
    }
    if state is not None:
        model["policy"] = {"state": state}
    return model


# Deux abonnements différents : Ana a GPT-5 et Sonnet, Bob n'a que GPT-4.1.
LISTS: dict[str, list[dict[str, Any]]] = {
    "gho_ana": [
        _model("gpt-5", "GPT-5"),
        _model("claude-sonnet-4.5", "Claude Sonnet 4.5", "enabled"),
        # Désactivé par la politique de l'organisation : jamais proposé.
        _model("o3", "o3", "disabled"),
        # Mode automatique du moteur : hors du ticket, « Par défaut » le remplace.
        _model("auto", "Auto"),
    ],
    "gho_bob": [_model("gpt-4.1", "GPT-4.1", "unconfigured")],
}


class ModelsRuntime(FakeRuntime):
    """Le vrai contrat de Copilot pour la liste et le repli sur le modèle par défaut ; la
    réponse de `models.list` vient de `listed`, par jeton, au lieu du processus Copilot."""

    def __init__(self, app: FastAPI) -> None:
        super().__init__(app)
        self.listed: dict[str, list[dict[str, Any]]] = {k: list(v) for k, v in LISTS.items()}
        self.asked: list[str] = []
        self.unreadable = False

    async def _list_models(self, token: SecretValue) -> Any:
        self.asked.append(token.reveal())
        if self.unreadable:
            raise RuntimeError("moteur arrêté")
        return ModelList.from_dict({"models": self.listed.get(token.reveal(), [])})

    async def open(self, spec: SessionSpec) -> FakeSession:  # type: ignore[override]
        # Comme `CopilotRuntime.open` : le modèle est revérifié avant l'ouverture.
        return await super().open(await self.offered_spec(spec))


def _runtime(app: FastAPI) -> ModelsRuntime:
    fake = ModelsRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


async def _ready(app: FastAPI, email: str, token: str) -> AsyncClient:
    user_id = await _person(app, email, ["spaces:read"])
    await _link(app, user_id, token)
    return await _browser(app, email)


async def _choose(http: AsyncClient, model: str, **extra: Any) -> httpx.Response:
    return await http.put(CHOICE, json={"companion_id": GITHUB_COPILOT, "model": model, **extra})


async def _messages(http: AsyncClient) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = (await http.get(CONVERSATION)).json()["messages"]
    return messages


# --- Le moteur : liste par jeton, modèle passé à l'ouverture ----------------------------


class FakeEngineSession:
    def on(self, _callback: Any) -> None:
        return None

    async def disconnect(self) -> None:
        return None


class FakeClient:
    """Le client du Copilot SDK, réduit à ce que `CopilotRuntime` appelle."""

    def __init__(self, listed: dict[str, list[dict[str, Any]]]) -> None:
        self.listed = listed
        self.requests: list[ModelsListRequest] = []
        self.created: list[dict[str, Any]] = []
        self.rpc = SimpleNamespace(models=SimpleNamespace(list=self._list))

    async def _list(
        self,
        request: ModelsListRequest,
        *,
        timeout: float | None = None,  # noqa: ASYNC109 — la signature du SDK
    ) -> Any:
        assert timeout is not None  # jamais d'attente sans fin
        self.requests.append(request)
        token = request.git_hub_token or ""
        if token not in self.listed:
            raise RuntimeError("401 Bad credentials")
        return ModelList.from_dict({"models": self.listed[token]})

    async def create_session(self, **options: Any) -> FakeEngineSession:
        self.created.append(options)
        return FakeEngineSession()


def _engine(listed: dict[str, list[dict[str, Any]]] = LISTS) -> tuple[CopilotRuntime, FakeClient]:
    runtime = CopilotRuntime(_github_factory())
    client = FakeClient(listed)
    runtime._client = client  # type: ignore[assignment]  # le processus Copilot, simulé
    return runtime, client


def _spec(github: str = "gho_ana", model: str = "") -> SessionSpec:
    return SessionSpec(
        uuid.uuid4(),
        GITHUB_COPILOT,
        SecretValue(github),
        "http://ossie/mcp",
        SecretValue("mcp-jeton"),
        model=model,
    )


async def test_la_liste_est_lue_avec_le_jeton_de_la_personne_et_rien_d_autre() -> None:
    runtime, client = _engine()
    assert isinstance(runtime, ModelCatalog)
    ana = await runtime.models(SecretValue("gho_ana"))
    bob = await runtime.models(SecretValue("gho_bob"))
    assert ana == [
        EngineModel("gpt-5", "GPT-5"),
        EngineModel("claude-sonnet-4.5", "Claude Sonnet 4.5"),
    ]
    assert bob == [EngineModel("gpt-4.1", "GPT-4.1")]
    # Chaque lecture porte le jeton de la personne : aucune ne retombe sur le compte du
    # client (il n'en a pas), aucune n'est servie par le cache d'une autre.
    assert [r.git_hub_token for r in client.requests] == ["gho_ana", "gho_bob"]
    assert [r.selection_id for r in client.requests] == [None, None]


async def test_liste_illisible_un_refus_nomme() -> None:
    runtime, _ = _engine()
    try:
        await runtime.models(SecretValue("gho_inconnu"))
    except CompanionError as exc:
        assert exc.code == errors.COMPANION_MODELS_UNAVAILABLE
    else:
        raise AssertionError("liste lue pour un jeton refusé")


def test_ni_modele_desactive_par_l_organisation_ni_mode_automatique() -> None:
    found = ModelList.from_dict({"models": LISTS["gho_ana"]})
    assert [m.id for m in offered_models(found)] == ["gpt-5", "claude-sonnet-4.5"]
    # Sans nom lisible : l'identifiant.
    unnamed = ModelList.from_dict({"models": [_model("gpt-x", "")]})
    assert offered_models(unnamed) == [EngineModel("gpt-x", "gpt-x")]


def test_le_modele_choisi_part_dans_les_options_de_la_session() -> None:
    assert session_options(_spec(model="gpt-5"))["model"] == "gpt-5"
    assert "model" not in session_options(_spec())


async def test_ouverture_avec_le_modele_choisi_s_il_est_propose() -> None:
    runtime, client = _engine()
    await runtime.open(_spec(model="gpt-5"))
    assert client.created[-1]["model"] == "gpt-5"
    assert client.created[-1]["github"]["token"] == "gho_ana"


async def test_ouverture_sans_choix_modele_par_defaut_sans_lire_la_liste() -> None:
    runtime, client = _engine()
    await runtime.open(_spec())
    assert "model" not in client.created[-1]
    assert client.requests == []


async def test_modele_plus_propose_la_session_s_ouvre_avec_le_modele_par_defaut() -> None:
    runtime, client = _engine()
    # Le modèle d'Ana n'est pas dans l'abonnement de Bob.
    await runtime.open(_spec("gho_bob", model="gpt-5"))
    assert "model" not in client.created[-1]
    # Liste illisible : jamais un modèle qu'on n'a pas pu revérifier, pas d'échec non plus.
    await runtime.open(_spec("gho_inconnu", model="gpt-5"))
    assert "model" not in client.created[-1]
    assert len(client.created) == 2


# --- Le volet : la liste de la personne, le choix, la conversation -----------------------


async def test_chaque_personne_voit_sa_propre_liste(app: FastAPI) -> None:
    runtime = _runtime(app)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", "gho_ana")
    bob = await _ready(app, "bob@example.org", "gho_bob")
    r_ana = await ana.get(MODELS)
    r_bob = await bob.get(MODELS)
    assert r_ana.status_code == 200, r_ana.text
    assert r_ana.json()["models"] == [
        {"id": "gpt-5", "display_name": "GPT-5"},
        {"id": "claude-sonnet-4.5", "display_name": "Claude Sonnet 4.5"},
    ]
    assert r_bob.json()["models"] == [{"id": "gpt-4.1", "display_name": "GPT-4.1"}]
    assert runtime.asked == ["gho_ana", "gho_bob"]


async def test_choisir_un_modele_propose_l_enregistre_et_la_session_le_recoit(
    app: FastAPI,
) -> None:
    runtime = _runtime(app)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", "gho_ana")
    response = await _choose(ana, "gpt-5")
    assert response.status_code == 200, response.text
    assert response.json()["choice"] == {
        "companion_id": GITHUB_COPILOT,
        "connection_id": None,
        "model": "gpt-5",
    }
    assert response.json()["valid"] is True
    _events(await _say(ana, "bonjour"))
    assert runtime.sessions[0].spec.model == "gpt-5"
    # Rangé en base : retrouvé après un rechargement comme après un redémarrage.
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
        stored = await db_get_choice(conn, user_id)
    assert stored is not None and stored.model == "gpt-5"
    assert (await ana.get(CHOICE)).json()["choice"]["model"] == "gpt-5"


async def test_sans_choix_le_compagnon_fonctionne_comme_avant(app: FastAPI) -> None:
    runtime = _runtime(app)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", "gho_ana")
    _events(await _say(ana, "bonjour"))
    assert runtime.sessions[0].spec.model == ""
    assert runtime.asked == []


async def test_un_modele_hors_de_la_liste_de_la_personne_est_refuse(app: FastAPI) -> None:
    _runtime(app)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", "gho_ana")
    # Le modèle de Bob, un modèle désactivé par l'organisation, le mode automatique.
    for model in ("gpt-4.1", "o3", "auto"):
        response = await _choose(ana, model)
        assert response.status_code == 409, model
        assert response.json()["error"] == "companion_choice_required"
    assert (await ana.get(CHOICE)).json()["choice"] is None


async def test_changer_de_modele_vide_la_conversation_et_la_suivante_part_avec_le_nouveau(
    app: FastAPI,
) -> None:
    runtime = _runtime(app)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", "gho_ana")
    _events(await _say(ana, "un"))
    assert len(await _messages(ana)) == 2
    assert (await _choose(ana, "gpt-5")).status_code == 200
    assert await _messages(ana) == []
    assert runtime.sessions[0].closed
    _events(await _say(ana, "deux"))
    assert runtime.sessions[1].spec.model == "gpt-5"
    # Retour à « Par défaut » : un changement lui aussi.
    assert (await _choose(ana, "")).status_code == 200
    assert await _messages(ana) == []
    _events(await _say(ana, "trois"))
    assert runtime.sessions[2].spec.model == ""


async def test_rechoisir_le_modele_en_cours_n_efface_rien(app: FastAPI) -> None:
    runtime = _runtime(app)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", "gho_ana")
    assert (await _choose(ana, "gpt-5")).status_code == 200
    _events(await _say(ana, "un"))
    assert (await _choose(ana, "gpt-5")).status_code == 200
    assert len(await _messages(ana)) == 2
    assert not runtime.sessions[0].closed


async def test_modele_retire_la_session_s_ouvre_avec_le_modele_par_defaut(app: FastAPI) -> None:
    runtime = _runtime(app)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", "gho_ana")
    assert (await _choose(ana, "gpt-5")).status_code == 200
    # Abonnement changé : GPT-5 n'est plus proposé à Ana.
    runtime.listed["gho_ana"] = [_model("claude-sonnet-4.5", "Claude Sonnet 4.5")]
    events = _events(await _say(ana, "bonjour"))
    assert not [e for e in events if e["type"] == "error"]
    assert runtime.sessions[0].spec.model == ""
    # Le choix reste : le volet, qui lit la liste, dit qu'il n'est plus proposé.
    assert (await ana.get(CHOICE)).json()["choice"]["model"] == "gpt-5"
    listed = [m["id"] for m in (await ana.get(MODELS)).json()["models"]]
    assert "gpt-5" not in listed


async def test_liste_illisible_le_volet_le_dit_et_la_conversation_reste(app: FastAPI) -> None:
    runtime = _runtime(app)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", "gho_ana")
    assert (await _choose(ana, "gpt-5")).status_code == 200
    _events(await _say(ana, "un"))
    runtime.unreadable = True
    response = await ana.get(MODELS)
    assert response.status_code == 502
    assert response.json()["error"] == "companion_models_unavailable"
    # Changer est refusé, sans rien effacer ni changer.
    response = await _choose(ana, "claude-sonnet-4.5")
    assert response.status_code == 502
    assert response.json()["error"] == "companion_models_unavailable"
    assert len(await _messages(ana)) == 2
    assert (await ana.get(CHOICE)).json()["choice"]["model"] == "gpt-5"
    # La conversation continue, sur la session ouverte et son modèle.
    _events(await _say(ana, "deux"))
    assert len(runtime.sessions) == 1
    assert runtime.sessions[0].spec.model == "gpt-5"


async def test_liste_refusee_sans_compte_relie_ou_hors_de_copilot(app: FastAPI) -> None:
    _runtime(app)
    await _accept(app)
    await _person(app, "ana@example.org", ["spaces:read"])
    ana = await _browser(app, "ana@example.org")
    response = await ana.get(MODELS)
    assert response.status_code == 409
    assert response.json()["error"] == "companion_token_missing"
    # Un moteur sur connexion n'a pas de liste à lui : ses modèles sont ceux de la connexion.
    response = await ana.get(f"{CHOICE}/companions/{CLAUDE}/models")
    assert response.status_code == 404


async def test_liste_refusee_si_copilot_n_est_pas_accepte(app: FastAPI) -> None:
    runtime = _runtime(app)
    ana = await _ready(app, "ana@example.org", "gho_ana")
    response = await ana.get(MODELS)
    assert response.status_code == 403
    assert response.json()["error"] == "companion_not_accepted"
    assert runtime.asked == []


async def test_copilot_n_a_toujours_pas_de_connexion(app: FastAPI) -> None:
    _runtime(app)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", "gho_ana")
    response = await _choose(ana, "gpt-5", connection_id=str(uuid.uuid4()))
    assert response.status_code == 400
