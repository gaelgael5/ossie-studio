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
from copilot.rpc import PermissionDecisionReject
from copilot.tools import ToolInvocation
from mcp.types import CallToolResult, TextContent

from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.claude_mcp import McpRelay
from ossie_studio.companions.copilot import MCP_SERVER, session_options
from ossie_studio.companions.copilot_skills import SkillsFolder
from ossie_studio.companions.runtime import (
    ExternalMcp,
    ExternalToolRequest,
    SessionSkill,
    SessionSpec,
    ToolDefinition,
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
        definitions=(
            ToolDefinition("create_page", "Crée une page"),
            ToolDefinition("search", "Cherche des pages"),
        ),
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
    # MCP : celui d'Ossie-studio, inchangé ; le MCP supplémentaire, ses seuls outils permis,
    # comme outils de l'hôte (ticket 8ef749fc).
    assert set(value["mcp"]["servers"]) == {MCP_SERVER}
    assert value["mcp"]["servers"][MCP_SERVER]["tools"] == ["*"]
    hosted = [tool.name for tool in value["tools"]["definitions"]]
    assert hosted == [f"{EXTERNAL}-create_page", f"{EXTERNAL}-search"]
    # Skills : le répertoire de la session, et rien du moteur ni du poste.
    assert value["skills"]["enabled"] is True
    assert len(value["skills"]["directories"]) == 1
    assert value["skills"]["included_builtin_skills"] == []
    assert value["enable_config_discovery"] is False
    # L'outil intégré `skill` s'ajoute aux autres outils, il ne les remplace pas.
    assert value["tools"]["available_tools"] == [
        "mcp:*",
        f"custom:{EXTERNAL}-create_page",
        f"custom:{EXTERNAL}-search",
        "builtin:skill",
    ]
    # Le paragraphe des MCP supplémentaires est toujours dans les consignes.
    assert EXTERNAL in value["system_message"]["content"]
    assert callable(value["events"]["on_event"])


def _request(server: str, tool: str, kind: str = "mcp") -> SimpleNamespace:
    return SimpleNamespace(
        kind=kind, server_name=server, tool_name=f"{server}-{tool}", args={}, tool_call_id="c1"
    )


async def test_les_skills_ne_changent_rien_au_controle_des_appels(
    options: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: list[str] = []

    async def call(_relay: Any, tool: str, _arguments: Any) -> CallToolResult:
        called.append(tool)
        return CallToolResult(content=[TextContent(type="text", text="ok")])

    monkeypatch.setattr(McpRelay, "call", call)
    on_request = options.value["permissions"]["on_request"]
    # Un outil du MCP supplémentaire décide dans son propre `handler`, par le décideur de
    # la session ; demandé comme outil MCP du moteur, il est refusé sans rien demander.
    (create,) = [
        t for t in options.value["tools"]["definitions"] if t.name.endswith("-create_page")
    ]
    invocation = ToolInvocation(tool_call_id="c1", tool_name=create.name, arguments={})
    assert (await create.handler(invocation)).text_result_for_llm == "ok"
    assert options.asked == [ExternalToolRequest("create_page", {}, "c1", server=EXTERNAL)]
    assert called == ["create_page"]
    for request in (_request(EXTERNAL, "create_page"), _request("x99999999", "search")):
        refused = await on_request(request, None)
        assert isinstance(refused, PermissionDecisionReject)
    assert len(options.asked) == 1


async def test_l_outil_skill_ne_passe_pas_par_la_porte_des_mcp(options: Any) -> None:
    """Avoir des skills n'ouvre aucun outil : une demande qui n'est pas celle d'un outil
    d'un MCP de la session est refusée, comme avant."""
    on_request = options.value["permissions"]["on_request"]
    for kind in ("shell", "write", "read", "url", "custom-tool"):
        decision = await on_request(_request(EXTERNAL, "search", kind=kind), None)
        assert isinstance(decision, PermissionDecisionReject), kind
    assert options.asked == []
