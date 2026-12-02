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
UserRequirement = Literal["github_token"]


@dataclass(frozen=True)
class Companion:
    id: str
    label: str
    # Au niveau de l'application (réglé une fois par l'administrateur).
    app_requires: tuple[AppRequirement, ...]
    # Par personne (chacun vient avec sa licence : jamais de compte partagé).
    user_requires: tuple[UserRequirement, ...]


GITHUB_COPILOT = "github-copilot"

CATALOG: tuple[Companion, ...] = (
    Companion(
        id=GITHUB_COPILOT,
        label="GitHub Copilot",
        # Application OAuth GitHub : chaque personne y autorise son propre compte,
        # et Ossie-studio passe son jeton à ses seules sessions.
        app_requires=("github_oauth_app",),
        user_requires=("github_token",),
    ),
)

BY_ID: Mapping[str, Companion] = {c.id: c for c in CATALOG}
