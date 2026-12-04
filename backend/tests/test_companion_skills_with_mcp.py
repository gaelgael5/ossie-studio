"""Une session qui a **à la fois** des skills (ticket e79a0079) et des MCP supplémentaires
(ticket e1c4c9ae) : les deux tickets complètent les mêmes options du moteur, chacun de son
côté. Ces tests vérifient que l'un n'efface pas ce que l'autre a posé.

Sans moteur : seules les options données au SDK sont lues.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from copilot.rpc import PermissionDecisionApproveOnce, PermissionDecisionReject

from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.copilot import MCP_SERVER, session_options
from ossie_studio.companions.copilot_skills import SkillsFolder
from ossie_studio.companions.runtime import (
    ExternalMcp,
    ExternalToolRequest,
    SessionSkill,
    SessionSpec,
    ToolRequest,
)
from ossie_studio.crypto import SecretValue

EXTERNAL = "x1a2b3c4d"
SKILL = SessionSkill("reponse-ok", "À utiliser pour toute salutation", "Réponds OK.")


def _external() -> ExternalMcp:
    return ExternalMcp(
        name=EXTERNAL,
        label="Wiki de l'équipe",
        url="https://mcp.example.org/mcp",
        tools=frozenset({"search", "create_page"}),
        read_only=frozenset({"search"}),
        token=SecretValue("jeton-de-la-personne"),
    )


def _spec(asked: list[ToolRequest]) -> SessionSpec:
    async def confirm(request: ToolRequest) -> bool:
        asked.append(request)
        return True

    return SessionSpec(
        uuid.uuid4(),
        GITHUB_COPILOT,
        SecretValue("gho_bon"),
        "https://ossie.example/mcp",
        SecretValue("jeton-ossie"),
        confirm=confirm,
        skills=(SKILL,),
        extra_mcp=(_external(),),
    )


@pytest.fixture
def options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Les options d'ouverture telles que `CopilotRuntime.open` les assemble."""
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    asked: list[ToolRequest] = []
    folder = SkillsFolder()
    spec = _spec(asked)
    folder.write(spec.skills)
    try:
        yield SimpleNamespace(value=folder.options(session_options(spec)), asked=asked)
    finally:
        folder.remove()


def test_la_session_porte_ses_skills_et_ses_mcp(options: Any) -> None:
    value = options.value
    # MCP : celui d'Ossie-studio, inchangé, et le MCP supplémentaire avec ses seuls outils.
    assert set(value["mcp"]["servers"]) == {MCP_SERVER, EXTERNAL}
    assert value["mcp"]["servers"][MCP_SERVER]["tools"] == ["*"]
    assert value["mcp"]["servers"][EXTERNAL]["tools"] == ["create_page", "search"]
    # Skills : le répertoire de la session, et rien du moteur ni du poste.
    assert value["skills"]["enabled"] is True
    assert len(value["skills"]["directories"]) == 1
    assert value["skills"]["included_builtin_skills"] == []
    assert value["enable_config_discovery"] is False
    # L'outil intégré `skill` s'ajoute aux outils des MCP, il ne les remplace pas.
    assert value["tools"]["available_tools"] == ["mcp:*", "builtin:skill"]
    # Le paragraphe des MCP supplémentaires est toujours dans les consignes.
    assert EXTERNAL in value["system_message"]["content"]
    assert callable(value["events"]["on_event"])
    assert callable(value["mcp"]["on_auth_request"])


def _request(server: str, tool: str, kind: str = "mcp") -> SimpleNamespace:
    return SimpleNamespace(
        kind=kind, server_name=server, tool_name=f"{server}-{tool}", args={}, tool_call_id="c1"
    )


async def test_les_skills_ne_changent_rien_au_controle_des_appels(options: Any) -> None:
    on_request = options.value["permissions"]["on_request"]
    # Outil coché du MCP supplémentaire : la décision revient au décideur de la session.
    accepted = await on_request(_request(EXTERNAL, "create_page"), None)
    assert isinstance(accepted, PermissionDecisionApproveOnce)
    assert isinstance(options.asked[-1], ExternalToolRequest)
    assert options.asked[-1].server == EXTERNAL
    # Outil non coché : refusé sans rien demander.
    asked = len(options.asked)
    refused = await on_request(_request(EXTERNAL, "delete_everything"), None)
    assert isinstance(refused, PermissionDecisionReject)
    assert len(options.asked) == asked
    # Un serveur que la session ne connaît pas : refusé.
    unknown = await on_request(_request("x99999999", "search"), None)
    assert isinstance(unknown, PermissionDecisionReject)


async def test_l_outil_skill_ne_passe_pas_par_la_porte_des_mcp(options: Any) -> None:
    """Avoir des skills n'ouvre aucun outil : une demande qui n'est pas celle d'un outil
    d'un MCP de la session est refusée, comme avant."""
    on_request = options.value["permissions"]["on_request"]
    for kind in ("shell", "write", "read", "url", "custom-tool"):
        decision = await on_request(_request(EXTERNAL, "search", kind=kind), None)
        assert isinstance(decision, PermissionDecisionReject), kind
    assert options.asked == []
