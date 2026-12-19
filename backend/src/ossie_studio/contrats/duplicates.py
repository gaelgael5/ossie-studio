"""Chercher les doublons présumés parmi les contrats, pour les associer (Gael, 18/12/2026 :
« ajoute un bouton qui permet de rechercher des doublons de contrat qu'on aurait envie
d'associer […] tu les ranges par association par lignes »). Suite de l'epic 041b09e0
« Associer des contrats : le même contrat vu sous plusieurs vues, réuni en un seul ».

Seuls des contrats **de même format et du même domaine** se comparent (Gael, 19/12/2026 :
rapprocher deux domaines est un bug). Les propriétaires peuvent différer — une application
séparée en deux modules garde deux propriétaires pour un même contrat — mais la ligne le
dit (`owners_differ`), pour que ce soit voyant. Comme la
comparaison (`compare.py`), on lit la **dernière version** de chacun. Trois indices, du plus
sûr au plus lâche :

- `same_content` : la dernière version a exactement le même contenu ;
- `methods` : les méthodes (verbe et chemin, opération…) sont en bonne partie les mêmes —
  au moins `METHODS_THRESHOLD` des méthodes des deux réunies (Jaccard) ;
- `name` : le nom dit la même chose, une fois retirés les mots qui ne distinguent rien
  (« contrat », « api », le format, un numéro de version : « OPENAPI CATALOGUE » et
  « CTR CATALOGUE v2 » se ressemblent) — au moins `NAME_THRESHOLD` des mots en commun.
  Le nom ne suffit que si les méthodes ne se comparent pas (format sans méthodes, version
  illisible) ou en partagent au moins `NAME_METHODS_FLOOR` : deux contrats au nom proche
  sans aucune méthode commune ne sont pas le même (Gael, 19/12/2026 : « rien à voir »).

Deux contrats qui se ressemblent par un indice forment une paire ; les paires qui se
touchent forment une ligne (une association proposée). C'est une présomption : la personne
décoche ce qui n'en est pas, puis la comparaison montre le détail avant d'associer.

Pour ne pas comparer chaque contrat à tous les autres, seuls se comparent ceux qui ont déjà
un mot du nom, une méthode ou un contenu en commun.

Une méthode **générique** — portée par plus de `GENERIC_LIMIT` contrats de l'espace, tous
domaines confondus, comme les méthodes de santé qu'un socle commun ajoute à chaque service
(`GET /api/health/version`…) — ne compte pas : elle est retirée des méthodes de chacun
avant la comparaison (Gael, 19/12/2026 : « encore des faux matching », des contrats de
santé de services différents rapprochés à 100 % de méthodes communes). Un contrat qui n'a
que des méthodes génériques n'est plus comparé que par son contenu et son nom.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from ossie_studio.definitions.format import fold

SAME_CONTENT = "same_content"
METHODS = "methods"
NAME = "name"

METHODS_THRESHOLD = 0.6
NAME_THRESHOLD = 0.75
NAME_METHODS_FLOOR = 0.3
# Un mot du nom porté par plus de contrats ne sert pas à les rapprocher.
COMMON_LIMIT = 40
# Une méthode portée par plus de contrats de l'espace est générique (socle commun) : elle ne
# rapproche personne. Assez haut pour qu'un même contrat vu sous plusieurs vues (direct,
# passerelle, ancien module…) garde ses méthodes propres, qui ne dépassent pas ce compte.
GENERIC_LIMIT = 5
# Au plus autant de lignes : au-delà, la personne affine d'abord.
MAX_GROUPS = 200

# Les mots d'un nom qui ne distinguent pas un contrat d'un autre.
_NOISE = frozenset(
    {
        "ctr",
        "contrat",
        "contrats",
        "contract",
        "contracts",
        "api",
        "apis",
        "openapi",
        "swagger",
        "wsdl",
        "soap",
        "graphql",
        "asyncapi",
        "avro",
        "proto",
        "grpc",
        "spec",
        "full",
        "version",
    }
)
_VERSION = re.compile(r"^v?\d+(?:[._]\d+)*$")


def name_words(name: str) -> frozenset[str]:
    """Les mots qui distinguent un nom : sans casse ni accents, sans les mots sans portée
    (`_NOISE`) ni les numéros de version."""
    words = re.split(r"[^0-9a-z]+", fold(name))
    return frozenset(w for w in words if w and w not in _NOISE and not _VERSION.match(w))


def content_digest(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data else None


@dataclass(frozen=True)
class Candidate:
    """Un contrat tel que la recherche le lit : sa clé, son nom, son format, les clés de
    ses méthodes (None : non lues, format non comparable ou version illisible), l'empreinte
    de sa dernière version (None : aucune)."""

    key: str
    name: str
    format: str
    methods: frozenset[str] | None = None
    digest: str | None = None
    domain: str = ""
    owner: str = ""

    @property
    def words(self) -> frozenset[str]:
        return name_words(self.name)


@dataclass
class Pair:
    a: str
    b: str
    reasons: list[str] = field(default_factory=list)
    methods_share: float | None = None
    name_share: float | None = None

    @property
    def strength(self) -> float:
        """Pour ranger : un même contenu d'abord, puis la part des méthodes, puis le nom."""
        if SAME_CONTENT in self.reasons:
            return 3.0
        if METHODS in self.reasons:
            return 1.0 + (self.methods_share or 0.0)
        return self.name_share or 0.0

    def payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {"a": self.a, "b": self.b, "reasons": self.reasons}
        if self.methods_share is not None:
            out["methods_share"] = round(self.methods_share, 2)
        return out


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def _neighbours(items: Sequence[Candidate]) -> set[tuple[int, int]]:
    """Les couples qui partagent déjà un mot du nom, une méthode ou un contenu."""
    index: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, c in enumerate(items):
        for w in c.words:
            index[("w", w)].append(i)
        for m in c.methods or ():
            index[("m", m)].append(i)
        if c.digest:
            index[("d", c.digest)].append(i)
    out: set[tuple[int, int]] = set()
    for (kind, _), holders in index.items():
        if kind != "d" and len(holders) > COMMON_LIMIT:
            continue
        for x, i in enumerate(holders):
            for j in holders[x + 1 :]:
                out.add((i, j))
    return out


def _pair(a: Candidate, b: Candidate) -> Pair | None:
    pair = Pair(a.key, b.key)
    if a.digest and a.digest == b.digest:
        pair.reasons.append(SAME_CONTENT)
    methods_share = _jaccard(a.methods, b.methods) if a.methods and b.methods else None
    if methods_share is not None and methods_share >= METHODS_THRESHOLD:
        pair.reasons.append(METHODS)
        pair.methods_share = methods_share
    wa, wb = a.words, b.words
    name_allowed = methods_share is None or methods_share >= NAME_METHODS_FLOOR
    if wa and wb and name_allowed:
        share = _jaccard(wa, wb)
        if share >= NAME_THRESHOLD:
            pair.reasons.append(NAME)
            pair.name_share = share
    return pair if pair.reasons else None


@dataclass
class Group:
    keys: list[str]
    pairs: list[Pair]

    @property
    def strength(self) -> float:
        return max(p.strength for p in self.pairs)


def _root(parent: dict[str, str], key: str) -> str:
    while parent[key] != key:
        parent[key] = parent[parent[key]]
        key = parent[key]
    return key


def _linked(items: Sequence[Candidate], pairs: list[Pair]) -> list[Group]:
    """Les paires qui se touchent, réunies en lignes (une union de proche en proche)."""
    parent = {c.key: c.key for c in items}
    for p in pairs:
        parent[_root(parent, p.a)] = _root(parent, p.b)
    members: dict[str, list[str]] = defaultdict(list)
    for c in items:
        members[_root(parent, c.key)].append(c.key)
    linked: dict[str, list[Pair]] = defaultdict(list)
    for p in pairs:
        linked[_root(parent, p.a)].append(p)
    return [Group(sorted(members[r]), ps) for r, ps in linked.items()]


def _without_generic(items: list[Candidate]) -> list[Candidate]:
    """Les candidats sans leurs méthodes génériques (`GENERIC_LIMIT`), comptées sur tout
    l'espace : la recherche limitée à un domaine les voit quand même comme génériques. Un
    contrat qui n'en garde aucune n'a plus de méthodes à comparer (None)."""
    held = Counter(m for c in items for m in c.methods or ())
    generic = {m for m, n in held.items() if n > GENERIC_LIMIT}
    if not generic:
        return items
    out = []
    for c in items:
        if c.methods is None or not c.methods & generic:
            out.append(c)
            continue
        own = c.methods - generic
        out.append(replace(c, methods=own or None))
    return out


def find_duplicates(candidates: Iterable[Candidate], *, domain: str | None = None) -> list[Group]:
    """Les lignes d'association proposées : les contrats qui se ressemblent deux à deux,
    réunis de proche en proche, par format et domaine ; les plus sûres d'abord. `domain` :
    seulement les lignes de ce domaine — les autres candidats servent à reconnaître les
    méthodes génériques."""
    by_bucket: dict[tuple[str, str], list[Candidate]] = defaultdict(list)
    for c in _without_generic(list(candidates)):
        if domain is None or c.domain == domain:
            by_bucket[(c.format, c.domain)].append(c)
    groups: list[Group] = []
    for items in by_bucket.values():
        items.sort(key=lambda c: c.key)
        pairs = [
            p
            for i, j in sorted(_neighbours(items))
            for p in [_pair(items[i], items[j])]
            if p is not None
        ]
        groups += _linked(items, pairs)
    groups.sort(key=lambda g: (-g.strength, g.keys))
    return groups[:MAX_GROUPS]
