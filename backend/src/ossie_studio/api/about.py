"""Page « À propos » (Gael, 07/12/2026) : la branche et le commit qui ont produit l'image
du serveur, et la date de sa construction, avec le lien du dépôt GitHub.

Route publique, sans session, comme la page Licences : le dépôt est public, et ces
informations aident à dire quelle version tourne, y compris depuis l'écran de connexion.
Hors image (développement), les valeurs sont vides : la page le dit.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from ossie_studio.config import Settings
from ossie_studio.deps import get_settings

router = APIRouter(prefix="/api/about")

SettingsDep = Annotated[Settings, Depends(get_settings)]

REPOSITORY_URL = "https://github.com/gaelgael5/ossie-studio"


@router.get("")
async def get_about(settings: SettingsDep) -> dict[str, str]:
    return {
        "branch": settings.build_branch,
        "commit": settings.build_commit,
        "built_at": settings.build_date,
        "repository_url": REPOSITORY_URL,
    }
