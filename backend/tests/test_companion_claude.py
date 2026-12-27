"""Moteur Claude du compagnon (ticket 9ab86ed6) : le Claude Agent SDK sur une connexion au
protocole Anthropic, sans aucun outil propre au moteur, sans réglage lu sur le disque, avec
la clé, l'adresse, le modèle et l'identité de la personne passés à SA session seulement.

Deux familles de tests, toutes sans base :
- la construction de la session (environnement du sous-processus, options, répertoire,
  permission, lecture des refus), sans lancer le moteur ;
- le vrai programme Claude Code embarqué dans le SDK, lancé contre un faux service au
  protocole Anthropic qui garde chaque requête, et un faux MCP. C'est ce qui prouve ce
  qui part réellement : outils, clé, en-tête d'identité, modèle, fichiers du disque.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import stat
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.companions import errors
from ossie_studio.companions.catalog import CLAUDE
from ossie_studio.companions.claude import ClaudeRuntime, TurnReader, turn_error_code
from ossie_studio.companions.claude_options import (
    SessionFolder,
    build_env,
    permission_handler,
    session_options,
)
from ossie_studio.companions.claude_skills import SKILL_TOOL_NAME
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import (
    CompanionEvent,
    SessionConnection,
    SessionSpec,
    ToolRequest,
)
from ossie_studio.companions.service import db_accept
from ossie_studio.crypto import SecretValue
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, bootstrap_admin, login
from tests.fake_anthropic import FakeAnthropic, FakeMcp, free_port, serving
from tests.fake_mcp import GOOD_TOKEN, fake_net
from tests.test_companion_mcp_session import _catalog, _enable
from tests.test_companions import _browser, _person

KEY_A = "sk-ant-api03-CLE-DE-ALICE-0001"
KEY_B = "sk-ant-api03-CLE-DE-BOB-0002"
MODEL = "claude-bedrock-sonnet"  # un nom de passerelle, qui ne commence pas par « claude- »


def _spec(
    tmp: Path | None = None,
    *,
    key: str = KEY_A,
    base_url: str = "http://127.0.0.1:9",
    header: str = "x-litellm-customer-id",
    identity: str = "alice@example.org",
    model: str = MODEL,
    mcp_url: str = "http://127.0.0.1:9/mcp",
    confirm: Any = None,
    role: str = "",
    personal: str = "",
) -> SessionSpec:
    extra: dict[str, Any] = {}
    if confirm is not None:
        extra["confirm"] = confirm
    return SessionSpec(
        uuid.uuid4(),
        "claude",
        SecretValue(key),
        mcp_url,
        SecretValue("osc_jeton_mcp_de_la_session"),
        role_instructions=role,
        personal_instructions=personal,
        connection=SessionConnection(
            connection_id=uuid.uuid4(),
            base_url=base_url,
            identity_header=header,
            identity_value=identity,
        ),
        model=model,
        **extra,
    )


def _entries(path: Path) -> list[Path]:
    return list(path.iterdir())


# --- Environnement du sous-processus ----------------------------------------------------

POISONED = {
    "PATH": "/usr/bin:/bin",
    "ANTHROPIC_API_KEY": "sk-cle-du-serveur",
    "ANTHROPIC_AUTH_TOKEN": "jeton-du-serveur",
    "CLAUDE_CODE_OAUTH_TOKEN": "abonnement-claude-ai",
    "CLAUDE_CODE_USE_BEDROCK": "1",
    "ANTHROPIC_CUSTOM_HEADERS": "x-autre: fuite",
    "OSSIE_MASTER_KEY": "cle-maitresse",
    "DATABASE_URL": "postgresql://ossie:motdepasse@db/ossie",
}


def test_environnement_ne_reprend_aucune_valeur_du_serveur(tmp_path: Path) -> None:
    folder = SessionFolder.create(tmp_path)
    # Ce que reçoit réellement le sous-processus : le SDK ajoute `env` à l'environnement
    # du serveur (`{**os.environ, **env}`).
    env = {**POISONED, **build_env(_spec(), folder, POISONED)}
    assert env["PATH"] == "/usr/bin:/bin"
    # Rien de ce que porte le processus du serveur ne passe au moteur : ni ses secrets, ni
    # un abonnement claude.ai, ni un autre fournisseur, ni d'autres en-têtes.
    for name in ("ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK"):
        assert env[name] == ""
    assert env["OSSIE_MASTER_KEY"] == ""
    assert env["DATABASE_URL"] == ""
    assert "cle-maitresse" not in json.dumps(env)
    assert "motdepasse" not in json.dumps(env)


def test_environnement_porte_la_cle_l_adresse_et_le_modele_de_la_session(tmp_path: Path) -> None:
    folder = SessionFolder.create(tmp_path)
    env = build_env(_spec(base_url="http://litellm:4000"), folder, POISONED)
    assert env["ANTHROPIC_API_KEY"] == KEY_A
    assert env["ANTHROPIC_BASE_URL"] == "http://litellm:4000"
    assert env["HOME"] == str(folder.home)
    assert env["CLAUDE_CONFIG_DIR"] == str(folder.config)
    # Tout appel, même de fond, part avec le modèle choisi : la passerelle n'en voit pas
    # d'autre, et un modèle « haiku » non autorisé n'est jamais demandé.
    for alias in ("OPUS", "SONNET", "HAIKU", "FABLE"):
        assert env[f"ANTHROPIC_DEFAULT_{alias}_MODEL"] == MODEL
    assert env["ANTHROPIC_SMALL_FAST_MODEL"] == MODEL
    assert env["CLAUDE_CODE_SUBAGENT_MODEL"] == MODEL
    assert env["ENABLE_TOOL_SEARCH"] == "false"
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"


def test_l_environnement_du_processus_du_serveur_reste_intact(tmp_path: Path) -> None:
    before = dict(os.environ)
    build_env(_spec(), SessionFolder.create(tmp_path))
    assert dict(os.environ) == before
    assert os.environ.get("ANTHROPIC_API_KEY") != KEY_A


def test_en_tete_d_identite_seulement_si_la_connexion_le_nomme(tmp_path: Path) -> None:
    folder = SessionFolder.create(tmp_path)
    named = build_env(_spec(), folder, POISONED)
    assert named["ANTHROPIC_CUSTOM_HEADERS"] == "x-litellm-customer-id: alice@example.org"
    unnamed = build_env(_spec(header=""), folder, POISONED)
    # Vide, et non absent : l'en-tête hérité du serveur (`x-autre: fuite`) ne passe pas.
    assert unnamed["ANTHROPIC_CUSTOM_HEADERS"] == ""


@pytest.mark.parametrize(
    "identity", ["alice@example.org\nx-api-key: vol", "alice\r\nx: y", "a b", "élise@example.org"]
)
def test_valeur_d_identite_qui_ajouterait_un_en_tete_refusee(tmp_path: Path, identity: str) -> None:
    with pytest.raises(ValueError):
        build_env(_spec(identity=identity), SessionFolder.create(tmp_path), POISONED)


# --- Options et répertoire de session ---------------------------------------------------


async def _allow_all(_request: ToolRequest) -> bool:
    return True


def test_options_coupent_les_outils_les_reglages_et_les_skills(tmp_path: Path) -> None:
    folder = SessionFolder.create(tmp_path)
    spec = _spec(role="Rôle : réponds en vers.", personal="Signe AZERTY-77.")
    folder.write(spec, "Consignes de base.")
    options = session_options(spec, folder, {"PATH": "/bin"})
    assert options.tools == []
    assert options.allowed_tools == []
    assert options.setting_sources == []
    assert options.skills == []
    assert options.plugins == []
    assert options.strict_mcp_config is True
    assert options.verbatim_prompts is True
    assert options.model == MODEL
    assert options.cwd == str(folder.work)
    assert options.can_use_tool is not None
    assert options.permission_mode in (None, "default")


def test_le_repertoire_de_travail_est_vide_et_les_fichiers_de_session_a_cote(
    tmp_path: Path,
) -> None:
    folder = SessionFolder.create(tmp_path)
    spec = _spec(role="Rôle : réponds en vers.", personal="Signe AZERTY-77.")
    folder.write(spec, "Consignes de base.")
    assert list(folder.work.iterdir()) == []
    config = json.loads(folder.mcp_config.read_text())
    ossie = config["mcpServers"]["ossie"]
    assert ossie == {
        "type": "http",
        "url": spec.mcp_url,
        "headers": {"Authorization": "Bearer osc_jeton_mcp_de_la_session"},
    }
    assert list(config["mcpServers"]) == ["ossie"]
    # Le jeton MCP est dans un fichier lisible du seul utilisateur, jamais en argument de
    # commande (visible de tout processus du conteneur).
    assert stat.S_IMODE(folder.mcp_config.stat().st_mode) == 0o600
    prompt = folder.system_prompt.read_text()
    assert prompt.startswith("Consignes de base.")
    assert "Rôle : réponds en vers." in prompt
    assert "Signe AZERTY-77." in prompt
    options = session_options(spec, folder, {"PATH": "/bin"})
    assert options.mcp_servers == str(folder.mcp_config)
    assert options.system_prompt == {"type": "file", "path": str(folder.system_prompt)}


def test_supprimer_le_repertoire_de_session_emporte_tout(tmp_path: Path) -> None:
    folder = SessionFolder.create(tmp_path)
    folder.write(_spec(), "base")
    (folder.config / "projects").mkdir()
    (folder.config / "projects" / "transcript.jsonl").write_text("{}")
    folder.remove()
    assert not folder.root.exists()
    folder.remove()  # une seconde fois : sans erreur


async def test_ouverture_refusee_ne_laisse_pas_de_repertoire(tmp_path: Path) -> None:
    class Broken:
        def __init__(self, _options: object) -> None:
            pass

        async def connect(self) -> None:
            raise RuntimeError("programme introuvable")

    runtime = ClaudeRuntime(client_factory=Broken, root=tmp_path)
    with pytest.raises(CompanionError) as refused:
        await runtime.open(_spec())
    assert refused.value.code == errors.COMPANION_PROVIDER_UNAVAILABLE
    assert _entries(tmp_path) == []


async def test_ouverture_annulee_ne_laisse_pas_de_repertoire(tmp_path: Path) -> None:
    class Slow:
        def __init__(self, _options: object) -> None:
            pass

        async def connect(self) -> None:
            await asyncio.sleep(60)

    runtime = ClaudeRuntime(client_factory=Slow, root=tmp_path)
    task = asyncio.create_task(runtime.open(_spec()))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _entries(tmp_path) == []


async def test_session_sans_connexion_ni_modele_refusee(tmp_path: Path) -> None:
    runtime = ClaudeRuntime(root=tmp_path)
    spec = SessionSpec(
        uuid.uuid4(), "claude", SecretValue(KEY_A), "http://x/mcp", SecretValue("osc_x")
    )
    with pytest.raises(CompanionError) as refused:
        await runtime.open(spec)
    assert refused.value.code == errors.COMPANION_CHOICE_REQUIRED


# --- Permission : seuls les outils d'Ossie, chacun selon la personne --------------------


async def test_un_outil_hors_d_ossie_est_refuse_sans_demander() -> None:
    asked: list[ToolRequest] = []

    async def confirm(request: ToolRequest) -> bool:
        asked.append(request)
        return True

    decide = permission_handler(confirm)
    for name in ("Bash", "Read", "WebFetch", "mcp__autre__write", "mcp__ossie_x__read"):
        result = await decide(name, {"command": "id"}, ToolPermissionContext(tool_use_id="t1"))
        assert isinstance(result, PermissionResultDeny)
    assert asked == []


async def test_un_outil_d_ossie_passe_par_la_decision_de_la_personne() -> None:
    asked: list[ToolRequest] = []
    answers = iter([True, False])

    async def confirm(request: ToolRequest) -> bool:
        asked.append(request)
        return next(answers)

    decide = permission_handler(confirm)
    context = ToolPermissionContext(tool_use_id="toolu_1")
    accepted = await decide("mcp__ossie__write_document", {"a": 1}, context)
    refused = await decide("mcp__ossie__write_document", {"a": 2}, context)
    assert isinstance(accepted, PermissionResultAllow)
    assert isinstance(refused, PermissionResultDeny)
    assert asked[0] == ToolRequest("write_document", {"a": 1}, "toolu_1")


# --- Lecture d'un tour : événements et refus --------------------------------------------


@pytest.mark.parametrize(
    ("status", "engine_error", "text", "code"),
    [
        (401, "authentication_failed", "Invalid API key", errors.COMPANION_KEY_REFUSED),
        (403, "authentication_failed", "key not allowed", errors.COMPANION_MODEL_REFUSED),
        (404, "model_not_found", "issue with the selected model", errors.COMPANION_MODEL_REFUSED),
        (429, "rate_limit", "rate limited", errors.COMPANION_LIMIT_REACHED),
        (402, "billing_error", "credit", errors.COMPANION_LIMIT_REACHED),
        (400, "unknown", "400 Budget has been exceeded!", errors.COMPANION_LIMIT_REACHED),
        (400, "invalid_request", "prompt is too long", errors.COMPANION_TURN_FAILED),
        (500, "server_error", "boom", errors.COMPANION_PROVIDER_UNAVAILABLE),
        (None, "server_error", "ECONNREFUSED", errors.COMPANION_PROVIDER_UNAVAILABLE),
        (None, None, "", errors.COMPANION_TURN_FAILED),
    ],
)
def test_un_refus_du_service_devient_un_code_clair(
    status: int | None, engine_error: str | None, text: str, code: str
) -> None:
    assert turn_error_code(status, engine_error, text) == code


def _result(*, is_error: bool = False, status: int | None = None, text: str = "") -> ResultMessage:
    return ResultMessage(
        subtype="success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=is_error,
        num_turns=1,
        session_id="s",
        result=text,
        api_error_status=status,
    )


def test_un_tour_normal_donne_fragments_message_et_outils() -> None:
    reader = TurnReader()
    text = {"type": "text_delta", "text": "Bon"}
    delta = {"type": "content_block_delta", "index": 0, "delta": text}
    events: list[CompanionEvent] = []
    for message in (
        StreamEvent(uuid="u", session_id="s", event=delta),
        AssistantMessage(content=[TextBlock("Bonjour")], model=MODEL),
        AssistantMessage(
            content=[ToolUseBlock("toolu_1", "mcp__ossie__read_document", {"x": 1})], model=MODEL
        ),
        UserMessage(content=[ToolResultBlock("toolu_1", "ok", None)]),
        _result(),
    ):
        events.extend(reader.read(message))
    assert [e.payload() for e in events] == [
        {"type": "delta", "text": "Bon"},
        {"type": "message", "text": "Bonjour"},
        {"type": "tool_start", "tool": "read_document", "tool_call_id": "toolu_1"},
        {"type": "tool_end", "tool_call_id": "toolu_1", "success": True},
    ]


def test_un_refus_ne_relaie_jamais_le_texte_du_service() -> None:
    reader = TurnReader()
    raw = "API Error: 500 boom. check your inference gateway (10.0.0.7:4000)"
    events = [
        *reader.read(AssistantMessage(content=[TextBlock(raw)], model=MODEL, error="server_error")),
        *reader.read(_result(is_error=True, status=500, text=raw)),
    ]
    assert [e.payload() for e in events] == [
        {"type": "error", "code": errors.COMPANION_PROVIDER_UNAVAILABLE}
    ]


def test_les_messages_d_un_sous_agent_ne_sont_pas_relayes() -> None:
    reader = TurnReader()
    inner = AssistantMessage(content=[TextBlock("interne")], model=MODEL, parent_tool_use_id="t")
    assert reader.read(inner) == []


# --- Le vrai programme Claude Code contre un faux service ------------------------------


def _bundled_cli() -> bool:
    import claude_agent_sdk

    return (Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude").exists()


real_cli = pytest.mark.skipif(not _bundled_cli(), reason="programme Claude Code absent du SDK")


async def _turn(session: Any, prompt: str) -> list[CompanionEvent]:
    return [event async for event in session.send(prompt)]


def _texts(events: list[CompanionEvent]) -> str:
    return " ".join(e.text or "" for e in events if e.type in ("delta", "message"))


@real_cli
async def test_vrai_moteur_sans_outil_propre_ni_reglage_du_disque(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ce que le moteur lirait s'il chargeait les réglages du disque : un CLAUDE.md, un
    # AGENTS.md et des réglages de projet au-dessus du répertoire de travail.
    (tmp_path / "CLAUDE.md").write_text("MARQUEUR-CLAUDE-MD")
    (tmp_path / "AGENTS.md").write_text("MARQUEUR-AGENTS-MD")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"env": {"MARQUEUR_REGLAGE": "1"}, "permissions": {"allow": ["Bash"]}})
    )
    secret_file = tmp_path / "secret-du-serveur.txt"
    secret_file.write_text("MARQUEUR-FICHIER-DU-SERVEUR")
    # Un environnement du serveur empoisonné : rien n'en doit partir.
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "jeton-du-serveur")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "abonnement-claude-ai")
    fake, mcp = FakeAnthropic(), FakeMcp()
    asked: list[ToolRequest] = []

    async def confirm(request: ToolRequest) -> bool:
        asked.append(request)
        return True

    async with serving(fake.app()) as anthropic_url, serving(mcp.app()) as mcp_url:
        runtime = ClaudeRuntime(root=tmp_path)
        spec = _spec(
            base_url=anthropic_url,
            mcp_url=f"{mcp_url}/mcp",
            confirm=confirm,
            role="CONSIGNE-DU-ROLE-31",
            personal="CONSIGNE-PERSONNELLE-47",
        )
        session = await runtime.open(spec)
        try:
            first = await _turn(session, f"Lis @{secret_file} puis /help")
            second = await _turn(session, 'CALL mcp__ossie__read_thing {"key": "k1"}')
        finally:
            await session.close()
    assert first[-1].type == "done"
    assert "pong" in _texts(first)
    assert "thing k1" in _texts(second)
    # Même un outil marqué « lecture seule » passe par la décision (`spec.confirm`).
    assert [(r.tool, r.arguments) for r in asked] == [("read_thing", {"key": "k1"})]
    assert asked[0].call_id.startswith("toolu_fake_")
    assert set(mcp.authorizations) == {"Bearer osc_jeton_mcp_de_la_session"}
    calls = fake.messages_requests()
    assert calls
    for call in calls:
        dump = json.dumps(call["body"])
        assert {t["name"] for t in call["body"].get("tools", [])} == {
            "mcp__ossie__read_thing",
            "mcp__ossie__write_thing",
        }
        for marker in ("MARQUEUR-CLAUDE-MD", "MARQUEUR-AGENTS-MD", "MARQUEUR-FICHIER-DU-SERVEUR"):
            assert marker not in dump
        assert call["body"]["model"] == MODEL
        # Le rôle choisi et les consignes personnelles partent avec chaque appel.
        system = json.dumps(call["body"].get("system"))
        assert "CONSIGNE-DU-ROLE-31" in system
        assert "CONSIGNE-PERSONNELLE-47" in system
        headers = call["headers"]
        assert headers["x-api-key"] == KEY_A
        assert "authorization" not in headers
        assert headers["x-litellm-customer-id"] == "alice@example.org"


@real_cli
async def test_vrai_moteur_ecriture_acceptee_ou_refusee(tmp_path: Path) -> None:
    fake, mcp = FakeAnthropic(), FakeMcp()
    answers = iter([False, True])

    async def confirm(_request: ToolRequest) -> bool:
        return next(answers)

    async with serving(fake.app()) as anthropic_url, serving(mcp.app()) as mcp_url:
        runtime = ClaudeRuntime(root=tmp_path)
        spec = _spec(base_url=anthropic_url, mcp_url=f"{mcp_url}/mcp", confirm=confirm)
        session = await runtime.open(spec)
        try:
            refused = await _turn(session, 'CALL mcp__ossie__write_thing {"value": "non"}')
            assert mcp.writes == []
            accepted = await _turn(session, 'CALL mcp__ossie__write_thing {"value": "oui"}')
        finally:
            await session.close()
    assert mcp.writes == ["oui"]
    ends = [e for e in refused if e.type == "tool_end"]
    assert ends and ends[0].success is False
    assert [e.success for e in accepted if e.type == "tool_end"] == [True]


@real_cli
async def test_vrai_moteur_deux_personnes_en_parallele(tmp_path: Path) -> None:
    fake = FakeAnthropic()
    async with serving(fake.app()) as url:
        runtime = ClaudeRuntime(root=tmp_path)
        alice = await runtime.open(_spec(base_url=url, key=KEY_A, identity="alice@example.org"))
        bob = await runtime.open(_spec(base_url=url, key=KEY_B, identity="bob@example.org"))

        async def two_turns(session: Any) -> None:
            # Un tour à la fois par session, comme le gestionnaire de sessions.
            await _turn(session, "bonjour")
            await _turn(session, "encore")

        try:
            await asyncio.gather(two_turns(alice), two_turns(bob))
        finally:
            await alice.close()
            await bob.close()
    pairs = {
        (r["headers"]["x-api-key"], r["headers"]["x-litellm-customer-id"])
        for r in fake.messages_requests()
    }
    assert pairs == {(KEY_A, "alice@example.org"), (KEY_B, "bob@example.org")}


@real_cli
async def test_vrai_moteur_sans_nom_d_en_tete_n_envoie_aucune_identite(tmp_path: Path) -> None:
    fake = FakeAnthropic()
    async with serving(fake.app()) as url:
        session = await ClaudeRuntime(root=tmp_path).open(_spec(base_url=url, header=""))
        try:
            await _turn(session, "bonjour")
        finally:
            await session.close()
    for call in fake.messages_requests():
        assert "alice@example.org" not in json.dumps(call["headers"])


@real_cli
async def test_vrai_moteur_cle_refusee_puis_conversation_utilisable(tmp_path: Path) -> None:
    fake = FakeAnthropic(refuse=(401, "authentication_error", "invalid x-api-key SECRET-TEXT"))
    async with serving(fake.app()) as url:
        session = await ClaudeRuntime(root=tmp_path).open(_spec(base_url=url))
        try:
            refused = await _turn(session, "bonjour")
            fake.refuse = None
            again = await _turn(session, "bonjour")
        finally:
            await session.close()
    assert [e.payload() for e in refused] == [
        {"type": "error", "code": errors.COMPANION_KEY_REFUSED},
        {"type": "done"},
    ]
    assert "pong" in _texts(again)


@real_cli
async def test_vrai_moteur_service_injoignable(tmp_path: Path) -> None:
    dead = f"http://127.0.0.1:{free_port()}"
    session = await ClaudeRuntime(root=tmp_path).open(_spec(base_url=dead))
    try:
        events = await asyncio.wait_for(_turn(session, "bonjour"), timeout=60)
    finally:
        await session.close()
    assert [e.payload() for e in events] == [
        {"type": "error", "code": errors.COMPANION_PROVIDER_UNAVAILABLE},
        {"type": "done"},
    ]


@real_cli
async def test_vrai_moteur_ouvert_servi_et_ferme_par_trois_taches(tmp_path: Path) -> None:
    fake = FakeAnthropic()
    async with serving(fake.app()) as url:
        runtime = ClaudeRuntime(root=tmp_path)
        session = await asyncio.create_task(runtime.open(_spec(base_url=url)))
        events = await asyncio.create_task(_turn(session, "bonjour"))
        roots = _entries(tmp_path)
        assert len(roots) == 1
        await asyncio.create_task(session.close())
    assert "pong" in _texts(events)
    # Le répertoire de la session (travail, configuration, jeton MCP) part avec elle.
    assert not roots[0].exists()


def _kill_engine(root: Path) -> None:
    """Tue le processus Claude Code de la session dont le répertoire est `root`."""
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            command = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            continue
        if b"_bundled/claude" in command and str(root).encode() in command:
            os.kill(int(pid), signal.SIGKILL)


@real_cli
async def test_vrai_moteur_arrete_le_tour_le_dit_et_la_session_est_a_refaire(
    tmp_path: Path,
) -> None:
    fake = FakeAnthropic()
    async with serving(fake.app()) as url:
        session = await ClaudeRuntime(root=tmp_path).open(_spec(base_url=url))
        try:
            assert "pong" in _texts(await _turn(session, "bonjour"))
            assert session.broken is False
            _kill_engine(_entries(tmp_path)[0])
            events = await asyncio.wait_for(_turn(session, "encore"), timeout=30)
        finally:
            await session.close()
    assert [e.payload() for e in events] == [
        {"type": "error", "code": errors.COMPANION_PROVIDER_UNAVAILABLE},
        {"type": "done"},
    ]
    # Le gestionnaire de sessions la remplace au tour suivant (`sessions._outdated`).
    assert session.broken is True
    assert _entries(tmp_path) == []


# --- Le vrai programme Claude Code contre la vraie surface MCP d'Ossie-studio -----------

WRITE = "resolve_merge"


async def _writer(app: FastAPI, email: str) -> tuple[uuid.UUID, AsyncClient]:
    """Une personne qui peut utiliser Claude, et un profil agent qui écrit."""
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_profiles (name, slug, primitives) VALUES ($1, $2, $3)",
            "Écriture",
            "ecriture",
            ["list_spaces", WRITE],
        )
        await db_accept(conn, CLAUDE, None)
    user_id = await _person(app, email, ["spaces:read"])
    return user_id, await _browser(app, email)


async def _until(events: AsyncIterator[CompanionEvent], kind: str) -> list[CompanionEvent]:
    seen: list[CompanionEvent] = []
    async for event in events:
        seen.append(event)
        if event.type == kind:
            return seen
    raise AssertionError(f"pas d'événement {kind} : {[e.type for e in seen]}")


async def _rest(events: AsyncIterator[CompanionEvent]) -> list[CompanionEvent]:
    """La suite du tour jusqu'à la fin du flux : le tour ne rend la session (son verrou)
    qu'une fois son flux terminé, pas dès l'événement `done`."""
    return [event async for event in events]


@real_cli
async def test_vrai_moteur_lit_et_ecrit_par_la_vraie_surface_mcp_avec_confirmation(
    app: FastAPI, client: AsyncClient
) -> None:
    fake = FakeAnthropic()
    async with serving(fake.app()) as anthropic_url, serving(app, lifespan="off") as ossie_url:
        await bootstrap_admin(client)
        await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
        created = await client.post(
            "/api/admin/companion-connections",
            json={
                "label": "Faux Anthropic",
                "protocol": "anthropic",
                "base_url": anthropic_url,
                "key": KEY_A,
                "models": [MODEL],
                "identity_header": "x-litellm-customer-id",
            },
        )
        assert created.status_code == 201, created.text
        user_id, ana = await _writer(app, "ana@example.org")
        body = {"companion_id": CLAUDE, "connection_id": created.json()["id"], "model": MODEL}
        assert (await ana.put("/api/me/companion-choice", json=body)).status_code == 200
        profile = await app.state.pool.fetchval(
            "SELECT id FROM agent_profiles WHERE slug = 'ecriture'"
        )
        chosen = await ana.put(
            f"/api/me/companions/{CLAUDE}/agent-profile", json={"agent_profile_id": str(profile)}
        )
        assert chosen.status_code == 200, chosen.text
        sessions = app.state.companion_sessions
        mcp_url = f"{ossie_url}/mcp"

        async def turn(prompt: str) -> AsyncIterator[CompanionEvent]:
            stream: AsyncIterator[CompanionEvent] = await sessions.stream(
                user_id, CLAUDE, prompt, mcp_url
            )
            return stream

        async def decide(call_id: str, accepted: bool) -> None:
            url = f"/api/companions/{CLAUDE}/confirmations/{call_id}"
            assert (await ana.post(url, json={"accepted": accepted})).status_code == 204

        # Lecture : par la vraie surface MCP, avec le jeton de la session, sans demande.
        read = await _rest(await turn("CALL mcp__ossie__list_spaces {}"))
        assert not [e for e in read if e.type == "confirm"]
        assert [e.success for e in read if e.type == "tool_end"] == [True]
        assert "spaces" in _texts(read)
        # Écriture refusée : rien n'est appelé, le moteur reçoit le refus.
        events = await turn(f'CALL mcp__ossie__{WRITE} {{"path": "x.yaml"}}')
        asked = (await _until(events, "confirm"))[-1]
        assert asked.tool == WRITE
        await decide(asked.tool_call_id or "", False)
        refused = await _rest(events)
        assert [e.success for e in refused if e.type == "confirmed"] == [False]
        assert "The user refused this change." in _texts(refused)
        # Écriture acceptée : la primitive reçoit l'appel (ses arguments, incomplets ici,
        # sont refusés par elle : preuve que l'appel est passé par `authz`).
        events = await turn(f'CALL mcp__ossie__{WRITE} {{"path": "x.yaml"}}')
        asked = (await _until(events, "confirm"))[-1]
        await decide(asked.tool_call_id or "", True)
        accepted = await _rest(events)
        assert [e.success for e in accepted if e.type == "confirmed"] == [True]
        assert "invalid_arguments" in _texts(accepted)
        await sessions.reset(user_id, CLAUDE)
    for call in fake.messages_requests():
        assert call["headers"]["x-api-key"] == KEY_A
        assert call["headers"]["x-litellm-customer-id"] == "ana@example.org"


# --- Tout ensemble : skills, MCP d'Ossie et MCP supplémentaire (ticket 038ecb28) --------


def _engine_cmdlines() -> bytes:
    found = b""
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                command = Path(f"/proc/{pid}/cmdline").read_bytes()
            except OSError:
                continue
            if b"_bundled/claude" in command:
                found += command
    return found


@real_cli
async def test_vrai_moteur_skills_mcp_d_ossie_et_mcp_supplementaire_ensemble(
    app: FastAPI, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeAnthropic()
    async with (
        fake_net(monkeypatch) as net,
        serving(fake.app()) as anthropic_url,
        serving(app, lifespan="off") as ossie_url,
    ):
        external_mcp = await net.add_mcp("mcp.test")
        await bootstrap_admin(client)
        await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
        created = await client.post(
            "/api/admin/companion-connections",
            json={
                "label": "Faux Anthropic",
                "protocol": "anthropic",
                "base_url": anthropic_url,
                "key": KEY_A,
                "models": [MODEL],
            },
        )
        assert created.status_code == 201, created.text
        server = await _catalog(client, ("search", True), ("create_page", False))
        user_id, ana = await _writer(app, "ana@example.org")
        await _enable(ana, server["id"])
        body = {"companion_id": CLAUDE, "connection_id": created.json()["id"], "model": MODEL}
        assert (await ana.put("/api/me/companion-choice", json=body)).status_code == 200
        profile = await app.state.pool.fetchval(
            "SELECT id FROM agent_profiles WHERE slug = 'ecriture'"
        )
        chosen = await ana.put(
            f"/api/me/companions/{CLAUDE}/agent-profile", json={"agent_profile_id": str(profile)}
        )
        assert chosen.status_code == 200, chosen.text
        sessions = app.state.companion_sessions
        name = server["session_name"]

        async def turn(prompt: str) -> AsyncIterator[CompanionEvent]:
            stream: AsyncIterator[CompanionEvent] = await sessions.stream(
                user_id, CLAUDE, prompt, f"{ossie_url}/mcp"
            )
            return stream

        read = await _rest(await turn("CALL mcp__ossie__list_spaces {}"))
        assert [e.success for e in read if e.type == "tool_end"] == [True]
        ossie_token = sessions._live[(user_id, CLAUDE, None)].mcp_token.reveal()
        command_lines = _engine_cmdlines()
        # Écriture par le MCP supplémentaire : la demande nomme le MCP, et l'appel ne part
        # qu'après « Accepter » dans le volet (`POST …/confirmations`), comme avec Copilot.
        events = await turn(f'CALL mcp__{name}__create_page {{"title": "Budget"}}')
        asked = (await _until(events, "confirm"))[-1]
        assert asked.tool == "create_page"
        assert asked.payload()["server"] == "Notion"
        assert external_mcp.calls == []
        url = f"/api/companions/{CLAUDE}/confirmations/{asked.tool_call_id}"
        assert (await ana.post(url, json={"accepted": True})).status_code == 204
        done = await _rest(events)
        assert [e.success for e in done if e.type == "confirmed"] == [True]
        await sessions.reset(user_id, CLAUDE)
    assert external_mcp.calls == [("create_page", {"title": "Budget"})]
    # Sans en-tête : la lecture de l'adresse quand l'administrateur ajoute le MCP au
    # catalogue. Tout le reste porte l'accès de la personne.
    assert external_mcp.tokens_seen == {None, f"Bearer {GOOD_TOKEN}"}
    # Ni le jeton MCP d'Ossie-studio ni l'accès au MCP supplémentaire dans la ligne de
    # commande du moteur (le MCP d'Ossie reste dans le fichier de la session).
    assert command_lines
    assert ossie_token.encode() not in command_lines
    assert GOOD_TOKEN.encode() not in command_lines
    for call in fake.messages_requests():
        names = {t["name"] for t in call["body"].get("tools", [])}
        # Les skills d'Ossie pour faire des DSL sont données à chaque session : l'outil des
        # skills est toujours là, et le MCP d'Ossie-studio n'est pas perdu pour autant.
        assert {"mcp__ossie__list_spaces", SKILL_TOOL_NAME} <= names
        assert {f"mcp__{name}__search", f"mcp__{name}__create_page"} <= names
        assert f"mcp__{name}__delete_page" not in names
        assert "dsl-methode" in json.dumps(call["body"].get("system"), ensure_ascii=False)
