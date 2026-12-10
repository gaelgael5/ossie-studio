"""Catalogue des compagnons : la source de vérité, déclarée dans le code.

Pendant du catalogue des primitives MCP (`mcp_surface/catalog.py`). Copilot y est
le premier compagnon, pas un cas codé en dur : le volet de conversation et le
back-office ne lisent que ce catalogue, pour qu'un autre compagnon s'accepte plus
tard sans les refaire (cadrage de l'epic, 02/12/2026).

L'identifiant est stable : il est stocké (acceptations, liaisons) et sert de nom
d'agent dans les traces (messages de commit du brouillon). Les libellés d'écran
sont traduits côté interface (clés i18n `companion.<id>`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

# Ce dont un compagnon a besoin pour fonctionner, déclaré pour que le back-office
# et l'écran de liaison sachent quoi demander, sans connaître le compagnon.
AppRequirement = Literal["github_oauth_app"]
# `model_connection` : une connexion de modèles du protocole du compagnon, et un modèle,
# choisis dans le volet (ticket 9ab86ed6) ; aucun compte à relier.
UserRequirement = Literal["github_token", "model_connection"]


@dataclass(frozen=True)
class Companion:
    id: str
    label: str
    # Au niveau de l'application (réglé une fois par l'administrateur).
    app_requires: tuple[AppRequirement, ...]
    # Par personne (chacun vient avec sa licence : jamais de compte partagé).
    user_requires: tuple[UserRequirement, ...]
    # Protocole des connexions de modèles qu'il utilise (`connections.PROTOCOLS`) ; vide :
    # aucune (Copilot). C'est de la connexion choisie que le moteur se déduit.
    protocol: str = ""

    @property
    def needs_account(self) -> bool:
        """Faut-il relier un compte chez le fournisseur avant de converser ?"""
        return "github_token" in self.user_requires


GITHUB_COPILOT = "github-copilot"
CLAUDE = "claude"
OPENAI = "openai"

CATALOG: tuple[Companion, ...] = (
    Companion(
        id=GITHUB_COPILOT,
        label="GitHub Copilot",
        # Application OAuth GitHub : chaque personne y autorise son propre compte,
        # et Ossie-studio passe son jeton à ses seules sessions.
        app_requires=("github_oauth_app",),
        user_requires=("github_token",),
    ),
    Companion(
        id=CLAUDE,
        label="Claude",
        # Rien à régler au niveau de l'application que l'acceptation : les connexions au
        # protocole Anthropic sont réglées à part (ticket 4c851115), et la personne en
        # choisit une, puis un modèle, dans le volet (ticket 9ab86ed6).
        app_requires=(),
        user_requires=("model_connection",),
        protocol="anthropic",
    ),
    Companion(
        id=OPENAI,
        # Le nom choisi au cadrage (« OpenAI et compatibles »), écrit pour se lire aussi en
        # anglais : le libellé du catalogue s'affiche tel quel dans les deux langues.
        label="OpenAI & compatibles",
        # Comme Claude : rien d'autre à régler que l'acceptation ; la personne choisit une
        # connexion au protocole OpenAI (Mammouth, OpenAI, passerelle LiteLLM, serveur
        # interne), puis un modèle (ticket a9f3cfea).
        app_requires=(),
        user_requires=("model_connection",),
        protocol="openai",
    ),
)

BY_ID: Mapping[str, Companion] = {c.id: c for c in CATALOG}
