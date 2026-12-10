"""Skills d'une session Claude (ticket 038ecb28) : les mêmes que Copilot reçoit — celles que
la personne a cochées et celles d'Ossie pour faire des DSL (`SessionSpec.skills`,
`builtin_skills`) — et aucune autre.

Divergence volontaire avec Copilot (`copilot_skills.py`), dont le moteur charge les skills
depuis un répertoire de la session : ici, **le moteur ne charge aucune skill lui-même**.
Constaté avec le vrai programme Claude Code (SDK 0.2.190) en lui donnant les skills dans un
répertoire de greffon propre à la session : un « @/chemin » dans le texte d'une skill lui
fait lire ce fichier du serveur et l'envoyer au modèle, sans aucun outil de lecture et
quels que soient les réglages (`verbatim_prompts` ne vaut que pour les messages). Le ticket
n'admet le chargement par le SDK que s'il ne lit rien d'autre du disque : il est écarté.

À la place, un outil en processus, `mcp__skills__use_skill`, rend le texte d'une skill de
la session à la demande du modèle — comme l'outil `skill` de Copilot. Le texte rendu par
un outil n'est jamais interprété par le moteur (ni « @chemin », ni commande « !`…` »),
constaté lui aussi. Conséquences :

- les consignes de la session donnent le nom et la description de chaque skill, jamais
  son texte ; le texte ne quitte la mémoire du serveur que dans la réponse de l'outil ;
- aucun fichier de skill n'est écrit. Le texte d'une skill utilisée entre, comme toute la
  conversation, dans la transcription que le moteur tient dans le dossier de réglages de
  la session (`SessionFolder.config`), supprimé avec elle quelle que soit la cause ;
- les skills du moteur restent coupées (`skills=[]`, `plugins=[]`, `setting_sources=[]`
  dans `claude_options.py`) : aucune skill du disque ni livrée avec Claude Code.

Ce qui n'est pas propre à Claude (la liste, la recherche par nom, le journal) pourrait
servir tel quel au moteur « OpenAI et compatibles », sous forme d'outil de fonction.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import structlog
from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server

# Mêmes règles que Copilot pour retenir une skill (nom revalidé, une seule par nom) : la
# fonction est réutilisée plutôt que recopiée (décision 2 du ticket).
from ossie_studio.companions.copilot_skills import _usable as usable_skills
from ossie_studio.companions.runtime import SessionSkill

log = structlog.get_logger(__name__)

# Nom du serveur en processus : ni « ossie » (la surface MCP d'Ossie-studio), ni un nom de
# MCP supplémentaire (toujours « x » + 8 chiffres hexadécimaux).
SKILLS_SERVER = "skills"
SKILL_TOOL = "use_skill"
SKILL_TOOL_NAME = f"mcp__{SKILLS_SERVER}__{SKILL_TOOL}"
# Noms écrits au plus dans une ligne du journal.
_LOGGED = 50

_UNKNOWN = "This skill is not available in this session."


def _error(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "is_error": True}


class SessionSkills:
    """Les skills d'une session, gardées en mémoire le temps de la session."""

    def __init__(self, skills: Sequence[SessionSkill]) -> None:
        self._by_name = {skill.name: skill for skill in usable_skills(skills)}
        if self._by_name:
            log.info("companion_skills_loaded", skills=sorted(self._by_name)[:_LOGGED])

    @property
    def names(self) -> frozenset[str]:
        return frozenset(self._by_name)

    def instructions(self) -> str:
        """Ce que le modèle sait des skills de la session ('' : aucune). Une description
        est un texte libre : citée en JSON, sur une seule ligne."""
        if not self._by_name:
            return ""
        lines = [
            "The user has skills in this session: packaged instructions for a kind of task. "
            f"When a request matches one, call the tool '{SKILL_TOOL_NAME}' with its name first, "
            "then follow the instructions it returns. Only these skills exist:",
            *(
                f"- {name}: {json.dumps(skill.description, ensure_ascii=False)}"
                for name, skill in sorted(self._by_name.items())
            ),
        ]
        return "\n".join(lines)

    async def use(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Le texte d'une skill de la session ; une erreur pour tout autre nom. L'usage est
        au journal, nom seulement (jamais le texte d'une skill)."""
        name = arguments.get("name")
        skill = self._by_name.get(name) if isinstance(name, str) else None
        log.info("companion_skill_used", skill=str(name)[:128], known=skill is not None)
        if skill is None:
            return _error(_UNKNOWN)
        return {"content": [{"type": "text", "text": skill.instructions}]}

    def servers(self) -> dict[str, McpSdkServerConfig]:
        """Le serveur en processus de l'outil, à ajouter aux serveurs MCP de la session ;
        sans skill : aucun, et les options de la session restent celles d'avant."""
        if not self._by_name:
            return {}
        schema = {
            "type": "object",
            "properties": {"name": {"type": "string", "enum": sorted(self._by_name)}},
            "required": ["name"],
            "additionalProperties": False,
        }
        tool = SdkMcpTool(
            name=SKILL_TOOL,
            description="Load the instructions of one of the user's skills, by its name.",
            input_schema=schema,
            handler=self.use,
        )
        return {SKILLS_SERVER: create_sdk_mcp_server(SKILLS_SERVER, tools=[tool])}
