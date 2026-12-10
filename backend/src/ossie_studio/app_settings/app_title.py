"""Nom de l'application, réglé par l'administrateur (Gael, 10/12/2026 : « dans les réglages
je voudrais la possibilité de changer le titre de l'application »).

Il remplace « Ossie Studio » dans la barre de navigation, l'onglet du navigateur et la page
d'accueil. Vide : le nom par défaut, que l'écran traduit. Il ne touche ni aux mails ni aux
PDF ni au nom de la surface MCP, qui gardent le nom du produit.
"""

from __future__ import annotations

import unicodedata
import uuid

import asyncpg

# Assez pour un nom d'organisation, assez court pour tenir dans la barre de navigation.
MAX_LENGTH = 60


def normalized(value: str) -> str | None:
    """Le nom tel qu'il est rangé : blancs resserrés ; None s'il est refusé.

    Les caractères de contrôle et de format (catégories Cc, Cf : inversion de sens,
    caractères invisibles) sont refusés plutôt que retirés : le nom s'affiche à tous, avant
    même la connexion, et un nom qui se lit autrement qu'il s'écrit tromperait."""
    collapsed = " ".join(value.split())
    if len(collapsed) > MAX_LENGTH:
        return None
    if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in collapsed):
        return None
    return collapsed


async def db_get_title(conn: asyncpg.Connection) -> str:
    value = await conn.fetchval("SELECT title FROM app_title WHERE id = 1")
    return value or ""


async def db_set_title(conn: asyncpg.Connection, title: str, user_id: uuid.UUID) -> None:
    await conn.execute(
        "INSERT INTO app_title (id, title, updated_by, updated_at) VALUES (1, $1, $2, now()) "
        "ON CONFLICT (id) DO UPDATE SET title = $1, updated_by = $2, updated_at = now()",
        title,
        user_id,
    )
