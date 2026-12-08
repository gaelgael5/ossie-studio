"""Skills livrées par Ossie pour faire des DSL (Gael, 08/12/2026) : données à chaque
session, remplaçables par une skill publique ou cochée du même nom, et justes vis-à-vis de
la surface MCP (primitives, standards et types de documents cités existent)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import FastAPI

from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.dsl_skills import BUILTIN, builtin_skills
from ossie_studio.companions.runtime import SessionSkill
from ossie_studio.mcp_surface import catalog as standards_dir
from ossie_studio.mcp_surface.catalog import BY_ID
from ossie_studio.mcp_surface.document_types import DOCUMENT_TYPES
from ossie_studio.mcp_surface.write_guide import standards
from tests.test_companions import FakeRuntime, _accept, _events, _ready, _say

NAMES = [s.name for s in BUILTIN]


def test_les_skills_citent_des_noms_qui_existent() -> None:
    known_types = {d.name for d in DOCUMENT_TYPES}
    known_standards = set(standards())
    # Les codes de refus cités le sont tels que les standards les documentent.
    documented = "\n".join(
        (Path(standards_dir.__file__).parent / "standards" / f"{n}.md").read_text(encoding="utf-8")
        for n in known_standards
    )
    for skill in BUILTIN:
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", skill.name)
        text = skill.instructions
        # Toute primitive citée (`nom_d_outil`) est au catalogue.
        for name in re.findall(r"`([a-z]+(?:_[a-z]+)+)`", text):
            assert name in BY_ID or name in known_types or name in documented, (
                f"{skill.name} : {name}"
            )
        # Tout standard cité après describe_standard existe.
        for name in re.findall(r"`describe_standard ([a-z-]+)`", text):
            assert name in known_standards, f"{skill.name} : standard {name}"
        for name in re.findall(r"document_type `([a-z_]+)`", text):
            assert name in known_types, f"{skill.name} : type {name}"


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


async def test_chaque_session_recoit_les_skills_dsl(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    _events(await _say(ana, "bonjour"))
    spec = fake_runtime.sessions[0].spec
    assert [s.name for s in spec.builtin_skills] == NAMES
    # Les skills cochées restent à part : rien de coché, rien.
    assert spec.skills == ()


async def test_une_skill_publique_ou_cochee_du_meme_nom_prime(app: FastAPI) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO companion_skills (name, description, instructions, status) "
            "VALUES ('dsl-processus-bpmn', 'BPMN maison', 'Toujours des couloirs.', 'public')"
        )
        mine = SessionSkill("dsl-decision-dmn", "à moi", "Ma façon de faire du DMN.")
        found = await builtin_skills(conn, [mine])
    by_name = {s.name: s for s in found}
    assert by_name["dsl-processus-bpmn"].instructions == "Toujours des couloirs."
    # La skill cochée du même nom remplace celle d'Ossie : elle n'est pas en double.
    assert "dsl-decision-dmn" not in by_name
    assert by_name["dsl-methode"].instructions.startswith("Méthode")
