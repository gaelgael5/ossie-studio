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
cite l'objet à l'autre bout, par son nom, en lien vers sa page, puis les propriétés
cochées et renseignées de la relation (ticket 6991e1d8, Gael le 11/12/2026 : « je veux
choisir les propriétés du flux que je veux afficher dans la fiche ») :
`- [CRM](…) — Protocole : REST ; Fréquence : quotidienne`. Sans propriété renseignée, la
ligne est le lien seul, comme avant ce ticket. Un objet relié plusieurs fois par la même
case n'apparaît qu'une fois tant que ses lignes sont identiques ; deux relations aux
propriétés écrites différentes donnent deux lignes. Une relation dont l'autre bout est
introuvable est ignorée (signalée par la lecture de la cartographie) ; les lignes sont
rangées par nom, puis par clé. **Plafond** (décision de Gael du
11/12/2026) : une section cite au plus le plafond du gabarit (200 lignes par défaut), les
premières dans cet ordre, puis dit en clair combien de liens ne sont pas affichés. **Même
entrée, même fichier à l'octet près** : les fiches sont committées, et on ne réécrit une
fiche que si son contenu change.

Le lien d'un objet est fourni par l'appelant (`Linker`) : le chemin de sa page, sans le site
ni l'espace (`page_links.carto_object_path`)."""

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
from ossie_studio.cartographie.model import FLOW_CONTRACTS, CartoObject, is_empty, object_ref
from ossie_studio.cartographie.object_columns import linked_labels
from ossie_studio.cartographie.object_links import CONTRACT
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
    # Les propriétés du type de relation, dans l'ordre du schéma (ticket 6991e1d8). Dans
    # le `payload`, que la publication compare pour savoir si l'arbre d'un type a bougé : une
    # propriété ajoutée au flux, ou renommée, recalcule les fiches qui citent des flux.
    properties: tuple[TreeProperty, ...] = ()

    def payload(self) -> dict[str, Any]:
        return {
            **self.case.payload(),
            "titre_relation": self.relation_title,
            "titre_calcule": self.computed_title,
            "proprietes": [p.payload() for p in self.properties],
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
        return Seen(
            tuple(p.name for p in self.properties),
            tuple(c.case for c in self.cases),
            tuple(
                (c.case, tuple(p.name for p in c.properties)) for c in self.cases if c.properties
            ),
        )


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
    properties = _tree_properties(space, slug, cat)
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
        relation_properties = _tree_properties(space, relation, cat)
        for direction, permitted in ((OUTGOING, outgoing), (INCOMING, incoming)):
            if relation in permitted:
                case = Case(relation, direction)
                cases.append(
                    TreeCase(
                        case,
                        title,
                        computed_title(title, verbs, direction),
                        relation_properties,
                    )
                )
    return TypeTree(slug, properties, tuple(cases))


# Les contrats liés à un objet (ticket 0318d40d) : ils ont quitté les propriétés du flux
# pour l'annexe des liens, mais la fiche les écrit toujours, au même rang (avant les
# propriétés) et sous le même nom, que les gabarits déjà réglés retrouvent.
_CONTRACTS = "Contrats"


def _tree_properties(space: Cartographie, slug: str, cat: Catalog) -> tuple[TreeProperty, ...]:
    """Les propriétés d'un type (attributs ArchiMate puis ajoutées, dans l'ordre du schéma),
    avec leur libellé ; d'abord ses contrats liés, si son type permet d'en lier."""
    schemas = space.type_properties(slug, cat)
    found = tuple(TreeProperty(name, _label(name, schema)) for name, schema in schemas.items())
    if CONTRACT in space.allowed_links.get(slug, ()) and FLOW_CONTRACTS not in schemas:
        return (TreeProperty(FLOW_CONTRACTS, _CONTRACTS), *found)
    return found


def _value(space: Cartographie, obj: CartoObject, name: str) -> Any:
    """La valeur d'une propriété de l'arbre : celle de l'objet, ou ses contrats liés."""
    if name in obj.properties or name != FLOW_CONTRACTS:
        return obj.properties.get(name)
    links = space.object_links.get(obj.ref)
    return [dict(c) for c in links.contracts] if links is not None else None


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


def _neighbours(
    space: Cartographie, obj: CartoObject
) -> dict[Case, list[tuple[CartoObject, CartoObject]]]:
    """Par case, les relations de l'objet et l'objet à leur autre bout : (autre bout,
    relation). Les propriétés de la relation viennent de la cartographie déjà lue (une
    relation est un objet de `space.objects`) : aucun fichier relu par fiche (condition
    d'arrêt du ticket 6991e1d8)."""
    out: dict[Case, list[tuple[CartoObject, CartoObject]]] = {}
    for ref in space.users(obj.ref):
        relation = space.objects[ref][1]
        source, target = space.ends(relation)
        for end, other, direction in ((source, target, OUTGOING), (target, source, INCOMING)):
            if end != obj.ref or other is None or other not in space.objects:
                continue
            out.setdefault(Case(relation.type, direction), []).append(
                (space.objects[other][1], relation)
            )
    return out


def _relation_suffix(
    space: Cartographie,
    relation: CartoObject,
    item: TreeCase,
    gabarit: Gabarit,
    schemas: Mapping[str, object],
) -> str:
    """Ce qui suit le lien sur une ligne de section (ticket 6991e1d8) : les propriétés
    cochées et renseignées de la relation, dans l'ordre du schéma, « libellé : valeur »
    séparées par « ; », après un tiret cadratin ; vide sans aucune, pour que la ligne reste
    le lien seul, à l'octet près (le ticket interdit de changer le rendu des fiches sans
    propriété de relation renseignée). La valeur est rendue comme celle d'une propriété de
    l'objet (libellé d'une valeur énumérée, oui / non…) ; liée à un référentiel qui a un
    label, c'est le label qui s'écrit (critère 7), lu dans les référentiels que la lecture de
    la cartographie a déjà chargés."""
    labels: dict[str, str] | None = None
    parts: list[str] = []
    for prop in item.properties:
        if not gabarit.is_checked_relation_property(item.case, prop.name):
            continue
        value = _value(space, relation, prop.name)
        if is_empty(value):
            continue
        if labels is None:
            labels = linked_labels(space, relation)
        label = labels.get(prop.name)
        text = _one_line(label) if label else format_value(value, schemas.get(prop.name))
        if text:
            parts.append(f"{_one_line(prop.label)} : {text}")
    return f" — {' ; '.join(parts)}" if parts else ""


def _rows(
    space: Cartographie,
    pairs: list[tuple[CartoObject, CartoObject]],
    item: TreeCase,
    gabarit: Gabarit,
    link: Linker,
) -> list[str]:
    """Les lignes d'une section, rangées par nom, clé et type de l'objet cité, puis par ce
    qui suit le lien. Une ligne identique n'est écrite qu'une fois : un objet relié deux fois
    sans propriété écrite reste cité une fois, comme avant le ticket 6991e1d8 ; deux flux
    vers le même objet aux protocoles différents donnent deux lignes, pour ne perdre aucune
    des deux valeurs (choix fait seul, à confirmer par Gael)."""
    schemas = space.type_properties(item.case.relation)
    found: dict[tuple[str, str], tuple[CartoObject, str]] = {}
    for other, relation in pairs:
        suffix = _relation_suffix(space, relation, item, gabarit, schemas)
        found.setdefault((other.ref, suffix), (other, suffix))
    ordered = sorted(
        found.values(),
        key=lambda found: (_display(found[0]).casefold(), found[0].key, found[0].type, found[1]),
    )
    return [_line(other, link) + suffix for other, suffix in ordered]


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
        and not is_empty(value := _value(space, obj, prop.name))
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
        lines = _rows(space, related, item, gabarit, link)
        rows = "\n".join(lines[: gabarit.cap])
        if len(lines) > gabarit.cap:
            rows += "\n\n" + _hidden(len(lines) - gabarit.cap, gabarit.cap)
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
