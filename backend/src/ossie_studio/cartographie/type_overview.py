"""L'aperçu d'un type au survol de sa vignette (Gael, 13/12/2026 : « dans les vignettes, au
survol de la souris, affiche la description, les sources possibles et les destinations
possibles »).

Sources et destinations suivent **la** règle effective de la cartographie
(`Cartographie.effective` : ArchiMate, moins les couples désactivés, plus les couples
ajoutés), la même que « + Relier… » :

- un type de **relation** : les types d'objet qui peuvent en être la source, et ceux qui
  peuvent en être la destination ;
- un type d'**objet** : les types d'objet qui peuvent le relier (sources) et ceux qu'il
  peut relier (destinations), chacun avec les types de relation qui le permettent.

Seuls les types d'objet sont comptés comme extrémités : une relation vers une relation
(association) existe en ArchiMate, mais n'aide pas à lire une vignette.

Ne lit que les fichiers de types, jamais les objets : un espace de milliers d'objets se
survole aussi vite qu'un espace vide. Écarté : prendre la liste des types de l'index des
documents, qui n'a ni la description ni les écarts aux relations d'ArchiMate (les y
ajouter demanderait une réindexation complète).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import TYPE_SUFFIX, TYPES_DIR, parse_type
from ossie_studio.cartographie.space import Cartographie
from ossie_studio.cartographie.type_lock_rules import read_locks


def _types_only(root: Path) -> Cartographie:
    """Une cartographie qui n'a que ses types (lisibles) : de quoi appliquer la règle."""
    space = Cartographie()
    folder = root / TYPES_DIR
    for file in sorted(folder.glob(f"*{TYPE_SUFFIX}")) if folder.is_dir() else []:
        slug = file.name[: -len(TYPE_SUFFIX)]
        try:
            space.types[slug] = parse_type(slug, file.read_text(encoding="utf-8"))
        except (CartographieError, UnicodeDecodeError, OSError):
            # Un type illisible est signalé par la liste des types ; il n'a pas d'aperçu.
            continue
    return space


def type_overview(root: Path, cat: Catalog | None = None) -> dict[str, dict[str, Any]]:
    """Par slug de type : sa description, ses sources et ses destinations possibles.

    Relation : `sources` et `destinations` sont des slugs de types d'objet. Objet : ce sont
    des `{type, relations}` (le type d'objet relié, et les types de relation qui le
    permettent), dans l'ordre des libellés."""
    cat = cat or catalog()
    space = _types_only(root)
    relation_slugs = set(space.relation_type_slugs(cat))
    by_title = sorted(space.types.values(), key=lambda t: (t.title.casefold(), t.slug))
    elements = [t.slug for t in by_title if t.slug not in relation_slugs]
    # La règle pour chaque couple de types d'objet, calculée une fois.
    rule = {(s, d): space.effective(s, d, cat) for s in elements for d in elements}
    out: dict[str, dict[str, Any]] = {}
    for ctype in by_title:
        slug = ctype.slug
        out[slug] = {"locks": _locks(root, slug)}
        if slug in relation_slugs:
            sources = [s for s in elements if any(slug in rule[(s, d)] for d in elements)]
            destinations = [d for d in elements if any(slug in rule[(s, d)] for s in elements)]
            out[slug] |= {
                "description": ctype.description,
                "relation": True,
                "sources": sources,
                "destinations": destinations,
            }
        else:
            out[slug] |= {
                "description": ctype.description,
                "relation": False,
                "sources": [
                    {"type": s, "relations": rule[(s, slug)]} for s in elements if rule[(s, slug)]
                ],
                "destinations": [
                    {"type": d, "relations": rule[(slug, d)]} for d in elements if rule[(slug, d)]
                ],
            }
    return out


def _locks(root: Path, slug: str) -> dict[str, bool]:
    """Les verrous du type (fichier d'extension) : le cadenas de sa vignette (Gael, 13/12/2026 :
    « un petit cadenas pour identifier les objets lockés »). Une extension illisible ne
    verrouille rien ici : la fiche du type signale déjà ce fichier."""
    try:
        locks = read_locks(root, slug)
    except CartographieError:
        return {"imported": False, "creation": False}
    return {"imported": locks.imported, "creation": locks.creation}
