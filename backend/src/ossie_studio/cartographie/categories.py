"""Catégories des propriétés d'un type de cartographie (ticket fc3d76ee).

Gael (28/11) : « Dans l'éditeur de propriété on puisse associer une catégorie. Ça se
stocke dans le fichier d'extension. » Les catégories rangent les propriétés
ajoutées d'un type ; la fiche d'un objet s'affiche en sections qui en découlent
(epic « Property grid »), sans mise en page à maintenir écran par écran.

Stockage : le fichier d'extension du type, `cartographie/types/<slug>.extend.yaml`,
partagé avec les liens vers les référentiels (ticket 43478978, livré le premier,
qui a fixé la clé `referentiels`). On y ajoute, sans toucher à cette clé :

    categories:
      - slug: classification
        libelle: Classification
    proprietes:
      criticite:
        categorie: classification

Le regroupement **par propriété** (`proprietes.<nom>.…`) laisse la place à d'autres
réglages d'une propriété. Jamais d'annotation dans le JSON Schema du type.

Règles :
- une propriété ajoutée a au plus une catégorie ; les propriétés de base ArchiMate
  (clé, nom, documentation, attributs du type ArchiMate) n'en ont pas ;
- le slug d'une catégorie est figé, renommer change le libellé ;
- supprimer une catégorie utilisée est permis : ses propriétés passent « Sans
  catégorie » (une catégorie n'est qu'un rangement, rien ne doit casser) ;
- une entrée qui cite une propriété ou une catégorie inexistante est signalée à la
  lecture, ignorée à l'affichage et retirée au prochain enregistrement du type.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.schema_extend import properties_section, with_key
from ossie_studio.slugs import is_valid_slug

CATEGORIES_KEY = "categories"
PROPERTIES_KEY = "proprietes"
CATEGORY_KEY = "categorie"


@dataclass(frozen=True)
class Category:
    slug: str
    label: str

    def document(self) -> dict[str, str]:
        return {"slug": self.slug, "libelle": self.label}

    def payload(self) -> dict[str, str]:
        return {"slug": self.slug, "label": self.label}


@dataclass(frozen=True)
class TypeCategories:
    """Les catégories d'un type, dans l'ordre du fichier, et la catégorie de chaque
    propriété rangée (propriété → slug de catégorie)."""

    categories: list[Category] = field(default_factory=list)
    assigned: dict[str, str] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.categories or self.assigned)

    def payload(self) -> dict[str, Any]:
        return {
            "categories": [c.payload() for c in self.categories],
            "properties": dict(self.assigned),
        }


def _unreadable(detail: str) -> CartographieError:
    return CartographieError("type_extend_unreadable", detail=detail)


def parse_categories(data: Mapping[str, Any]) -> TypeCategories:
    """Les catégories du contenu (déjà lu) d'un fichier d'extension. Une forme
    illisible lève « type_extend_unreadable » en nommant l'endroit ; une
    catégorie ou une propriété inconnue ne l'est pas (check_categories)."""
    raw = data.get(CATEGORIES_KEY) or []
    if not isinstance(raw, list):
        raise _unreadable(f"{CATEGORIES_KEY} : liste attendue")
    categories: list[Category] = []
    for item in raw:
        slug = item.get("slug") if isinstance(item, dict) else None
        label = item.get("libelle") if isinstance(item, dict) else None
        if not isinstance(slug, str) or not isinstance(label, str):
            raise _unreadable(f"{CATEGORIES_KEY} : catégorie illisible")
        categories.append(Category(slug, label))
    props = data.get(PROPERTIES_KEY) or {}
    if not isinstance(props, dict):
        raise _unreadable(f"{PROPERTIES_KEY} : dictionnaire attendu")
    assigned: dict[str, str] = {}
    for name, settings in props.items():
        if not isinstance(name, str) or not isinstance(settings, dict):
            raise _unreadable(f"{PROPERTIES_KEY} : {name} illisible")
        value = settings.get(CATEGORY_KEY)
        if value is None:
            continue
        if not isinstance(value, str):
            raise _unreadable(f"{PROPERTIES_KEY}.{name}.{CATEGORY_KEY} : texte attendu")
        assigned[name] = value
    return TypeCategories(categories, assigned)


def categories_sections(
    cats: TypeCategories, settings: Mapping[str, Mapping[str, Any]] | None = None
) -> dict[str, Any]:
    """Les deux sections du fichier d'extension ; None retire une section vide. Dans
    `proprietes`, seule la clé `categorie` est écrite : les autres réglages d'une
    propriété (`settings`, ticket 675c2a5a) restent. Les propriétés rangées suivent
    l'ordre de leurs catégories puis le nom : même contenu, mêmes octets."""
    order = {c.slug: i for i, c in enumerate(cats.categories)}
    names = sorted(cats.assigned, key=lambda n: (order.get(cats.assigned[n], len(order)), n))
    merged = with_key(settings or {}, CATEGORY_KEY, cats.assigned, names)
    return {
        CATEGORIES_KEY: [c.document() for c in cats.categories] or None,
        PROPERTIES_KEY: properties_section(merged),
    }


def check_categories(where: str, added: Iterable[str], cats: TypeCategories) -> list[Problem]:
    """Les problèmes des catégories d'un type, rangés sous le fichier d'extension
    (`where`), la propriété (ou la catégorie) en cause dans `field`. `added` : les
    propriétés ajoutées du type, seules à pouvoir être rangées."""
    problems: list[Problem] = []
    seen: set[str] = set()
    for c in cats.categories:
        if c.slug in seen:
            problems.append(Problem(where, "category_duplicate", c.slug, field=c.slug))
        elif not is_valid_slug(c.slug):
            problems.append(Problem(where, "category_slug_invalid", c.slug, field=c.slug))
        elif not c.label.strip():
            problems.append(Problem(where, "category_label_missing", c.slug, field=c.slug))
        seen.add(c.slug)
    props = set(added)
    for name, slug in cats.assigned.items():
        if name not in props:
            problems.append(Problem(where, "category_property_unknown", slug, field=name))
        elif slug not in seen:
            problems.append(Problem(where, "category_unknown", slug, field=name))
    return sorted(set(problems))


def cleaned(
    cats: TypeCategories, added: Iterable[str], renames: Mapping[str, str] | None = None
) -> TypeCategories:
    """Les catégories après un enregistrement du type : une propriété renommée garde
    sa catégorie (ticket 859579bb) ; l'entrée d'une propriété retirée, ou qui cite
    une catégorie inexistante, disparaît (critères 5 et 6)."""
    renames = renames or {}
    props = set(added)
    known = {c.slug for c in cats.categories}
    assigned = {}
    for name, slug in cats.assigned.items():
        name = renames.get(name, name)
        if name in props and slug in known:
            assigned[name] = slug
    return TypeCategories(list(cats.categories), assigned)


def refuse_invalid(where: str, added: Iterable[str], cats: TypeCategories) -> None:
    """Refuse des catégories envoyées par l'écran qui ne tiennent pas : slug
    invalide ou en double, libellé vide, propriété rangée dans une catégorie
    inconnue. Une propriété absente du type n'est pas un refus : son entrée est
    simplement retirée (cleaned)."""
    problems = [
        p for p in check_categories(where, added, cats) if p.code != "category_property_unknown"
    ]
    if problems:
        raise CartographieError("type_categories_invalid", problems=problems)
