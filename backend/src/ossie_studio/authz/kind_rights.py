"""Droits par genre d'élément : l'affinage, dans un profil, des capacités d'un domaine
(epic 0cbf1a62, ticket e33f145d).

**Décision de conception, lue par le ticket 6aee9bd6** : le mécanisme est générique par
« genre », pas propre à la cartographie. Un **genre** (`cartographie-objet`,
`cartographie-relation`, et depuis le ticket 6aee9bd6 `diagramme`, `domaine`, `dataset`,
`asset`) déclare ici ses
actions et, pour chacune, la capacité du catalogue qui la donne quand le profil ne dit
rien de plus (le repli). Une **clé de genre** désigne ce que le profil règle :
`<genre>:<type>` pour un genre qui a des types (`cartographie-objet:application`,
`diagramme:bpmn`), ou `<genre>` seul. Le profil stocke `{clé: [actions]}` (colonne
`profiles.kind_rights`, migration 0082) ; une liste vide est un réglage (« aucune
action »), pas une absence. Étendre à un genre = une entrée dans `GENRES`, rien d'autre :
ni stockage, ni fonction de contrôle, ni écran (la grille lit `genres_payload`).

Règle d'évaluation (le ticket : « le réglage par type ne s'applique qu'à ce qu'il
nomme », « union des profils ») :
- dans **un** profil, une clé nommée donne exactement ses actions ; une clé non nommée
  suit les capacités du profil (le repli) — c'est le comportement d'avant ;
- entre profils, **union** : une action est permise si **un** profil la permet ;
- un profil administrateur permet tout.

Le réglage peut donc aussi bien restreindre (« voir » seulement sur Serveur, malgré
`cartographie:write`) qu'étendre (« modifier » Application à un profil qui n'a que
`cartographie:read`). L'alternative « le réglage ne fait que restreindre » obligeait, pour
« cette équipe ne modifie que les Applications », à nommer tous les autres types un par
un, et à refaire le profil à chaque type ajouté à l'espace.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from ossie_studio.authz.diagram_types import DIAGRAM_TYPES

VIEW = "view"
CREATE = "create"
UPDATE = "update"
DELETE = "delete"
# Relire / valider et gérer les règles (ticket 6aee9bd6) : `curation:review` et
# `curation:rules` se déclinent par genre (Gael, 06/12/2026). L'inventaire des routes ne
# les trouve que sur les assets : la revue des changements d'une source décide de ses
# assets, les règles de tri écartent le bruit avant d'en retenir.
REVIEW = "review"
RULES = "rules"

CARTO_OBJECT = "cartographie-objet"
CARTO_RELATION = "cartographie-relation"
# Genres du ticket 6aee9bd6.
DIAGRAM = "diagramme"
DOMAIN = "domaine"
DATASET = "dataset"
ASSET = "asset"

_SEPARATOR = ":"
# Le type d'une clé : un slug (celui des fichiers de types de la cartographie).
_TYPE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@dataclass(frozen=True)
class Genre:
    key: str
    # Les actions réglables, dans l'ordre des colonnes de la grille.
    actions: tuple[str, ...]
    # Action → capacité qui la donne quand le profil ne nomme pas la clé.
    fallback: Mapping[str, str]
    # Le genre a-t-il des types (`<genre>:<type>`) ou se règle-t-il d'un bloc ?
    typed: bool = True
    # Type → repli propre, quand un type ne suit pas le repli du genre : le diagramme de
    # classes d'un domaine était gardé par `curation:write`, les autres diagrammes par
    # `cartographie:write` (ticket 6aee9bd6). Un seul genre `diagramme` plutôt qu'un genre
    # par capacité : la grille montre « chaque type de diagramme » au même endroit.
    type_fallback: Mapping[str, Mapping[str, str]] = field(default_factory=dict)

    def fallback_for(self, kind: str) -> Mapping[str, str]:
        _genre, _sep, type_slug = kind.partition(_SEPARATOR)
        return self.type_fallback.get(type_slug, self.fallback)


_WRITES = (CREATE, UPDATE, DELETE)


def _writes_by(capability: str) -> dict[str, str]:
    return {action: capability for action in _WRITES}


def _diagram_genre() -> Genre:
    """Pas de « voir » sur ces genres (ni diagrammes, ni domaine, dataset, asset) : Gael ne
    l'a pas demandé, la lecture reste celle des capacités `read` (ticket 6aee9bd6)."""
    default = "cartographie:write"
    return Genre(
        DIAGRAM,
        _WRITES,
        _writes_by(default),
        type_fallback={
            d.slug: _writes_by(d.capability)
            for d in DIAGRAM_TYPES.values()
            if d.capability != default
        },
    )


# L'ordre fixe l'affichage. Pas de « voir » sur les relations (ticket e33f145d) : leur
# visibilité découle de celle de leurs extrémités (ticket 11e4a372).
GENRES: dict[str, Genre] = {
    g.key: g
    for g in (
        Genre(
            CARTO_OBJECT,
            (VIEW, CREATE, UPDATE, DELETE),
            {
                VIEW: "cartographie:read",
                CREATE: "cartographie:write",
                UPDATE: "cartographie:write",
                DELETE: "cartographie:write",
            },
        ),
        Genre(
            CARTO_RELATION,
            (CREATE, UPDATE, DELETE),
            {
                CREATE: "cartographie:write",
                UPDATE: "cartographie:write",
                DELETE: "cartographie:write",
            },
        ),
        _diagram_genre(),
        Genre(DOMAIN, _WRITES, _writes_by("curation:write"), typed=False),
        # Dataset manuel ou dérivé : le renommage d'un dérivé est une modification.
        Genre(DATASET, _WRITES, _writes_by("curation:write"), typed=False),
        Genre(
            ASSET,
            (*_WRITES, REVIEW, RULES),
            {**_writes_by("curation:write"), REVIEW: "curation:review", RULES: "curation:rules"},
            typed=False,
        ),
    )
}


def kind_key(genre: str, type_slug: str | None = None) -> str:
    return f"{genre}{_SEPARATOR}{type_slug}" if type_slug else genre


def carto_kind(type_slug: str, is_relation: bool) -> str:
    """La clé d'un type de la cartographie : objet ou relation selon son type ArchiMate."""
    return kind_key(CARTO_RELATION if is_relation else CARTO_OBJECT, type_slug)


def diagram_kind(type_slug: str) -> str:
    return kind_key(DIAGRAM, type_slug)


def genre_of(kind: str) -> str:
    return kind.split(_SEPARATOR, 1)[0]


class KindRightsInvalidError(ValueError):
    """Un réglage mal formé : clé de genre inconnue, type mal formé, action inconnue."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def clean_kind_rights(raw: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
    """Valide et normalise un réglage avant de le stocker (actions dans l'ordre du genre,
    sans doublon). Refuse plutôt que d'ignorer : une clé mal orthographiée ignorée en
    silence laisserait croire à un droit retiré qui ne l'est pas."""
    out: dict[str, list[str]] = {}
    for kind, actions in raw.items():
        genre_name, sep, type_slug = kind.partition(_SEPARATOR)
        genre = GENRES.get(genre_name)
        if genre is None or bool(sep) != genre.typed or (sep and not _TYPE.fullmatch(type_slug)):
            raise KindRightsInvalidError(kind)
        given = set(actions)
        if not given <= set(genre.actions):
            raise KindRightsInvalidError(kind)
        out[kind] = [a for a in genre.actions if a in given]
    return dict(sorted(out.items()))


@dataclass(frozen=True)
class ProfileGrant:
    """Ce qu'un profil apporte dans un contexte (global ou espace) : ses capacités
    effectives et son réglage par genre."""

    capabilities: frozenset[str]
    kind_rights: Mapping[str, tuple[str, ...]]
    is_admin: bool = False

    def allows(self, kind: str, action: str) -> bool:
        if self.is_admin:
            return True
        if kind in self.kind_rights:
            return action in self.kind_rights[kind]
        genre = GENRES.get(genre_of(kind))
        capability = genre.fallback_for(kind).get(action) if genre else None
        return capability is not None and capability in self.capabilities


@dataclass(frozen=True)
class KindRights:
    """Les droits par genre d'une personne dans un contexte : l'union de ses profils.

    `allows` est **la** fonction de contrôle (« peut voir ce type » :
    `allows(carto_kind(slug, False), VIEW)`), côté serveur comme pour l'API qui en rend
    l'état à l'écran (`payload`)."""

    grants: tuple[ProfileGrant, ...] = field(default_factory=tuple)

    def allows(self, kind: str, action: str) -> bool:
        return any(g.allows(kind, action) for g in self.grants)

    def names(self, kind: str) -> bool:
        """Un profil règle-t-il cette clé ? Sinon le refus est celui d'avant (`forbidden`)."""
        return any(kind in g.kind_rights for g in self.grants if not g.is_admin)

    def any_named(self) -> bool:
        """Un profil règle-t-il au moins une clé, de n'importe quel genre ?"""
        return any(g.kind_rights for g in self.grants if not g.is_admin)

    def restricts(self, genre: str) -> bool:
        """Un profil règle-t-il une clé de ce genre ? Sinon la décision ne dépend que des
        capacités : l'appelant peut se passer de lire le type (relation ou objet ?)."""
        prefix = f"{genre}{_SEPARATOR}"
        return any(
            k == genre or k.startswith(prefix)
            for g in self.grants
            if not g.is_admin
            for k in g.kind_rights
        )

    def payload(self) -> dict[str, object]:
        """Pour l'écran : les actions permises par genre quand rien n'est nommé
        (`defaults`), et pour chaque clé nommée par un profil (`kinds`). L'écran décide
        par `kinds[clé] ?? type_defaults[clé] ?? defaults[genre]`, la même règle que
        `allows`. `type_defaults` : le repli d'une clé dont le type a le sien (diagramme de
        classes, `curation:write`) — `defaults[genre]` ne dirait pas vrai pour elle. Une clé
        à part plutôt que dans `kinds`, qui reste « ce que les profils nomment »."""
        named = {k for g in self.grants if not g.is_admin for k in g.kind_rights}
        defaults = {
            genre.key: [a for a in genre.actions if self._default_allows(genre.key, a)]
            for genre in GENRES.values()
        }
        type_defaults = {
            kind_key(genre.key, type_slug): [
                a for a in genre.actions if self._default_allows(genre.key, a, type_slug)
            ]
            for genre in GENRES.values()
            for type_slug in genre.type_fallback
        }
        kinds = {
            kind: [a for a in GENRES[genre_of(kind)].actions if self.allows(kind, a)]
            for kind in sorted(named)
            if genre_of(kind) in GENRES
        }
        return {"defaults": defaults, "type_defaults": type_defaults, "kinds": kinds}

    def _default_allows(self, genre: str, action: str, type_slug: str | None = None) -> bool:
        # Une clé que personne ne nomme : le repli de chaque profil.
        capability = GENRES[genre].fallback_for(kind_key(genre, type_slug)).get(action)
        return any(g.is_admin or capability in g.capabilities for g in self.grants)


def audit_lines(kind_rights: Mapping[str, Iterable[str]]) -> list[str]:
    """Le réglage pour le journal d'audit, qui n'accepte que des listes de textes :
    `clé=action,action` (vide : aucune action)."""
    return [f"{kind}={','.join(actions)}" for kind, actions in sorted(kind_rights.items())]


def genres_payload() -> list[dict[str, object]]:
    """Les genres, leurs actions (propres à chaque genre) et leur repli, pour la grille de
    l'écran des profils : elle ne connaît aucune action ni aucun genre en dur."""
    return [
        {
            "genre": g.key,
            "actions": list(g.actions),
            "typed": g.typed,
            "fallback": dict(g.fallback),
        }
        for g in GENRES.values()
    ]
