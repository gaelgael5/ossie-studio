"""Ce qu'une session Claude reçoit (ticket 9ab86ed6) : son répertoire, l'environnement de
SON sous-processus, ses options, et la décision avant chaque appel d'outil.

Le Claude Agent SDK lance le programme Claude Code comme sous-processus, **un par
session**. Tout ce qui est propre à la personne — clé, adresse, modèle, en-tête
d'identité, jeton MCP, consignes — passe par l'environnement et les fichiers de ce
sous-processus, jamais par l'environnement du processus du serveur ni par un réglage
global du SDK : deux personnes en même temps ont chacune leur processus, leur clé, leur
modèle et leur identité (décision 4 du ticket). L'option `env` du SDK s'ajoute à une copie
de `os.environ` passée au seul sous-processus : le serveur n'en est jamais modifié.

Claude Code arrive avec un terminal, des fichiers, le web, des réglages, des skills et des
MCP lus sur le disque. Tout est coupé ici (décision 3) : aucun outil intégré, aucune source
de réglages, aucune skill, aucun MCP hors de celui d'Ossie-studio, un répertoire de travail
vide. Le moteur ne voit que la surface MCP d'Ossie-studio et, depuis le ticket 038ecb28,
les serveurs en processus de la session (outil des skills cochées, relais des MCP
supplémentaires) ; chaque appel passe par la décision de la personne (`permission_handler`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog
from claude_agent_sdk import ClaudeAgentOptions, McpSdkServerConfig

# Réexportés : `claude.py` et les tests les prennent ici (ticket 9ab86ed6) ; la décision
# avant chaque appel d'outil vit dans `claude_permissions.py` (ticket 038ecb28).
from ossie_studio.companions.claude_permissions import (
    MCP_SERVER,
    TOOL_PREFIX,
    permission_handler,
)
from ossie_studio.companions.claude_skills import SKILL_TOOL_NAME, SKILLS_SERVER
from ossie_studio.companions.instructions import session_instructions
from ossie_studio.companions.runtime import SessionSpec

__all__ = [
    "MCP_SERVER",
    "TOOL_PREFIX",
    "SessionFolder",
    "build_env",
    "permission_handler",
    "session_options",
]

log = structlog.get_logger(__name__)


# Ce que le sous-processus garde de l'environnement du serveur : de quoi trouver ses
# programmes, sa langue et l'heure, joindre le réseau (mandataire, autorités de
# certification de l'hébergeur). Tout le reste y est vidé — valeur vide et non absente :
# le SDK ajoute `env` à une copie complète de `os.environ`, sans moyen d'en retirer une
# variable. Ainsi la clé maîtresse, la base, un `ANTHROPIC_*` ou un abonnement claude.ai
# (`CLAUDE_CODE_OAUTH_TOKEN`, interdit par le ticket) posés sur le serveur ne passent pas.
KEPT_ENV = frozenset(
    {
        "PATH",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TZ",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "NODE_EXTRA_CA_CERTS",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
    }
)

# Reprises d'un appel refusé ou sans réponse. Le défaut de Claude Code (10, avec attente
# croissante) laissait le volet muet plusieurs minutes devant une adresse injoignable.
MAX_RETRIES = "2"

# Une valeur d'en-tête HTTP sans espace ni retour à la ligne : `ANTHROPIC_CUSTOM_HEADERS`
# sépare les en-têtes par ligne, un retour à la ligne dans la valeur en ajouterait un.
_HEADER_VALUE = re.compile(r"^[\x21-\x7e]{1,320}$")
_HEADER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,99}$")


@dataclass(frozen=True)
class SessionFolder:
    """La racine propre à une session, et ce qu'elle contient : `work`, le répertoire de
    travail du moteur, **vide** ; `home` et `config`, son dossier personnel et ses réglages
    (vides au départ, ses transcriptions s'y écrivent) ; le fichier MCP (jeton de la
    session) et les consignes, à côté du répertoire de travail et non dedans.

    La racine est supprimée à la fermeture de la session, quelle qu'en soit la cause, et
    sur une ouverture refusée ou annulée (`ClaudeRuntime.open`)."""

    root: Path

    @classmethod
    def create(cls, parent: Path | None = None) -> SessionFolder:
        # mkdtemp : un nom imprévisible, des droits réservés à l'utilisateur du serveur.
        root = Path(tempfile.mkdtemp(prefix="claude-session-", dir=parent))
        folder = cls(root)
        for path in (folder.work, folder.home, folder.config):
            path.mkdir(mode=0o700)
        return folder

    @property
    def work(self) -> Path:
        return self.root / "work"

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def config(self) -> Path:
        return self.root / "config"

    @property
    def mcp_config(self) -> Path:
        return self.root / "mcp.json"

    @property
    def system_prompt(self) -> Path:
        return self.root / "system-prompt.txt"

    def write(self, spec: SessionSpec, base_instructions: str, appendix: str = "") -> None:
        # Le jeton MCP part dans un fichier lisible du seul utilisateur du serveur, et non
        # dans la ligne de commande du sous-processus, que tout processus du conteneur lit.
        mcp = {
            "mcpServers": {
                MCP_SERVER: {
                    "type": "http",
                    "url": spec.mcp_url,
                    "headers": {"Authorization": f"Bearer {spec.mcp_token.reveal()}"},
                }
            }
        }
        _write_private(self.mcp_config, json.dumps(mcp))
        # Consignes en fichier : rôle et consignes personnelles pourraient dépasser la
        # longueur d'un argument de commande. Base, puis rôle, puis consignes personnelles
        # (ticket 89ec7140), fixées pour toute la session. `appendix` : ce que le modèle doit
        # savoir des skills et des MCP supplémentaires de la session (ticket 038ecb28).
        prompt = session_instructions(base_instructions, spec)
        _write_private(self.system_prompt, f"{prompt}\n\n{appendix}" if appendix else prompt)

    def remove(self) -> None:
        try:
            shutil.rmtree(self.root)
        except FileNotFoundError:
            return
        except OSError:
            # Rien à faire de plus pour la personne ; la trace dit qu'un répertoire de
            # session (avec un jeton MCP révoqué) est resté sur le disque.
            log.warning("companion_claude_folder_not_removed", exc_info=True)


def _write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)


def _identity_header(spec: SessionSpec) -> str:
    """`Nom: valeur` pour `ANTHROPIC_CUSTOM_HEADERS`, ou vide si la connexion ne nomme
    aucun en-tête (décision 5). Vérifié ici, au point d'injection, même si la valeur a été
    choisie en amont : un retour à la ligne y ajouterait un en-tête de son choix."""
    connection = spec.connection
    if connection is None or not connection.identity_header:
        return ""
    name, value = connection.identity_header, connection.identity_value
    if not _HEADER_NAME.fullmatch(name) or not _HEADER_VALUE.fullmatch(value):
        raise ValueError("companion_claude_identity_header_invalid")
    return f"{name}: {value}"


def build_env(
    spec: SessionSpec, folder: SessionFolder, base: Mapping[str, str] | None = None
) -> dict[str, str]:
    """L'environnement du sous-processus de CETTE session. `base` : l'environnement du
    serveur (lu, jamais modifié) ; tout ce qui n'est pas dans `KEPT_ENV` y est vidé."""
    connection = spec.connection
    if connection is None or not spec.model:
        raise ValueError("companion_claude_connection_missing")
    inherited = os.environ if base is None else base
    env = {name: "" for name in inherited if name not in KEPT_ENV}
    model = spec.model
    env.update(
        {
            # Aucun réglage ni identifiant de l'utilisateur du serveur : un dossier
            # personnel et un dossier de réglages vides, propres à la session.
            "HOME": str(folder.home),
            "CLAUDE_CONFIG_DIR": str(folder.config),
            # L'adresse de la connexion, comme URL de base (décision 1) : l'API d'Anthropic
            # en direct ou la passerelle LiteLLM. La clé retenue part en `x-api-key`, comme
            # pour la lecture des modèles (`connection_probe.py`).
            "ANTHROPIC_BASE_URL": connection.base_url,
            "ANTHROPIC_API_KEY": spec.provider_token.reveal(),
            "ANTHROPIC_AUTH_TOKEN": "",
            "CLAUDE_CODE_OAUTH_TOKEN": "",
            "ANTHROPIC_CUSTOM_HEADERS": _identity_header(spec),
            # Le modèle choisi pour tout appel, y compris les tâches de fond qui prennent
            # sinon un modèle « haiku » : la passerelle ne voit jamais un modèle que la
            # personne n'a pas choisi (et qui pourrait ne pas être autorisé).
            "ANTHROPIC_MODEL": model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
            "ANTHROPIC_DEFAULT_FABLE_MODEL": model,
            "ANTHROPIC_SMALL_FAST_MODEL": model,
            "CLAUDE_CODE_SUBAGENT_MODEL": model,
            # Recherche d'outils coupée : sans elle, chaque requête porte tous les schémas
            # des outils d'Ossie (plus de jetons, accepté par le ticket). Avec elle, Claude
            # Code envoie un outil `defer_loading` qu'une passerelle stricte refuse — constaté
            # sur une adresse qui n'est pas celle d'Anthropic, contrairement à ce qu'annonce
            # sa documentation.
            "ENABLE_TOOL_SEARCH": "false",
            # Ni télémétrie, ni rapport d'erreur, ni mise à jour : aucun appel du moteur
            # ailleurs qu'à la connexion choisie.
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_TELEMETRY": "1",
            "DISABLE_ERROR_REPORTING": "1",
            "DISABLE_AUTOUPDATER": "1",
            # Aucune skill livrée avec le moteur ni posée par une politique du poste, même
            # masquée (ticket 038ecb28) : les skills de la session sont servies par Ossie
            # (`claude_skills.py`), jamais par le moteur.
            "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1",
            "CLAUDE_CODE_DISABLE_POLICY_SKILLS": "1",
            "CLAUDE_CODE_MAX_RETRIES": MAX_RETRIES,
        }
    )
    return env


def _drop_stderr(_line: str) -> None:
    """La sortie d'erreur du moteur n'est pas journalisée : elle peut porter le message
    brut d'une passerelle et son adresse. Les refus arrivent en codes (`claude.py`)."""


def session_options(
    spec: SessionSpec,
    folder: SessionFolder,
    env: dict[str, str],
    servers: Mapping[str, McpSdkServerConfig] | None = None,
) -> ClaudeAgentOptions:
    """Options du client pour cette personne (testées sans lancer le moteur). `servers` :
    les serveurs en processus de la session — l'outil des skills et les relais des MCP
    supplémentaires (ticket 038ecb28) ; sans eux, les options sont celles d'avant."""
    declared = dict(servers or {})
    mcp_servers: Any = str(folder.mcp_config)
    extra_args: dict[str, str | None] = {}
    if declared:
        # Le SDK ne prend qu'un dictionnaire pour ses serveurs en processus, qu'il écrit
        # dans la ligne de commande : le MCP d'Ossie-studio, qui porte un jeton, reste dans
        # le fichier de la session, donné par un second `--mcp-config` (le moteur cumule
        # les deux, constaté). Les serveurs en processus ne portent aucun secret.
        mcp_servers = declared
        extra_args = {"mcp-config": str(folder.mcp_config)}
    free_tools = frozenset({SKILL_TOOL_NAME}) if SKILLS_SERVER in declared else frozenset()
    return ClaudeAgentOptions(
        # Aucun outil intégré (liste vide : `--tools=`), aucun outil permis d'office.
        tools=[],
        allowed_tools=[],
        # Aucune source de réglages (ni utilisateur, ni projet, ni local) : ni CLAUDE.md, ni
        # crochets, ni permissions, ni MCP du disque. Aucune skill, aucun greffon.
        setting_sources=[],
        skills=[],
        plugins=[],
        # Le MCP d'Ossie-studio, déclaré dans le fichier de la session, et les serveurs en
        # processus de la session ; aucun autre.
        mcp_servers=mcp_servers,
        extra_args=extra_args,
        strict_mcp_config=True,
        system_prompt={"type": "file", "path": str(folder.system_prompt)},
        # Le message part tel quel : un « @/chemin » (message, fichier joint, reprise de la
        # conversation) ne fait pas lire un fichier du serveur, un « /commande » n'est pas
        # exécuté par le moteur. Constaté avec le vrai moteur.
        verbatim_prompts=True,
        model=spec.model,
        cwd=str(folder.work),
        env=env,
        can_use_tool=permission_handler(
            spec.confirm,
            free_tools=free_tools,
            external=[s for s in spec.extra_mcp if s.name in declared],
        ),
        include_partial_messages=True,
        stderr=_drop_stderr,
    )
