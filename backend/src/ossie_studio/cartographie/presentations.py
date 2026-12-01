"""Présentation des objets reliés dans la fiche d'un objet (ticket 2db5c355, Gael :
« dans une chaîne de valeur je voudrais pouvoir voir les étapes de la chaîne de valeur
comme une suite de chevrons, l'ordre étant défini par une propriété dans l'objet de la
relation »).

Réglée par type, dans la section `presentations` du fichier d'extension (réglages
d'Ossie à côté du type, pas dans son JSON Schema). Chaque entrée dit comment montrer
les objets reliés par un type de relation :

- `format` : `chevrons` (seul format pour l'instant ; la liste en accueillera d'autres) ;
- `relation` : slug du type de relation ;
- `sens` : `sortantes` (l'objet est la source : une chaîne de valeur « se compose de »
  ses étapes) ou `entrantes` ;
- `ordre` : propriété ajoutée du type de relation qui range les objets ; vide : par nom ;
- `ordre_sur` : `relation` (défaut : la propriété est celle du type de relation) ou
  `objet` (une propriété de l'objet relié, Gael : « j'ai ajouté une propriété sortValue
  dans l'objet target ») ;
- `objets` : types des objets reliés à montrer (ticket f827943f, Gael : « un filtre sur
  les objets en plus du type de relation ») ; absente ou vide : tous ;
- `titre` : titre du bloc dans la fiche (ticket 99ea4fc6, Gael : « la possibilité de
  mettre un titre au bloc ») ; absent : le titre du type de relation ;
- `colonnes` (format `tableau` seulement, ticket af5d4f3e) : liste ordonnée de
  `{sur: relation|objet, propriete}` ; le nom de l'objet relié est toujours la première
  colonne et n'y figure pas. Sur une présentation `chevrons`, elle est ignorée à la
  lecture et jamais écrite ;
- `profondeur` (format `arbre` seulement, ticket 1b8195c5) : nombre de niveaux suivis
  depuis l'objet de la fiche, de 1 à 5, 3 si absente. Ignorée sur les autres formats ;
- `etiquettes` (formats `arbre` et `capacites`, ticket 1fb8fac3) : 0 à 2 entrées
  `{relation, sens, objets}`, une deuxième et une troisième relation montrées en
  étiquettes sur chaque nœud (« les applications qui supportent une sous-capacité ») ;
- `texte_sans_etiquette` (format `capacites` seulement, ticket 92014f4f) : le texte
  d'une carte sans étiquette, 80 caractères au plus ; absent : « en amélioration
  continue » (texte de l'écran). La carte de capacités suit toujours deux niveaux.

L'écran calcule l'affichage à partir des relations de la fiche (elles portent déjà
leurs propriétés) : rien n'est calculé ici, seul le réglage est lu, contrôlé et écrit.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ossie_studio.cartographie.errors import CartographieError

PRESENTATIONS_KEY = "presentations"
CHEVRONS = "chevrons"
TABLE = "tableau"
TREE = "arbre"
CAPABILITIES = "capacites"
TREEMAP = "treemap"
FORMATS = (CHEVRONS, TABLE, TREE, CAPABILITIES, TREEMAP)
# Les formats qui portent des étiquettes (construits en arbre par le serveur).
TREE_FORMATS = (TREE, CAPABILITIES)
# Les formats construits en arbre par le serveur.
BUILT_FORMATS = (TREE, CAPABILITIES, TREEMAP)
# La carte de capacités (colonnes, cartes) et le treemap (blocs, blocs imbriqués) : deux
# niveaux.
TWO_LEVELS = (CAPABILITIES, TREEMAP)
CAPABILITIES_DEPTH = 2
# Le texte d'un élément vide (carte sans étiquette, bloc sans valeur), par format : il
# tient sur une ligne de carte ou de bloc.
EMPTY_TEXT_KEYS = {CAPABILITIES: "texte_sans_etiquette", TREEMAP: "texte_sans_valeur"}
MAX_EMPTY_TEXT = 80
# La taille des blocs d'un treemap : le nombre d'objets reliés, ou une propriété.
SIZE_COUNT = "nombre"
SIZE_PROPERTY = "propriete"
SIZE_SOURCES = (SIZE_COUNT, SIZE_PROPERTY)
NUMERIC_TYPES = ("integer", "number")
DIRECTIONS = ("sortantes", "entrantes")
ORDER_SOURCES = ("relation", "objet")
# Au-delà, la fiche devient une pile de bandeaux.
MAX_PRESENTATIONS = 5
# Le titre tient sur la ligne d'en-tête du bloc.
MAX_TITLE = 80
# Au-delà, le tableau ne se lit plus dans la largeur d'une fiche.
MAX_COLUMNS = 10
# Profondeur d'un arbre : 3 niveaux si elle n'est pas réglée, 5 au plus (Gael).
DEFAULT_DEPTH = 3
MAX_DEPTH = 5
# Étiquettes d'un arbre : une deuxième et une troisième relation, facultative (Gael).
MAX_TREE_LABELS = 2


@dataclass(frozen=True)
class TreeLabel:
    """Une relation montrée en étiquettes sur chaque nœud d'un arbre. `color_by` (carte
    de capacités, ticket 91a0bb9c) : la propriété des objets étiquetés qui choisit la
    couleur de leur étiquette."""

    relation: str
    direction: str = "sortantes"
    objects: tuple[str, ...] = ()
    color_by: str = ""

    def payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {"relation": self.relation, "sens": self.direction}
        if self.objects:
            out["objets"] = list(self.objects)
        if self.color_by:
            out["couleur_par"] = self.color_by
        return out


@dataclass(frozen=True)
class Column:
    """Une colonne d'un tableau : une propriété de la relation ou de l'objet relié."""

    on: str
    property: str

    def payload(self) -> dict[str, str]:
        return {"sur": self.on, "propriete": self.property}


@dataclass(frozen=True)
class Size:
    """La taille d'un bloc du deuxième niveau d'un treemap (ticket faf9d73f) : le nombre
    d'objets qui lui sont reliés par une relation (mêmes règles qu'une entrée
    d'`etiquettes`), ou la valeur d'une propriété numérique de l'objet."""

    by: str
    relation: str = ""
    direction: str = "sortantes"
    objects: tuple[str, ...] = ()
    property: str = ""

    def payload(self) -> dict[str, Any]:
        if self.by == SIZE_PROPERTY:
            return {"selon": self.by, "propriete": self.property}
        out: dict[str, Any] = {"selon": self.by, "relation": self.relation, "sens": self.direction}
        if self.objects:
            out["objets"] = list(self.objects)
        return out


@dataclass(frozen=True)
class Presentation:
    format: str
    relation: str
    direction: str = "sortantes"
    order: str = ""
    objects: tuple[str, ...] = ()
    order_on: str = "relation"
    title: str = ""
    columns: tuple[Column, ...] = ()
    depth: int | None = None
    tree_labels: tuple[TreeLabel, ...] = ()
    # Carte de capacités : `texte_sans_etiquette` ; treemap : `texte_sans_valeur`.
    empty_text: str = ""
    size: Size | None = None
    # Treemap (ticket 9c0553e1) : la propriété des objets du deuxième niveau qui choisit
    # la couleur de leur bloc.
    color_by: str = ""

    @property
    def tree_depth(self) -> int:
        """La profondeur effective : celle réglée d'un arbre (sinon `DEFAULT_DEPTH`) ;
        deux niveaux pour une carte de capacités et un treemap."""
        if self.format in TWO_LEVELS:
            return CAPABILITIES_DEPTH
        return self.depth if self.depth is not None else DEFAULT_DEPTH

    def payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "format": self.format,
            "relation": self.relation,
            "sens": self.direction,
        }
        if self.order:
            out["ordre"] = self.order
            if self.order_on != "relation":
                out["ordre_sur"] = self.order_on
        if self.objects:
            out["objets"] = list(self.objects)
        if self.title:
            out["titre"] = self.title
        if self.format == TABLE and self.columns:
            out["colonnes"] = [column.payload() for column in self.columns]
        if self.format == TREE and self.depth is not None:
            out["profondeur"] = self.depth
        if self.format in TREE_FORMATS and self.tree_labels:
            out["etiquettes"] = [label.payload() for label in self.tree_labels]
        if self.format == TREEMAP and self.size is not None:
            out["taille"] = self.size.payload()
        if self.format == TREEMAP and self.color_by:
            out["couleur_par"] = self.color_by
        if self.format in EMPTY_TEXT_KEYS and self.empty_text:
            out[EMPTY_TEXT_KEYS[self.format]] = self.empty_text
        return out


def parse_presentations(data: Mapping[str, Any]) -> list[Presentation]:
    """La section `presentations` du fichier d'extension (déjà lu). Illisible :
    CartographieError « type_extend_unreadable »."""
    raw = data.get(PRESENTATIONS_KEY)
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CartographieError(
            "type_extend_unreadable", detail=f"{PRESENTATIONS_KEY} : liste attendue"
        )
    out: list[Presentation] = []
    for index, entry in enumerate(raw):
        fields = (
            [entry.get(k, d) for k, d in (("format", None), ("relation", None),
                                          ("sens", "sortantes"), ("ordre", ""))]
            if isinstance(entry, dict)
            else [None]
        )  # fmt: skip
        objects = entry.get("objets") or [] if isinstance(entry, dict) else []
        order_on = entry.get("ordre_sur", "relation") if isinstance(entry, dict) else None
        title = entry.get("titre", "") if isinstance(entry, dict) else None
        columns = _parse_columns(entry.get("colonnes") if isinstance(entry, dict) else None)
        depth = entry.get("profondeur") if isinstance(entry, dict) else None
        depth_ok = depth is None or (isinstance(depth, int) and not isinstance(depth, bool))
        labels = _parse_tree_labels(entry.get("etiquettes") if isinstance(entry, dict) else None)
        key = EMPTY_TEXT_KEYS.get(str(fields[0]), "")
        empty_text = entry.get(key, "") if isinstance(entry, dict) and key else ""
        size = _parse_size(entry.get("taille") if isinstance(entry, dict) else None)
        color_by = entry.get("couleur_par") or "" if isinstance(entry, dict) else ""
        if (
            columns is None
            or size is False
            or not isinstance(color_by, str)
            or not isinstance(empty_text, str)
            or labels is None
            or not depth_ok
            or not all(isinstance(f, str) for f in [*fields, order_on, title])
            or not (isinstance(objects, list) and all(isinstance(o, str) for o in objects))
        ):
            raise CartographieError(
                "type_extend_unreadable", detail=f"{PRESENTATIONS_KEY}[{index}] illisible"
            )
        fmt, relation, direction, order = (str(f) for f in fields)
        out.append(
            Presentation(
                fmt,
                relation,
                direction,
                order,
                tuple(objects),
                str(order_on),
                str(title),
                columns if fmt == TABLE else (),
                depth if fmt == TREE else None,
                labels if fmt in TREE_FORMATS else (),
                str(empty_text),
                size if fmt == TREEMAP and isinstance(size, Size) else None,
                str(color_by) if fmt == TREEMAP else "",
            )
        )
    return out


def is_numeric_schema(schema: Any) -> bool:
    """Une propriété est-elle un nombre dans son schéma (`integer`, `number`, seuls ou
    avec `null`) ?"""
    kind = schema.get("type") if isinstance(schema, dict) else None
    kinds = kind if isinstance(kind, list) else [kind]
    return any(k in NUMERIC_TYPES for k in kinds)


def _parse_size(raw: Any) -> Size | bool | None:
    """La taille d'un treemap (absente : None) ; False si illisible."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        return False
    by = raw.get("selon")
    relation = raw.get("relation", "")
    direction = raw.get("sens", "sortantes")
    objects = raw.get("objets") or []
    prop = raw.get("propriete", "")
    if not (
        all(isinstance(v, str) for v in (by, relation, direction, prop))
        and isinstance(objects, list)
        and all(isinstance(o, str) for o in objects)
    ):
        return False
    return Size(str(by), str(relation), str(direction), tuple(objects), str(prop))


def _parse_tree_labels(raw: Any) -> tuple[TreeLabel, ...] | None:
    """Les étiquettes d'un arbre (absentes : aucune) ; None si illisibles."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        return None
    labels: list[TreeLabel] = []
    for entry in raw:
        if not isinstance(entry, dict):
            return None
        relation = entry.get("relation")
        direction = entry.get("sens", "sortantes")
        objects = entry.get("objets") or []
        color_by = entry.get("couleur_par") or ""
        if not (
            isinstance(relation, str)
            and isinstance(direction, str)
            and isinstance(objects, list)
            and all(isinstance(o, str) for o in objects)
            and isinstance(color_by, str)
        ):
            return None
        labels.append(TreeLabel(relation, direction, tuple(objects), color_by))
    return tuple(labels)


def _parse_columns(raw: Any) -> tuple[Column, ...] | None:
    """Les colonnes d'une entrée (absentes : aucune) ; None si illisibles."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        return None
    columns: list[Column] = []
    for entry in raw:
        on = entry.get("sur") if isinstance(entry, dict) else None
        prop = entry.get("propriete") if isinstance(entry, dict) else None
        if not isinstance(on, str) or not isinstance(prop, str):
            return None
        columns.append(Column(on, prop))
    return tuple(columns)


def presentations_section(items: Iterable[Presentation]) -> list[dict[str, Any]] | None:
    """La section à écrire, dans l'ordre (None : retirée)."""
    return [item.payload() for item in items] or None


def check_presentations(
    items: list[Presentation],
    relation_properties: Mapping[str, Iterable[str]],
    object_types: Iterable[str] = (),
    object_properties: Mapping[str, Iterable[str]] | None = None,
    numeric_properties: Mapping[str, Iterable[str]] | None = None,
) -> None:
    """Refus nommés, sur la première entrée fautive. `relation_properties` : pour chaque
    type de relation de l'espace, ses propriétés ajoutées ; `object_types` : les types
    d'objet de l'espace (filtre `objets`) ; `object_properties` : pour chaque type
    d'objet, ses propriétés ajoutées (ordre pris sur l'objet relié) ;
    `numeric_properties` : celles qui sont des nombres (taille d'un treemap)."""
    known_objects = set(object_types)
    if len(items) > MAX_PRESENTATIONS:
        raise CartographieError("presentation_too_many", status=400, max=MAX_PRESENTATIONS)
    for rank, item in enumerate(items, start=1):
        if item.format not in FORMATS:
            raise CartographieError(
                "presentation_format_unknown", status=400, rank=rank, format=item.format
            )
        if item.direction not in DIRECTIONS:
            raise CartographieError(
                "presentation_direction_unknown", status=400, rank=rank, direction=item.direction
            )
        if item.relation not in relation_properties:
            raise CartographieError(
                "presentation_relation_unknown", status=400, rank=rank, relation=item.relation
            )
        if len(item.title) > MAX_TITLE:
            raise CartographieError(
                "presentation_title_too_long", status=400, rank=rank, max=MAX_TITLE
            )
        if item.order_on not in ORDER_SOURCES:
            raise CartographieError(
                "presentation_order_source_unknown", status=400, rank=rank, source=item.order_on
            )
        if item.order and item.order_on == "objet":
            # Une propriété d'un des types d'objet montrés (tous si pas de filtre).
            by_type = object_properties or {}
            candidates = item.objects or tuple(by_type)
            if not any(item.order in set(by_type.get(t, ())) for t in candidates):
                raise CartographieError(
                    "presentation_order_unknown",
                    status=400,
                    rank=rank,
                    relation=item.relation,
                    property=item.order,
                )
        elif item.order and item.order not in set(relation_properties[item.relation]):
            raise CartographieError(
                "presentation_order_unknown",
                status=400,
                rank=rank,
                relation=item.relation,
                property=item.order,
            )
        for object_type in item.objects:
            if object_type not in known_objects:
                raise CartographieError(
                    "presentation_object_type_unknown",
                    status=400,
                    rank=rank,
                    type=object_type,
                )
        if item.format == TABLE:
            _check_columns(item, rank, relation_properties, object_properties or {})
        if item.format == TREE and not 1 <= item.tree_depth <= MAX_DEPTH:
            raise CartographieError(
                "presentation_depth_invalid", status=400, rank=rank, min=1, max=MAX_DEPTH
            )
        if item.format in TREE_FORMATS:
            _check_tree_labels(
                item, rank, relation_properties, known_objects, object_properties or {}
            )
        if item.format == TREEMAP and item.size is not None:
            _check_size(
                item,
                rank,
                relation_properties,
                known_objects,
                object_properties or {},
                numeric_properties or {},
            )
        if item.format == TREEMAP and item.color_by:
            shown = item.objects or tuple(object_properties or {})
            if not any(item.color_by in (object_properties or {}).get(t, ()) for t in shown):
                raise CartographieError(
                    "presentation_color_by_unknown", status=400, rank=rank, property=item.color_by
                )
        if len(item.empty_text) > MAX_EMPTY_TEXT:
            raise CartographieError(
                "presentation_empty_text_too_long", status=400, rank=rank, max=MAX_EMPTY_TEXT
            )


def _check_tree_labels(
    item: Presentation,
    rank: int,
    relation_properties: Mapping[str, Iterable[str]],
    known_objects: set[str],
    object_properties: Mapping[str, Iterable[str]],
) -> None:
    """Les étiquettes d'un arbre : au plus deux, chacune un type de relation de l'espace,
    un sens connu, des types d'objet connus (mêmes codes que la présentation) ; la
    propriété de couleur, s'il y en a une, portée par l'un des types étiquetés (ceux du
    filtre, sinon tous)."""
    if len(item.tree_labels) > MAX_TREE_LABELS:
        raise CartographieError(
            "presentation_tree_labels_too_many", status=400, rank=rank, max=MAX_TREE_LABELS
        )
    for label in item.tree_labels:
        if label.relation not in relation_properties:
            raise CartographieError(
                "presentation_relation_unknown", status=400, rank=rank, relation=label.relation
            )
        if label.direction not in DIRECTIONS:
            raise CartographieError(
                "presentation_direction_unknown",
                status=400,
                rank=rank,
                direction=label.direction,
            )
        for object_type in label.objects:
            if object_type not in known_objects:
                raise CartographieError(
                    "presentation_object_type_unknown", status=400, rank=rank, type=object_type
                )
        if label.color_by:
            shown = label.objects or tuple(object_properties)
            if not any(label.color_by in object_properties.get(t, ()) for t in shown):
                raise CartographieError(
                    "presentation_color_by_unknown",
                    status=400,
                    rank=rank,
                    property=label.color_by,
                )


def _check_size(
    item: Presentation,
    rank: int,
    relation_properties: Mapping[str, Iterable[str]],
    known_objects: set[str],
    object_properties: Mapping[str, Iterable[str]],
    numeric_properties: Mapping[str, Iterable[str]],
) -> None:
    """La taille d'un treemap : un critère connu ; pour un nombre d'objets reliés, une
    relation, un sens et des types connus (mêmes codes que la présentation) ; pour une
    propriété, portée par l'un des types montrés (ceux du filtre, sinon tous) et
    numérique dans leur schéma."""
    size = item.size
    assert size is not None
    if size.by not in SIZE_SOURCES:
        raise CartographieError("presentation_size_unknown", status=400, rank=rank, by=size.by)
    if size.by == SIZE_COUNT:
        if size.relation not in relation_properties:
            raise CartographieError(
                "presentation_relation_unknown", status=400, rank=rank, relation=size.relation
            )
        if size.direction not in DIRECTIONS:
            raise CartographieError(
                "presentation_direction_unknown", status=400, rank=rank, direction=size.direction
            )
        for object_type in size.objects:
            if object_type not in known_objects:
                raise CartographieError(
                    "presentation_object_type_unknown", status=400, rank=rank, type=object_type
                )
        return
    shown = item.objects or tuple(object_properties)
    if not any(size.property in object_properties.get(t, ()) for t in shown):
        raise CartographieError(
            "presentation_size_property_unknown", status=400, rank=rank, property=size.property
        )
    if not any(size.property in numeric_properties.get(t, ()) for t in shown):
        raise CartographieError(
            "presentation_size_property_not_numeric",
            status=400,
            rank=rank,
            property=size.property,
        )


def _check_columns(
    item: Presentation,
    rank: int,
    relation_properties: Mapping[str, Iterable[str]],
    object_properties: Mapping[str, Iterable[str]],
) -> None:
    """Les colonnes d'un tableau : au plus `MAX_COLUMNS`, chacune une propriété du type
    de relation (`relation`) ou d'un des types d'objet montrés (`objet`, tous s'il n'y a
    pas de filtre)."""
    if len(item.columns) > MAX_COLUMNS:
        raise CartographieError(
            "presentation_columns_too_many", status=400, rank=rank, max=MAX_COLUMNS
        )
    shown = item.objects or tuple(object_properties)
    for column in item.columns:
        if column.on not in ORDER_SOURCES:
            raise CartographieError(
                "presentation_column_source_unknown", status=400, rank=rank, source=column.on
            )
        known = (
            set(relation_properties[item.relation])
            if column.on == "relation"
            else {p for t in shown for p in object_properties.get(t, ())}
        )
        if column.property not in known:
            raise CartographieError(
                "presentation_column_unknown",
                status=400,
                rank=rank,
                property=column.property,
                on=column.on,
            )
