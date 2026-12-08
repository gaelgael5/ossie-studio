"""Skills d'une session Copilot (ticket e79a0079) : ce que `SessionSpec.skills` devient
pour le Copilot SDK.

Le SDK charge des skills depuis des répertoires (`skills.directories`) : chaque skill y
est un sous-répertoire à son nom, qui contient un fichier `SKILL.md` — un en-tête YAML
(`name`, `description`), puis les instructions. Ce module écrit les skills d'une session
dans un répertoire **propre à cette session**, créé à son ouverture et supprimé à sa
fermeture (`CopilotRuntime.open`, `CopilotSession.close`) : deux sessions ne partagent
jamais un répertoire, donc jamais une skill.

Ce que la session reçoit, et rien d'autre :

- `skills.enabled` : en mode `empty` le SDK laisse les skills éteintes ; elles sont
  allumées pour une session qui en reçoit au moins une — toujours depuis le 08/12/2026, car
  les skills d'Ossie pour faire des DSL (`dsl_skills.py`) sont données à chaque session ;
- `skills.directories` : le seul répertoire de la session. Ces racines explicites se
  chargent sans découverte de configuration (`enable_config_discovery` reste à False) :
  aucune skill du poste (projet, dossier personnel) n'est cherchée ;
- `skills.included_builtin_skills` vide : aucune skill livrée avec le moteur ;
- l'outil intégré `skill`, par lequel le modèle charge une skill à la demande. Il ne
  rend que le texte d'une skill de la session ; le SDK le range parmi ses outils
  « isolés » (`BUILTIN_TOOLS_ISOLATED`). Les outils de la surface MCP restent filtrés
  comme avant, et chaque appel passe toujours par `permission_handler`.

Garde-fous :

- le nom du répertoire est le nom de la skill, revalidé ici (minuscules, chiffres,
  tirets simples) : rien de saisi ne devient un chemin ;
- l'en-tête du `SKILL.md` est écrit ici, champ par champ, chacun sur une seule ligne : un
  nom ou une description ne peut pas y ajouter un champ (`allowed-tools`…). Les
  instructions viennent après l'en-tête : elles ne peuvent pas le rouvrir ;
- un seul fichier par skill : ni script, ni modèle, ni autre champ d'en-tête.

Ce que le moteur en fait est au journal : les skills qu'il dit avoir chargées
(`companion_skills_loaded`, un avertissement s'il en charge une qui n'est pas de la
session, ou s'il en manque une) et chaque skill que le modèle utilise
(`companion_skill_used`). Seuls des noms y sont, jamais le texte d'une skill.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import structlog
from copilot import ToolSet
from copilot.session_events import SessionSkillsLoadedData, SkillInvokedData

from ossie_studio.companions.runtime import SessionSkill
from ossie_studio.companions.skills import valid_name

log = structlog.get_logger(__name__)

SKILL_FILE = "SKILL.md"
# L'outil intégré du moteur qui charge une skill de la session à la demande du modèle.
SKILL_TOOL = "skill"
# Noms écrits au plus dans une ligne du journal.
_LOGGED = 50

# Échappements d'un scalaire YAML entre guillemets doubles.
_ESCAPES = {
    '"': '\\"',
    "\\": "\\\\",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
    "\x85": "\\N",
    "\N{LINE SEPARATOR}": "\\L",
    "\N{PARAGRAPH SEPARATOR}": "\\P",
    "\N{ZERO WIDTH NO-BREAK SPACE}": "\\uFEFF",
}


def yaml_string(text: str) -> str:
    """`text` en scalaire YAML entre guillemets doubles, **sur une seule ligne** : aucun
    caractère de `text` ne peut fermer le scalaire ni commencer une autre ligne de
    l'en-tête. Tout caractère non imprimable au sens de YAML est échappé."""
    out = ['"']
    for char in text:
        code = ord(char)
        if char in _ESCAPES:
            out.append(_ESCAPES[char])
        elif code < 0x20 or 0x7F <= code <= 0x9F:
            out.append(f"\\x{code:02X}")
        elif 0xD800 <= code <= 0xDFFF or code in (0xFFFE, 0xFFFF):
            out.append(f"\\u{code:04X}")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def skill_markdown(skill: SessionSkill) -> str:
    """Le fichier `SKILL.md` d'une skill : l'en-tête (nom et description, rien d'autre),
    puis les instructions."""
    return (
        "---\n"
        f"name: {yaml_string(skill.name)}\n"
        f"description: {yaml_string(skill.description)}\n"
        "---\n\n"
        f"{skill.instructions}\n"
    )


def _usable(skills: Sequence[SessionSkill]) -> list[SessionSkill]:
    """Les skills à écrire : nom recevable, une seule par nom. La base garantit déjà les
    deux (contrainte sur le nom, unicité des skills publiques) ; une skill qui y
    échapperait est laissée de côté plutôt que d'empêcher la session de s'ouvrir."""
    by_name: dict[str, SessionSkill] = {}
    for skill in skills:
        if valid_name(skill.name):
            by_name.setdefault(skill.name, skill)
    if len(by_name) != len(skills):
        log.warning("companion_skills_skipped", count=len(skills) - len(by_name))
    return list(by_name.values())


class SkillsFolder:
    """Le répertoire des skills d'une session Copilot. Sans skill : aucun répertoire, et
    les options de la session restent celles d'une session sans skill."""

    def __init__(self) -> None:
        self.path: Path | None = None
        self._names: frozenset[str] = frozenset()

    def write(self, skills: Sequence[SessionSkill]) -> None:
        """Crée le répertoire de la session et y écrit une skill par sous-répertoire.
        Si l'écriture échoue en route, `remove` nettoie ce qui a été créé."""
        usable = _usable(skills)
        if not usable:
            return
        # Répertoire temporaire à lui (droits 0700), hors du répertoire du moteur : le
        # dossier `skills` de celui-ci serait commun à toutes les sessions.
        root = Path(tempfile.mkdtemp(prefix="ossie-skills-"))
        self.path = root
        self._names = frozenset(skill.name for skill in usable)
        for skill in usable:
            directory = root / skill.name
            directory.mkdir()
            (directory / SKILL_FILE).write_text(skill_markdown(skill), encoding="utf-8")
        log.info("companion_skills_written", skills=sorted(self._names))

    def options(self, base: dict[str, Any]) -> dict[str, Any]:
        """Les options d'ouverture de la session, avec ses skills ; sans skill : `base`."""
        if self.path is None:
            return base
        tools = [*base["tools"]["available_tools"], *ToolSet().add_builtin(SKILL_TOOL)]
        return {
            **base,
            "tools": {**base["tools"], "available_tools": tools},
            "skills": {
                "enabled": True,
                "directories": [str(self.path)],
                "included_builtin_skills": [],
            },
            # Branché avant l'ouverture : le moteur annonce ses skills en ouvrant la session.
            "events": {**base["events"], "on_event": self.observe},
        }

    def observe(self, event: Any) -> None:
        """Écrit au journal ce que le moteur fait des skills de la session : celles qu'il
        dit avoir chargées, puis chacune de celles que le modèle utilise."""
        data = getattr(event, "data", None)
        if isinstance(data, SessionSkillsLoadedData):
            loaded = sorted({skill.name for skill in data.skills if skill.enabled})
            unexpected = [name for name in loaded if name not in self._names]
            missing = sorted(self._names.difference(loaded))
            if unexpected or missing or data.errors:
                # Une skill que la personne n'a pas cochée, ou une skill cochée que le
                # moteur n'a pas lue : la session ne porte pas ce qu'elle devrait.
                log.warning(
                    "companion_skills_loaded",
                    skills=loaded[:_LOGGED],
                    unexpected=unexpected[:_LOGGED],
                    missing=missing[:_LOGGED],
                    errors=len(data.errors or []),
                )
            else:
                log.info("companion_skills_loaded", skills=loaded[:_LOGGED])
        elif isinstance(data, SkillInvokedData):
            log.info("companion_skill_used", skill=data.name, known=data.name in self._names)

    def remove(self) -> None:
        """Supprime le répertoire de la session, s'il existe ; sans effet la fois suivante."""
        path, self.path = self.path, None
        if path is not None:
            shutil.rmtree(path, ignore_errors=True)
