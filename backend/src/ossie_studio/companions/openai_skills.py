"""Les skills d'une session « OpenAI et compatibles » (ticket a9f3cfea, décision 5).

Le SDK n'a pas de mécanisme de skills. Ossie donne au modèle, dans ses consignes, la liste des
skills de la session (nom et description), et un outil à lui, `load_skill`, qui rend le texte
d'une de ces skills à partir de son nom. Mêmes garde-fous qu'avec Copilot
(`copilot_skills.py`) : seules les skills de la session (cochées, et celles livrées par
Ossie), noms revalidés, journal des skills utilisées (noms seulement, jamais leur texte).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import structlog
from agents import FunctionTool
from agents.tool_context import ToolContext

from ossie_studio.companions.openai_tools import tool_arguments
from ossie_studio.companions.runtime import SessionSkill, SessionSpec
from ossie_studio.companions.skills import valid_name

log = structlog.get_logger(__name__)

SKILL_TOOL = "load_skill"
UNKNOWN_SKILL = "Unknown skill: only the skills listed in your instructions exist."


def _usable_skills(skills: Sequence[SessionSkill]) -> dict[str, SessionSkill]:
    """Nom revalidé, une skill par nom, la première l'emporte : le même tri que pour
    Copilot (`copilot_skills._usable`), pour que les deux moteurs reçoivent les mêmes."""
    by_name: dict[str, SessionSkill] = {}
    for skill in skills:
        if valid_name(skill.name):
            by_name.setdefault(skill.name, skill)
    if len(by_name) != len(skills):
        log.warning("companion_skills_skipped", count=len(skills) - len(by_name))
    return by_name


def _one_line(text: str) -> str:
    return " ".join(text.split())


def skills_tool(spec: SessionSpec) -> tuple[FunctionTool | None, str]:
    """L'outil des skills de la session et la section de consignes qui les annonce (nom et
    description) ; sans skill : ni l'un ni l'autre. Le texte d'une skill ne part qu'à la
    demande du modèle, et seulement s'il est l'une de celles-ci : aucune skill ne vient
    d'ailleurs que de la session (ni du disque, ni d'un nom inventé)."""
    by_name = _usable_skills((*spec.builtin_skills, *spec.skills))
    if not by_name:
        return None, ""

    async def load(_context: ToolContext[Any], input_json: str) -> str:
        name = tool_arguments(input_json).get("name")
        skill = by_name.get(name) if isinstance(name, str) else None
        if skill is None:
            # Un nom recevable est noté ; un texte quelconque du modèle ne l'est pas.
            shown = name if isinstance(name, str) and valid_name(name) else "<invalid>"
            log.warning("companion_skill_refused", skill=shown)
            return UNKNOWN_SKILL
        log.info("companion_skill_used", skill=skill.name, known=True)
        return skill.instructions

    tool = FunctionTool(
        name=SKILL_TOOL,
        description=(
            "Returns the full instructions of one of the skills listed in your instructions, "
            "by its exact name."
        ),
        params_json_schema={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "The skill name."}},
            "required": ["name"],
            "additionalProperties": False,
        },
        on_invoke_tool=load,
        strict_json_schema=False,
    )
    lines = [
        "Skills of this session: each one holds instructions for a kind of task. To use one, "
        f"call the tool '{SKILL_TOOL}' with its name, then follow what it returns. Only these "
        "skills exist:",
        *(f"- {name}: {_one_line(skill.description)}" for name, skill in by_name.items()),
    ]
    log.info("companion_skills_written", skills=sorted(by_name))
    return tool, "\n".join(lines)
