"""Les PDF déjà produits, resservis tant que leur contenu ne change pas (ticket docflow
8fd811ef, epic « Diffuser un contrat d'API »).

WeasyPrint met environ 0,1 s par page : un très gros contrat prend plus de 10 secondes à
sa première production. Gael a accepté ce temps pour la première fois (9 décembre 2026) ;
un PDF déjà produit est resservi aussitôt, octet pour octet identique.

**La clé est tirée de ce que le PDF montre** : la page HTML remise à WeasyPrint
(`contract_html`) et la version du moteur. Tout ce qui change le PDF (dépôt, publication,
document, description, note, date « Mise à jour le », marque « Brouillon », nom du contrat)
change la page, donc la clé : aucune invalidation à gérer, et un PDF n'est jamais servi à
qui n'aurait pas produit exactement le même (ni brouillon sur le lien public, ni PDF
périmé). La fiche et le lien public partagent donc les PDF d'une version publiée.

Les PDF sont gardés dans la mémoire du processus (le serveur tourne en un seul processus),
dans une taille bornée en octets ; quand elle est pleine, les moins récemment servis
partent d'abord. Perdre le cache (redémarrage, éviction) ne coûte qu'une nouvelle
production. Le cache en erreur ne gêne jamais : le PDF est produit et servi comme sans
lui, l'erreur est journalisée.

Deux demandes simultanées du même PDF ne le produisent qu'une fois : la seconde attend la
première. Le cache n'est touché que depuis la boucle d'événements ; seules la page et la
mise en pages tournent dans un fil.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections import OrderedDict
from dataclasses import dataclass, field
from importlib.metadata import version

import structlog

from ossie_studio.contrats.pdf.document import (
    DocumentPdfSource,
    PdfSource,
    contract_html,
    document_pdf_html,
    pdf_from_html,
)

log = structlog.get_logger(__name__)

# Une autre version du moteur peut mettre en pages autrement : elle entre dans la clé.
ENGINE = f"weasyprint {version('weasyprint')}; pydyf {version('pydyf')}"


def pdf_key(page: str) -> str:
    """La clé du PDF de cette page HTML."""
    return hashlib.sha256(f"{ENGINE}\n{page}".encode()).hexdigest()


@dataclass
class _Flight:
    """Les demandes en cours d'un même PDF : la première le produit, les autres attendent."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    waiting: int = 0


class PdfCache:
    """Les PDF déjà produits, par clé de contenu, dans une taille bornée (octets)."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        self._pdfs: OrderedDict[str, bytes] = OrderedDict()
        self._size = 0
        self._flights: dict[str, _Flight] = {}

    @property
    def size(self) -> int:
        """Les octets gardés."""
        return self._size

    def __len__(self) -> int:
        return len(self._pdfs)

    def get(self, key: str) -> bytes | None:
        """Le PDF de cette clé, s'il est gardé ; il devient le plus récemment servi."""
        pdf = self._pdfs.get(key)
        if pdf is not None:
            self._pdfs.move_to_end(key)
        return pdf

    def put(self, key: str, pdf: bytes) -> None:
        """Garde ce PDF ; écarte les moins récemment servis tant que la borne est dépassée.
        Un PDF plus grand que la borne n'est pas gardé."""
        if len(pdf) > self.max_bytes:
            return
        previous = self._pdfs.pop(key, None)
        if previous is not None:
            self._size -= len(previous)
        self._pdfs[key] = pdf
        self._size += len(pdf)
        while self._size > self.max_bytes:
            _, evicted = self._pdfs.popitem(last=False)
            self._size -= len(evicted)

    async def pdf(self, source: PdfSource) -> bytes:
        """Le PDF de la version : celui déjà produit pour la même page, sinon produit (dans
        un fil) puis gardé."""
        return await self._page_pdf(await asyncio.to_thread(contract_html, source))

    async def document_pdf(self, source: DocumentPdfSource) -> bytes:
        """Le PDF d'un document seul, gardé de la même façon : sa page en est la clé."""
        return await self._page_pdf(await asyncio.to_thread(document_pdf_html, source))

    async def _page_pdf(self, page: str) -> bytes:
        key = pdf_key(page)
        found = self._lookup(key)
        if found is not None:
            return found
        flight = self._flights.setdefault(key, _Flight())
        flight.waiting += 1
        try:
            async with flight.lock:
                # Produit par la demande qui tenait le verrou : resservi.
                found = self._lookup(key)
                if found is not None:
                    return found
                pdf = await asyncio.to_thread(pdf_from_html, page)
                self._keep(key, pdf)
                return pdf
        finally:
            flight.waiting -= 1
            if flight.waiting == 0:
                del self._flights[key]

    def _lookup(self, key: str) -> bytes | None:
        try:
            return self.get(key)
        except Exception:
            log.exception("pdf_cache_get_failed")
            return None

    def _keep(self, key: str, pdf: bytes) -> None:
        try:
            self.put(key, pdf)
        except Exception:
            log.exception("pdf_cache_put_failed")
