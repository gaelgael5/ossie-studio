"""Les contrats de toutes les sources d'un espace, pour la page « Exploration des
contrats » (ticket docflow 5f34499f).

Gael, 15/12/2026 : « une page qui ne fait qu'explorer les contrats : les contrats
trouvés et les contrats buildés ». Une seule lecture pour toute la page : les
manifestes des sources dans la vue de la personne (index des documents) et raw en base,
lus comme l'Explorateur les lit (`IndexedSources`, `with_raw`). L'Explorateur complet
n'est **pas** recalculé : ni tags, ni classifications, ni relations, ni graphe —
seulement les contrats (`IndexedSource.contracts`).

Sources lues : celles que la vue déclare, et celles collectées que la vue ne déclare pas
(ticket 490a4b3c), comme les lectures de l'Explorateur : le droit est `sources:read` sur
l'espace, vérifié par la route.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass

import asyncpg

from ossie_studio.doc_index import search
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.models import GitSpace
from ossie_studio.sources.code_contracts import ORIGIN as CODE_ORIGIN
from ossie_studio.sources.contract_naming import (
    NamingInput,
    NamingRule,
    effective_rule,
    preset_missing,
)
from ossie_studio.sources.explorer import ExplorerContract
from ossie_studio.sources.naming_presets import presets_in_index
from ossie_studio.sources.paths import SOURCES_DIR
from ossie_studio.sources.raw_facts import IndexedSources
from ossie_studio.sources.raw_index import db_raw_index, with_raw
from ossie_studio.sources.raw_store import db_list_raw_collections


@dataclass(frozen=True)
class CatalogContract:
    """Un contrat d'une source, tel que la page le montre."""

    source: str
    source_label: str
    contract: ExplorerContract
    # La règle de nommage de la source, préréglage résolu (`effective_rule`, tickets
    # 1ffc4aab et 369cfbd2) : celle que l'exposition applique. None : pas de règle,
    # source hors de la vue (son manifeste n'est pas lu ici), ou préréglage absent
    # (`naming_preset_missing`) — la proposition actuelle.
    naming_rule: NamingRule | None = None
    naming_preset_missing: bool = False

    @property
    def code(self) -> bool:
        return self.contract.origin == CODE_ORIGIN

    @property
    def exposure_path(self) -> str:
        """Le chemin sous lequel l'espace Contrats l'expose : le fichier d'origine d'un
        contrat trouvé, le fichier raw d'un contrat reconstruit (ticket a3007ecb : son
        fichier d'origine est celui de sa classe, que d'autres contrats partagent)."""
        return self.contract.path if self.code else self.contract.source

    @property
    def name(self) -> str:
        """Le titre du contrat, à défaut le nom de son fichier (critère du ticket)."""
        if self.contract.title:
            return self.contract.title
        return posixpath.basename(self.exposure_path)

    def naming_input(self, source_label: str | None = None) -> NamingInput:
        """Ce que la règle de nommage lit de ce contrat (ticket 02db8d37) : `{titre}` est
        le titre (le nom de la classe pour un reconstruit), `{fichier}` vient du fichier
        collecté, `{dossier:n}` du fichier d'origine (`contract.source`, celui de la
        classe pour un reconstruit). `source_label` : le libellé en cours de saisie."""
        return NamingInput(
            title=self.name,
            collected_path=self.contract.path,
            origin_path=self.contract.source,
            source_label=self.source_label if source_label is None else source_label,
        )


async def db_contract_catalog(
    conn: asyncpg.Connection,
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_ref: str,
    username: str,
    token: str | None,
    only: str | None = None,
) -> list[CatalogContract]:
    """Les contrats de toutes les sources de la vue (et des sources collectées hors de
    la vue), triés par source puis chemin. Lève WorkdirError (à traduire).

    `only` : une seule source (aperçu du nommage, ticket 02db8d37) ; raw n'est alors lu
    que pour elle."""
    view = await workdir.indexed_view(space.id, branch_ref, space.repo_url, username, token)
    snap = await search.snapshot(conn, view, (), facts_prefix=f"{SOURCES_DIR}/")
    declared = IndexedSources(snap.files).declared()
    others = {
        c.source_slug: c
        for c in await db_list_raw_collections(conn, space.id)
        if c.source_slug not in declared
    }
    slugs = sorted(s for s in [*declared, *others] if only is None or s == only)
    raw = await db_raw_index(conn, space.id, sources=slugs)
    sources = IndexedSources(with_raw(snap.files, raw))
    # Les préréglages sont sous `sources/` : déjà dans l'instantané, sans autre lecture.
    presets = presets_in_index(snap.files)
    out: list[CatalogContract] = []
    for slug in slugs:
        found = sources.source(slug)
        collection = others.get(slug)
        # Une source hors de la vue n'a pas son manifeste ici (il est dans le brouillon
        # d'un autre) : son libellé vient de sa collecte, comme dans l'Explorateur.
        label = (collection.source_label or slug) if collection else found.meta().label
        manifest = None if collection else found.manifest()
        rule = effective_rule(manifest, presets)
        missing = manifest is not None and preset_missing(manifest.contract_naming, presets)
        out.extend(CatalogContract(slug, label, c, rule, missing) for c in found.contracts())
    return out
