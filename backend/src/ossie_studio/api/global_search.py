"""La recherche globale par l'API : la fenêtre que Ctrl+K (⌘K sur Mac) ouvre de
n'importe quel écran (décisions de Gael du 16/12/2026). Ce qui est cherché et comment
c'est rangé : `global_search/catalog.py` et `global_search/ranking.py`.

**Droits** : il suffit de pouvoir lire un des types cherchés dans l'espace ; chaque
section ne rend que les types que la personne peut lire (la capacité de lecture de
l'écran, dans le contexte de l'espace). Comme les listes de l'écran :

- un objet de la cartographie que la personne ne peut pas « voir » reste trouvé, marqué
  `viewable: false` (seule sa page est refusée) ; une relation dont aucune extrémité n'est
  visible n'est pas trouvée (décisions de Gael du 06/12 et du 11/12/2026) ;
- un référentiel interne n'est trouvé qu'avec le droit de lire les référentiels internes.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import require_any_capability
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.api.referentiels import INTERNAL_READ
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.global_search.catalog import (
    SECTION_KEYS,
    SECTIONS,
    Catalog,
    Entry,
    catalog_for,
    page_of,
    read_capabilities,
    searched_type,
    section_types,
    without_internal,
)
from ossie_studio.global_search.ranking import Found, match_kind, ranked
from ossie_studio.global_search.ranking import Query as SearchQuery
from ossie_studio.models import User
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(
    prefix="/api/spaces/{space_id}/branches/{branch_id}/recherche", tags=["recherche"]
)

SearchAccess = Annotated[User, Depends(require_any_capability(*read_capabilities()))]

# Résultats rendus par section : quelques-uns quand toutes les sections sont montrées,
# davantage quand la recherche est limitée à une section.
DEFAULT_LIMIT = 5
MAX_LIMIT = 50
QUERY_MAX = 200
SECTION_PATTERN = f"^({'|'.join(SECTION_KEYS)})$"


# Le nom du propriétaire vient de la cartographie : sans le droit de la lire, seule la
# référence « type/CLÉ » est rendue, celle que le contrat ou la source porte déjà (la fiche
# du contrat fait de même).
CARTO_READ = "cartographie:read"


def _result(found: Found, catalog: Catalog, names_owner: bool) -> dict[str, Any]:
    entry = found.entry
    item = entry.item
    out: dict[str, Any] = {
        "section": entry.section,
        "document_type": entry.document_type,
        "identity": item.identity,
        "name": entry.name,
        "context": entry.context,
        "path": item.path,
        "url": page_of(entry.document_type, item.identity),
        "match": match_kind(found.rank),
    }
    if item.summary.get("viewable") is False:
        out["viewable"] = False
    owner = item.summary.get("owner")
    if isinstance(owner, str) and owner:
        out["owner"] = catalog.owner(owner) if names_owner else {"ref": owner}
    return out


async def _entries(
    conn: ConnDep,
    user: User,
    space_id: uuid.UUID,
    catalog: Catalog,
    document_type: str,
    caps: set[str],
) -> list[Entry]:
    """Les documents d'un type que la personne peut trouver (voir le module)."""
    entries = catalog.entries.get(document_type, [])
    doc_type = searched_type(document_type)
    if doc_type.list_view is not None and entries:
        rights = await load_kind_rights(conn, user, space_id)
        items = doc_type.list_view(catalog.carto, None, catalog.items[document_type], rights)
        section = entries[0].section
        # Un objet que la personne ne peut pas voir reste trouvé par son nom, jamais par son
        # contenu (sa documentation n'a pas à en dire plus que la liste).
        entries = [
            catalog.entry(
                section,
                document_type,
                replace(item, text="") if item.summary.get("viewable") is False else item,
            )
            for item in items
        ]
    if INTERNAL_READ not in caps:
        entries = without_internal(entries, catalog.internal_referentiels)
    return entries


@router.get("")
async def global_search(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SearchAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    q: Annotated[str, Query(max_length=QUERY_MAX)] = "",
    section: Annotated[str | None, Query(pattern=SECTION_PATTERN)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Les documents de la vue de la personne dont le nom (ou l'identité, ou ce que leur
    liste rend cherchable) contient chaque mot de `q`, sans casse ni accents ; `q` peut
    combiner ses termes par « & », « | », « ! », parenthèses et guillemets
    (`global_search/boolean_query.py`).

    `sections` : chaque section que la personne peut lire, dans l'ordre des puces, avec
    son `total` et ses `limit` premiers résultats ; avec `section`, seule celle-ci a des
    résultats (les autres gardent leur total). `best` : le meilleur résultat, sections
    confondues (parmi celles qui ont des résultats). `q` vide : aucun résultat, sans
    lire la branche."""
    caps = await load_capabilities(conn, user, space_id)
    readable = [(key, t.name) for key, t in section_types() if t.read_capability in caps]
    shown = [s for s in SECTIONS if any(key == s.key for key, _ in readable)]
    query = SearchQuery.of(q)
    if query.empty:
        return {
            "query": q,
            "total": 0,
            "best": None,
            "sections": [{"key": s.key, "total": 0, "results": []} for s in shown],
        }
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        view = await target.indexed_view()
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    catalog = await catalog_for(conn, view)
    names_owner = CARTO_READ in caps

    def result(found: Found) -> dict[str, Any]:
        return _result(found, catalog, names_owner)

    sections = []
    best: Found | None = None
    total = 0
    for s in shown:
        pairs: list[tuple[int, Entry]] = []
        for order, name in enumerate(s.document_types):
            if (s.key, name) in readable:
                entries = await _entries(conn, user, space_id, catalog, name, caps)
                pairs.extend((order, e) for e in entries)
        hits = ranked(pairs, query)
        total += len(hits)
        listed = hits[:limit] if section in (None, s.key) else []
        if listed and (best is None or listed[0].rank < best.rank):
            best = listed[0]
        sections.append({"key": s.key, "total": len(hits), "results": [result(f) for f in listed]})
    return {
        "query": q,
        "total": total,
        "best": result(best) if best is not None else None,
        "sections": sections,
    }
