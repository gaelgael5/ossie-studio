"""Le calcul de la fiche Markdown d'un objet à partir d'un gabarit, et son aperçu (epic
bc81f597 « Producteurs de contenu », ticket 5e7cb508). Le format du gabarit et
l'emplacement des fiches : `gabarits.py`.

**L'arbre d'un type** (`type_tree`) : ce qu'un gabarit peut contenir, calculé à chaque
lecture — les propriétés du type (attributs ArchiMate puis propriétés ajoutées, dans
l'ordre du schéma) et, pour chaque type de relation de l'espace (par libellé), une case
« l'objet est la source » si la règle effective (celle de la page « Liaisons » :
ArchiMate, moins les couples désactivés, plus les couples ajoutés) permet ce type de
relation depuis ce type vers au moins un type de l'espace, et une case « l'objet est la
cible » si elle le permet vers ce type depuis au moins un type. **Un seul niveau**
(Gael) : on ne suit jamais les relations de l'objet relié.

Le titre calculé d'une case est le libellé du type de relation et son verbe lu dans ce
sens (« Flux : transmet à », « Flux : reçoit de ») ; quand les deux sens se lisent pareil
(l'association), le sens est ajouté pour que les deux titres diffèrent. Il est écrit dans
la fiche, donc dans la langue des données (le libellé du type, saisi dans l'espace, et le
verbe du catalogue ArchiMate, en français) et jamais dans celle de qui publie : la même
cartographie doit rendre le même fichier, quel que soit l'écran d'où part la publication.

**Le corps de la fiche** (`render_fiche`), dans l'ordre : l'en-tête (`fiche_header`), le
titre (nom de l'objet et libellé de son type), la documentation, les propriétés cochées
qui ont une valeur (« libellé : valeur »), la source et la cible d'une relation, puis une
section par case cochée qui a au moins un objet relié, dans l'ordre de l'arbre. Une ligne
cite l'objet à l'autre bout, par son nom, en lien vers sa page, sans propriété de la
relation (Gael) ; un objet relié plusieurs fois par la même case n'apparaît qu'une fois ;
une relation dont l'autre bout est introuvable est ignorée (signalée par la lecture de la
cartographie) ; les lignes sont rangées par nom, puis par clé. **Plafond** (décision de Gael du
11/12/2026) : une section cite au plus le plafond du gabarit (200 lignes par défaut), les
premières dans cet ordre, puis dit en clair combien de liens ne sont pas affichés. **Même
entrée, même fichier à l'octet près** : les fiches sont committées, et on ne réécrit une
fiche que si son contenu change.

Le lien d'un objet est fourni par l'appelant (`Linker`), qui connaît l'adresse publique
de l'application et l'espace (`page_links.page_url`, comme `get_document_url`)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.gabarits import (
    INCOMING,
    OUTGOING,
    Case,
    Gabarit,
    Seen,
    fiche_header,
    fiche_path_of,
    producing,
)
from ossie_studio.cartographie.model import CartoObject, is_empty, object_ref
from ossie_studio.cartographie.space import Cartographie, save_gabarits

# Le lien vers la page d'un objet dans l'application.
Linker = Callable[[CartoObject], str]

# Le sens ajouté au titre calculé quand les deux sens d'une relation se lisent pareil.
_DIRECTION_WORDS = {OUTGOING: "l'objet est la source", INCOMING: "l'objet est la cible"}
_YES, _NO = "oui", "non"
_SOURCE, _TARGET = "Source", "Cible"

# Estimation de la taille d'un texte en tokens : un token pour quatre caractères, l'ordre
# de grandeur courant pour un texte en langue naturelle. Une estimation, pas un compte : le
# découpage exact dépend du modèle qui lira la fiche.
_CHARS_PER_TOKEN = 4


@dataclass(frozen=True)
class TreeProperty:
    """Une propriété de l'arbre d'un type : son nom et son libellé."""

    name: str
    label: str

    def payload(self) -> dict[str, str]:
        return {"nom": self.name, "libelle": self.label}


@dataclass(frozen=True)
class TreeCase:
    """Une case de relation de l'arbre : la case, le libellé de son type de relation et son
    titre calculé."""

    case: Case
    relation_title: str
    computed_title: str

    def payload(self) -> dict[str, str]:
        return {
            **self.case.payload(),
            "titre_relation": self.relation_title,
            "titre_calcule": self.computed_title,
        }


@dataclass(frozen=True)
class TypeTree:
    """L'arbre d'un type : ce qu'un gabarit de ce type peut contenir."""

    type: str
    properties: tuple[TreeProperty, ...]
    cases: tuple[TreeCase, ...]

    def payload(self) -> dict[str, Any]:
        return {
            "proprietes": [p.payload() for p in self.properties],
            "relations": [c.payload() for c in self.cases],
        }

    def seen(self) -> Seen:
        """L'arbre tel qu'il est, à enregistrer dans `vus` au réglage d'un gabarit."""
        return Seen(tuple(p.name for p in self.properties), tuple(c.case for c in self.cases))


def computed_title(relation_title: str, verbs: tuple[str, str], direction: str) -> str:
    """Le titre calculé d'une case : le libellé du type de relation et son verbe dans ce
    sens ; le sens en plus quand les deux verbes sont pareils (ou absents)."""
    out, inc = verbs
    verb = out if direction == OUTGOING else inc
    words = _DIRECTION_WORDS[direction]
    if not verb:
        return f"{relation_title} ({words})"
    if out == inc:
        return f"{relation_title} : {verb} ({words})"
    return f"{relation_title} : {verb}"


def _label(name: str, schema: object) -> str:
    title = schema.get("title") if isinstance(schema, Mapping) else None
    return title if isinstance(title, str) and title.strip() else name


def type_tree(space: Cartographie, slug: str, cat: Catalog | None = None) -> TypeTree:
    """L'arbre d'un type de l'espace. Type inconnu : refus `type_not_found`."""
    cat = cat or catalog()
    if slug not in space.types:
        raise CartographieError("type_not_found", status=404, slug=slug)
    properties = tuple(
        TreeProperty(name, _label(name, schema))
        for name, schema in space.type_properties(slug, cat).items()
    )
    outgoing: set[str] = set()
    incoming: set[str] = set()
    for other in space.types:
        outgoing.update(space.effective(slug, other, cat))
        incoming.update(space.effective(other, slug, cat))
    cases: list[TreeCase] = []
    for relation in space.relation_type_slugs(cat):
        rtype = space.types[relation]
        base = cat.get(rtype.archimate)
        verbs = base.verbs if base is not None else ("", "")
        title = rtype.title or relation
        for direction, permitted in ((OUTGOING, outgoing), (INCOMING, incoming)):
            if relation in permitted:
                case = Case(relation, direction)
                cases.append(TreeCase(case, title, computed_title(title, verbs, direction)))
    return TypeTree(slug, properties, tuple(cases))


# --- Le corps de la fiche ----------------------------------------------------------------


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _number(value: float) -> str:
    return str(int(value)) if math.isfinite(value) and value.is_integer() else repr(value)


def format_value(value: Any, schema: object = None) -> str:
    """Une valeur de propriété sur une ligne : une valeur énumérée par son libellé, un
    booléen en oui / non, un nombre entier sans décimale, une liste séparée par des
    virgules, un objet en « clé : valeur »."""
    spec: Mapping[str, Any] = schema if isinstance(schema, Mapping) else {}
    if isinstance(value, bool):
        return _YES if value else _NO
    if isinstance(value, float):
        return _number(value)
    if isinstance(value, list):
        items = spec.get("items")
        return ", ".join(format_value(v, items) for v in value if not is_empty(v))
    if isinstance(value, Mapping):
        fields = spec.get("properties")
        fields = fields if isinstance(fields, Mapping) else {}
        return ", ".join(
            f"{_one_line(str(k))}: {format_value(v, fields.get(k))}"
            for k, v in value.items()
            if not is_empty(v)
        )
    labels = spec.get("x-labels")
    if isinstance(labels, Mapping) and isinstance(value, str) and value in labels:
        return _one_line(str(labels[value]))
    return _one_line(str(value))


def _link_text(text: str) -> str:
    """Le texte d'un lien Markdown : sur une ligne, crochets et barre oblique inverse
    échappés (un nom « Outil [v2] » ne ferme pas le lien)."""
    return _one_line(text).replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _display(obj: CartoObject) -> str:
    return _one_line(obj.name) or obj.key


def _line(obj: CartoObject, link: Linker) -> str:
    return f"- [{_link_text(_display(obj))}]({link(obj)})"


def _neighbours(space: Cartographie, obj: CartoObject) -> dict[Case, dict[str, CartoObject]]:
    """Les objets à l'autre bout des relations de l'objet, par case (dédoublonnés)."""
    out: dict[Case, dict[str, CartoObject]] = {}
    for ref in space.users(obj.ref):
        relation = space.objects[ref][1]
        source, target = space.ends(relation)
        for end, other, direction in ((source, target, OUTGOING), (target, source, INCOMING)):
            if end != obj.ref or other is None or other not in space.objects:
                continue
            out.setdefault(Case(relation.type, direction), {})[other] = space.objects[other][1]
    return out


def _sorted(objects: Mapping[str, CartoObject]) -> list[CartoObject]:
    return sorted(objects.values(), key=lambda o: (_display(o).casefold(), o.key, o.type))


def _hidden(count: int, cap: int) -> str:
    """La phrase qui suit une section coupée au plafond : combien de liens n'y sont pas."""
    if count == 1:
        return f"… et 1 autre lien non affiché (au plus {cap} par section)."
    return f"… et {count} autres liens non affichés (au plus {cap} par section)."


def render_fiche(
    space: Cartographie,
    obj: CartoObject,
    gabarit: Gabarit,
    tree: TypeTree,
    link: Linker,
) -> str:
    """Le texte de la fiche de l'objet `obj` pour un gabarit, selon l'arbre de son type.
    Déterministe : même entrée, même texte."""
    ctype = space.types.get(obj.type)
    type_title = (ctype.title if ctype is not None else "") or obj.type
    blocks = [f"# {_display(obj)} ({_one_line(type_title)})"]
    documentation = obj.documentation.strip()
    if documentation:
        blocks.append(documentation)
    schemas = space.type_properties(obj.type)
    lines = [
        f"- {_one_line(prop.label)} : {text}"
        for prop in tree.properties
        if gabarit.is_checked_property(prop.name)
        and not is_empty(value := obj.properties.get(prop.name))
        and (text := format_value(value, schemas.get(prop.name)))
    ]
    if lines:
        blocks.append("\n".join(lines))
    if obj.is_relation:
        ends = [
            f"- {word} : {_line(space.objects[end][1], link).removeprefix('- ')}"
            for word, end in zip((_SOURCE, _TARGET), space.ends(obj), strict=True)
            if end is not None and end in space.objects
        ]
        if ends:
            blocks.append("\n".join(ends))
    neighbours = _neighbours(space, obj)
    for item in tree.cases:
        related = neighbours.get(item.case)
        if not related or not gabarit.is_checked(item.case):
            continue
        title = gabarit.title_of(item.case) or item.computed_title
        ordered = _sorted(related)
        rows = "\n".join(_line(o, link) for o in ordered[: gabarit.cap])
        if len(ordered) > gabarit.cap:
            rows += "\n\n" + _hidden(len(ordered) - gabarit.cap, gabarit.cap)
        blocks.append(f"## {title}\n\n{rows}")
    header = fiche_header(obj.type, obj.key, gabarit.name)
    return header + "\n\n".join(blocks) + "\n"


def estimate_tokens(text: str) -> int:
    """La taille estimée d'un texte en tokens (voir `_CHARS_PER_TOKEN`)."""
    return math.ceil(len(text) / _CHARS_PER_TOKEN)


def saved_gabarit(space: Cartographie, slug: str, name: str) -> Gabarit:
    """Le gabarit enregistré `name` du type `slug`, parmi ceux qui produisent des fiches.
    Absent : refus `gabarit_not_found`."""
    for item in producing(space.gabarits.get(slug, [])):
        if item.name == name:
            return item
    raise CartographieError("gabarit_not_found", status=404, slug=slug, name=name)


def fiche_preview(
    space: Cartographie,
    slug: str,
    key: str,
    name: str,
    draft: Gabarit | None,
    link: Linker,
    cat: Catalog | None = None,
) -> dict[str, Any]:
    """L'aperçu de la fiche de l'objet `key` du type `slug` : le gabarit enregistré `name`,
    ou `draft` (en cours de saisie, déjà vérifié par l'appelant). Rend le chemin de la
    fiche, son texte et sa taille estimée en tokens. Type, objet ou gabarit inconnu : refus
    nommé (`type_not_found`, `object_not_found`, `gabarit_not_found`)."""
    tree = type_tree(space, slug, cat)
    found = space.objects.get(object_ref(slug, key))
    if found is None:
        raise CartographieError("object_not_found", status=404, key=key)
    gabarit = draft if draft is not None else saved_gabarit(space, slug, name)
    path, obj = found
    text = render_fiche(space, obj, gabarit, tree, link)
    return {
        "chemin": fiche_path_of(path, gabarit.name),
        "fiche": text,
        "tokens": estimate_tokens(text),
    }


def save_gabarit_settings(
    root: Path, slug: str, items: list[Gabarit], cat: Catalog | None = None
) -> None:
    """Enregistre les gabarits d'un type depuis son onglet (ticket 28c8d16b) : comme
    `space.save_gabarits`, avec l'arbre du type d'aujourd'hui dans `vus` de chaque gabarit
    réglé."""
    cat = cat or catalog()
    save_gabarits(root, slug, items, cat, seen_of=lambda space: type_tree(space, slug, cat).seen())
