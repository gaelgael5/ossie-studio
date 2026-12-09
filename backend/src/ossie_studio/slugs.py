from __future__ import annotations

import re
import unicodedata

import asyncpg

# Slug « strict » des objets référencés par d'autres (connexions, sources) :
# minuscules, chiffres, tirets simples, 64 caractères au plus. C'est ce que
# l'interface produit à partir d'un libellé (frontend/src/slug.ts).
SLUG_MAX_LENGTH = 64
_STRICT_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def is_valid_slug(slug: str) -> bool:
    # Une valeur non textuelle (identité MCP mal typée) n'est pas un slug : faux plutôt
    # que `TypeError`, rendu à l'agent comme une erreur interne (ticket 5dd1972e).
    if not isinstance(slug, str):
        return False
    return len(slug) <= SLUG_MAX_LENGTH and bool(_STRICT_SLUG.fullmatch(slug))


# Lettres latines que le retrait des accents ne sait pas écrire en ASCII (elles n'ont
# pas de décomposition Unicode) : écrites en toutes lettres avant lui. Gael,
# 05/12/2026, ticket 8962ed8d : « Main d'œuvre » donne `main-d-oeuvre`, et non
# `main-d-uvre`. Même table dans `frontend/src/slug.ts`.
_LETTERS = str.maketrans({"œ": "oe", "Œ": "oe", "æ": "ae", "Æ": "ae", "ß": "ss"})
# Accents détachés de leur lettre par la décomposition : la plage U+0300 à U+036F,
# la même que côté écran.
_ACCENTS = re.compile("[\u0300-\u036f]+")
_NOT_SLUG = re.compile(r"[^a-z0-9]+")


def slugify(label: str, *, fallback: str = "item") -> str:
    """Le slug d'un libellé. Une seule règle, la même que `slugify` de
    `frontend/src/slug.ts` (Gael, 05/12/2026, ticket e5f34151), dans cet ordre :

    1. œ, æ et ß s'écrivent en toutes lettres (`oe`, `ae`, `ss`) ;
    2. décomposition NFKD (« é » → « e » et son accent, « ² » → « 2 », « ﬁ » → « fi »),
       puis retrait des accents ;
    3. minuscules ;
    4. toute suite d'autres caractères (espace, ponctuation, apostrophe typographique,
       lettre d'un autre alphabet…) devient **un** tiret : un caractère non reconnu
       sépare, il n'est pas supprimé (« Main d'œuvre » écrit avec l'apostrophe
       typographique → `main-d-oeuvre`, et non `main-doeuvre`) ;
    5. aucun tiret en bord, `SLUG_MAX_LENGTH` caractères au plus, sans tiret final
       laissé par la coupe.

    Un libellé sans caractère exploitable retombe sur `fallback`. Les mêmes cas sont
    vérifiés des deux côtés (`frontend/src/slugCases.json`)."""
    slug = slug_letters(label).strip("-")[:SLUG_MAX_LENGTH].rstrip("-")
    return slug or fallback


def slug_letters(label: str) -> str:
    """Étapes 1 à 4 de la règle de `slugify` : ce qu'un slug garde d'un libellé, tirets
    de bord compris, sans coupe. Seule source du traitement des caractères côté serveur,
    comme `slugLetters` de `frontend/src/slug.ts` côté écran : `slugify` l'appelle, et
    le nom de propriété proposé pour une colonne d'import aussi (`property_name` de
    `imports/columns.py`, à tirets bas)."""
    spelled = label.translate(_LETTERS)
    bare = _ACCENTS.sub("", unicodedata.normalize("NFKD", spelled))
    return _NOT_SLUG.sub("-", bare.lower())


# Tables qui portent un slug unique (noms de code, jamais saisis : interpolation sûre).
_SLUG_TABLES = frozenset({"git_spaces", "profiles", "oidc_connectors", "teams"})


async def free_slug(conn: asyncpg.Connection, table: str, base: str) -> str:
    """Slug libre dérivé de `base` (suffixe -2, -3… au besoin). Pour un slug
    DÉDUIT du libellé ; un slug saisi et déjà pris est refusé, jamais suffixé."""
    assert table in _SLUG_TABLES
    slug, counter = base, 2
    while await conn.fetchval(f"SELECT 1 FROM {table} WHERE slug = $1", slug):  # noqa: S608
        slug, counter = f"{base}-{counter}", counter + 1
    return slug
