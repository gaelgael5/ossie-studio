"""Lire et écrire la cartographie d'une branche, pour une personne (enabler
f8167ae1).

Comme pour les sources et les référentiels : la lecture voit la branche publiée et
le brouillon de la personne ; l'écriture va dans son **brouillon**
(`DraftWorkdir.commit_to_branch`), jamais directement dans la branche.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.contrats.raw import RawContracts, raw_scope
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.models import GitSpace

# La cartographie lue, gardée par vue (ticket « lenteur de la fiche d'un objet ») : une
# fiche ouvre plusieurs routes qui relisaient chacune toute la cartographie depuis les
# fichiers (de l'ordre d'une seconde sur un gros espace, et à la file derrière le verrou de
# la vue). La clé est ce que la lecture verrait : la vue (publiée, ou fusionnée avec le
# brouillon de la personne, sa révision comprise) et le raw de l'espace. Partagée entre
# personnes sans brouillon, qui voient la même chose. En lecture seule : personne ne
# modifie une `Cartographie` lue (les écritures relisent la leur dans le brouillon).
_CACHE_SIZE = 16
_CACHE: OrderedDict[tuple[object, ...], Cartographie] = OrderedDict()
# Une seule lecture à la fois par clé : les routes d'une fiche arrivent ensemble.
_LOADING: dict[tuple[object, ...], asyncio.Lock] = {}


def clear_cartographie_cache() -> None:
    _CACHE.clear()


@dataclass(frozen=True)
class CartographieTarget:
    """Où et pour qui : une branche d'un espace (`branch_ref`), dans le brouillon
    de la personne (`workdir`), sous son identité (`author`)."""

    workdir: DraftWorkdir
    space: GitSpace
    branch_ref: str
    username: str
    token: str | None
    author: str
    # Préfixe du message de commit : « cartographie », ou « contrats » pour l'espace
    # Contrats (ticket 872a2cd7), qui écrit dans le brouillon de la même façon.
    scope: str = "cartographie"
    # Le raw de l'espace, en base (ticket fe9b62bd) : les relations Flux qui citent une
    # opération d'un contrat marqué depuis raw se vérifient sur son contenu, et l'espace
    # Contrats y lit ses versions et documents marqués. Posé pour les lectures et les
    # écritures de la cible (`contrats.raw.raw_scope`).
    contracts_raw: RawContracts | None = None

    def _raw(self) -> AbstractContextManager[object]:
        if self.contracts_raw is None:
            return nullcontext()
        return raw_scope(self.contracts_raw)

    async def read[T](
        self, fn: Callable[[Path], T], *, offload: bool = False, published: bool = False
    ) -> T:
        """`offload` : `fn` tourne dans un fil (lecture lourde, ticket cec00d29).
        `published` : la branche telle qu'elle est publiée, sans le brouillon."""
        with self._raw():
            return await self.workdir.read_branch(
                self.space.id,
                self.branch_ref,
                self.space.repo_url,
                self.username,
                self.token,
                fn,
                offload=offload,
                published=published,
            )

    async def signature(self, prefix: str) -> tuple[str, list[str]]:
        """Empreinte de ce que la lecture verrait sous `prefix`, et chemins du
        brouillon sous ce préfixe (voir `DraftWorkdir.prefix_signature`)."""
        return await self.workdir.prefix_signature(
            self.space.id, self.branch_ref, self.space.repo_url, self.username, self.token, prefix
        )

    async def indexed_view(self) -> ViewKey:
        """La vue lue, dans l'index des documents, d'accord avec Git (ticket 06171fd3)."""
        return await self.workdir.indexed_view(
            self.space.id, self.branch_ref, self.space.repo_url, self.username, self.token
        )

    async def cartographie(self) -> Cartographie:
        """La cartographie de la vue, relue seulement si la vue ou le raw ont changé
        depuis la dernière lecture (voir `_CACHE`)."""
        kind, signature = await self.workdir.view_signature(
            self.space.id, self.branch_ref, self.space.repo_url, self.username, self.token
        )
        raw = self.contracts_raw.fingerprint if self.contracts_raw is not None else "-"
        # Le catalogue ArchiMate (urban-class) valide la lecture : un autre en change le
        # résultat.
        key = (self.space.id, self.branch_ref, kind, signature, raw, id(catalog()))
        lock = _LOADING.setdefault(key, asyncio.Lock())
        try:
            async with lock:
                cached = _CACHE.get(key)
                if cached is not None:
                    _CACHE.move_to_end(key)
                    return cached
                asked = len(self.contracts_raw.asked) if self.contracts_raw is not None else 0
                result: Cartographie = await self.read(read_cartographie)
                # Une lecture qui a demandé des contenus du raw non chargés est incomplète :
                # l'appelant la refera avec eux ; elle n'est pas gardée.
                if self.contracts_raw is None or len(self.contracts_raw.asked) == asked:
                    _CACHE[key] = result
                    while len(_CACHE) > _CACHE_SIZE:
                        _CACHE.popitem(last=False)
                return result
        finally:
            if not lock.locked():
                _LOADING.pop(key, None)

    async def write[T](
        self, intent: str, fn: Callable[[Path], T], *, offload: bool = False
    ) -> tuple[T, str | None]:
        """Applique `fn` dans le brouillon ; rend ce qu'elle rend et la révision du
        brouillon (None si rien n'a changé). Un refus de `fn` arrive avant écriture.
        `offload` : `fn` tourne dans un fil, sous le verrou de la vue (ticket cec00d29)."""
        results: list[T] = []
        with self._raw():
            revision = await self.workdir.commit_to_branch(
                self.space.id,
                self.branch_ref,
                self.space.repo_url,
                self.username,
                self.token,
                self.author,
                self.author,
                f"{self.scope} : {intent}",
                lambda root: results.append(fn(root)),
                offload=offload,
            )
        return results[-1], revision
