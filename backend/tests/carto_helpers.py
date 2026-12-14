"""Aides des tests de la cartographie.

Un type se crée avec un trigramme (`x-trigram`, ticket 68e9dbd1), unique parmi les types :
`create_type` en choisit un libre, stable pour un même slug et un même espace, pour les
tests qui ne portent pas sur le trigramme."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.model import CartoType
from ossie_studio.cartographie.space import read_cartographie, save_type

_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _candidates(slug: str) -> Iterator[str]:
    """Des trigrammes déduits du slug, toujours dans le même ordre."""
    seed = int.from_bytes(hashlib.sha256(slug.encode("utf-8")).digest()[:4], "big")
    for step in range(26**3):
        n = (seed + step) % 26**3
        yield _LETTERS[n // 676] + _LETTERS[n // 26 % 26] + _LETTERS[n % 26]
    raise AssertionError("plus aucun trigramme libre")


def free_trigram(root: Path, slug: str) -> str:
    """Un trigramme qu'aucun autre type de l'espace ne porte."""
    taken = {t.trigram for t in read_cartographie(root).types.values() if t.slug != slug}
    return next(c for c in _candidates(slug) if c not in taken)


def create_type(root: Path, ctype: CartoType, **kwargs: Any) -> CartoType:
    """`save_type(..., create=True)`, avec un trigramme libre si le type n'en donne pas."""
    if not ctype.trigram:
        ctype = replace(ctype, trigram=free_trigram(root, ctype.slug))
    return save_type(root, ctype, create=True, **kwargs)


async def link_contracts(
    space: Any,
    refs: list[dict[str, str]],
    *,
    key: str,
    type_slug: str = "flux",
    create: dict[str, Any] | None = None,
) -> Any:
    """Les contrats d'un objet, par la route des liens (ticket 0318d40d) : la sorte
    « contrat » est cochée sur le type, l'objet créé s'il est donné (`create`, corps de la
    création), puis ses liens remplacés. Rend la réponse de l'écriture des liens."""
    base = f"{space.base}/cartographie"
    allowed = await space.client.put(
        f"{base}/types/{type_slug}/liens-permis", json={"contrat": True}
    )
    assert allowed.status_code == 200, allowed.text
    if create is not None:
        made = await space.client.post(f"{base}/objets", json=create)
        assert made.status_code == 201, made.text
    return await space.client.put(f"{base}/objets/{type_slug}/{key}/liens", json={"contrats": refs})


async def object_contracts(space: Any, key: str, type_slug: str = "flux") -> list[Any]:
    """Les contrats liés à l'objet, tels que la fiche les lit (sans `broken`)."""
    url = f"{space.base}/cartographie/objets/{type_slug}/{key}/liens"
    read = await space.client.get(url)
    assert read.status_code == 200, read.text
    return [{k: v for k, v in c.items() if k != "broken"} for c in read.json()["contrats"]]
