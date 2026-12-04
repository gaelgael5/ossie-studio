"""Page « Licences » (ticket d66ecb98) : la licence de chaque paquet Python embarqué
dans l'image du serveur. Route publique, sans session : les licences des composants
distribués sont publiques, et la page se lit aussi depuis l'écran de connexion."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from ossie_studio.config import Settings
from ossie_studio.deps import get_settings
from ossie_studio.licences import file_read_licences

router = APIRouter(prefix="/api/licences")

SettingsDep = Annotated[Settings, Depends(get_settings)]


@router.get("")
async def get_licences(settings: SettingsDep) -> dict[str, Any]:
    """`server` : le fichier produit au build ; null hors image (développement)."""
    data = await asyncio.to_thread(file_read_licences, settings.licences_file)
    return {"server": data}
