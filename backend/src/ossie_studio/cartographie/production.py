"""La production des fiches à la publication (epic bc81f597 « Producteurs de contenu »,
ticket cae6084d). Le format des gabarits et l'emplacement des fiches : `gabarits.py` ; le
calcul d'une fiche : `fiches.py`.

Gael : « C'est un vrai sujet qui nécessite une analyse de l'agent sur quand régénérer : au
changement de type si cette partie-là a bougé, sur les relations ou sur l'objet. Et tout ça
sans ralentir l'application. » « Il faut que le publish soit bloqué le temps que ça
finisse. »

**Quand.** Jamais pendant le travail en brouillon : seule la publication appelle `produce`,
dans l'arbre de travail de la branche personnelle, après y avoir écrit le brouillon et
avant le commit. Les fiches partent donc dans le même commit que les changements, quelle
que soit l'issue (fusion immédiate, pull request, prête pour la fusion). Les corrections
d'un relecteur, commitées sur la branche d'une publication avant sa fusion, ne recalculent
rien pour l'instant : calculer hors de la publication attend l'accord de Gael (question
posée au ticket).

**Quelles fiches.** On part de ce que la publication change (chemin, avant, après) et on
prend large, sans chercher quel champ a bougé :

- un objet créé, modifié ou supprimé : sa fiche, les relations qui le désignent et les
  objets à leur autre bout (ils citent son nom) ; pour une relation, ses bouts d'avant et
  d'après ; un objet supprimé perd ses fiches ;
- la section `gabarits` d'un fichier d'extension : toutes les fiches du type pour chaque
  gabarit ajouté ou changé ; celles d'un gabarit retiré sont supprimées. Le reste du fichier
  d'extension (présentations, vues…) ne produit rien ;
- le schéma d'un type : toutes les fiches de ce type (libellés du type et des propriétés,
  libellés des valeurs) ; et toutes celles des types dont l'arbre change (un type de relation
  renommé change le titre calculé de ses cases, un couple désactivé ou ajouté change les
  cases d'un autre type) ou qui ont une case du type de relation changé (ses propriétés
  s'écrivent sur les lignes, ticket 6991e1d8). Un type supprimé perd toutes ses fiches ;
- une fiche présente dans le brouillon (régénérée à la demande, ou chargée dans la vue d'un
  relecteur) : recalculée sur l'état publié, quelle qu'ait été sa version du brouillon.
  C'est aussi ainsi que se résout un conflit sur une fiche (`drafts/merge.py`) : il n'est
  jamais présenté à la personne.

**Écrire peu.** Une fiche n'est écrite que si son contenu diffère de celle de la branche
(comparaison des empreintes Git) : une fiche identique n'entre pas dans le commit.

**Le coût suit ce qui a changé.** La cartographie publiée est lue une fois (les fiches
citent les noms des voisins) ; les voisins se lisent dans l'index des relations
(`Cartographie.users`), comme la vue « Voisinage » ; seules les fiches désignées sont
calculées. Le calcul tourne hors de la boucle des requêtes (`asyncio.to_thread` chez
l'appelant) et rend compte de son avancement (`progress`).

**Échec.** Une fiche qui ne se calcule pas arrête tout (`FicheFailed`, qui nomme l'objet et
le gabarit) : comme pour la règle d'or, rien n'est poussé.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.fiches import Linker, TypeTree, render_fiche, type_tree
from ossie_studio.cartographie.gabarits import (
    Gabarit,
    fiche_of_path,
    fiche_path_of,
    parse_gabarits,
    producing,
)
from ossie_studio.cartographie.model import (
    OBJECT_SUFFIX,
    OBJECTS_DIR,
    TYPE_SUFFIX,
    TYPES_DIR,
    CartoObject,
    CartoType,
    object_location,
    object_path,
    parse_object,
    parse_type,
)
from ossie_studio.cartographie.object_links import links_location, parse_allowed
from ossie_studio.cartographie.referentiel_links import EXTEND_SUFFIX
from ossie_studio.cartographie.space import Cartographie, read_cartographie

# L'avancement : (fiches calculées, fiches à calculer).
Progress = Callable[[int, int], None]


@dataclass(frozen=True)
class Change:
    """Un fichier que la publication change : son contenu sur la branche (None : absent)
    et celui qu'elle publie (None : supprimé)."""

    path: str
    before: bytes | None
    after: bytes | None


@dataclass(frozen=True)
class Write:
    """Une fiche à écrire dans l'arbre de travail (None : à supprimer)."""

    path: str
    content: bytes | None


@dataclass
class Production:
    """Ce que la production a calculé et ce qu'elle change sur la branche."""

    computed: int = 0
    # Fiches créées ou changées, et fiches supprimées, par rapport à la branche.
    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    # Ce qu'il faut écrire dans l'arbre de travail pour qu'il porte ces fiches.
    writes: list[Write] = field(default_factory=list)

    def payload(self) -> dict[str, Any]:
        return {"written": self.written, "removed": self.removed, "computed": self.computed}


class FicheFailed(Exception):
    """Une fiche n'a pas pu être calculée : la publication s'arrête."""

    def __init__(self, ref: str, name: str, gabarit: str, cause: str) -> None:
        super().__init__(f"{ref} / {gabarit} : {cause}")
        self.ref = ref
        self.name = name
        self.gabarit = gabarit
        self.cause = cause


def _failed(obj: CartoObject, item: Gabarit, exc: Exception) -> FicheFailed:
    return FicheFailed(obj.ref, obj.name or obj.key, item.name, str(exc) or type(exc).__name__)


def render_or_fail(
    space: Cartographie,
    obj: CartoObject,
    item: Gabarit,
    trees: dict[str, TypeTree],
    link: Linker,
    cat: Catalog,
) -> bytes:
    """Le texte de la fiche, l'arbre du type gardé dans `trees` ; toute erreur de calcul
    devient `FicheFailed`, qui nomme l'objet et le gabarit (publication, contrôle et « Tout
    régénérer »)."""
    try:
        if obj.type not in trees:
            trees[obj.type] = type_tree(space, obj.type, cat)
        return render_fiche(space, obj, item, trees[obj.type], link).encode("utf-8")
    except Exception as exc:  # toute erreur de calcul est nommée
        raise _failed(obj, item, exc) from exc


def blob_sha(data: bytes) -> str:
    """L'empreinte Git d'un contenu (celle que rend `git ls-tree`)."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def _type_slug(path: str, suffix: str) -> str | None:
    """Le slug du type d'un fichier `cartographie/types/<slug><suffix>` ; None sinon."""
    folder, _sep, name = path.rpartition("/")
    if folder != TYPES_DIR or not name.endswith(suffix) or len(name) == len(suffix):
        return None
    return name[: -len(suffix)]


def _allowed(data: bytes | None) -> frozenset[str]:
    """Les sortes de lien permises d'une extension de type (ticket 0318d40d) ; illisible :
    aucune (la lecture de la cartographie le signale)."""
    if data is None:
        return frozenset()
    try:
        loaded = yaml.safe_load(data.decode("utf-8"))
        return parse_allowed(loaded) if isinstance(loaded, dict) else frozenset()
    except (CartographieError, UnicodeDecodeError, yaml.YAMLError):
        return frozenset()


def is_relevant(path: str) -> bool:
    """Le fichier peut-il changer une fiche ? (objet, ses liens, type, extension de type,
    fiche)."""
    return (
        object_location(path) is not None
        or links_location(path) is not None
        or _type_slug(path, TYPE_SUFFIX) is not None
        or _type_slug(path, EXTEND_SUFFIX) is not None
        or fiche_of_path(path) is not None
    )


def _object(data: bytes | None) -> CartoObject | None:
    if data is None:
        return None
    try:
        return parse_object(data.decode("utf-8"))
    except (CartographieError, UnicodeDecodeError):
        return None


def _ctype(slug: str, data: bytes | None) -> CartoType | None:
    if data is None:
        return None
    try:
        return parse_type(slug, data.decode("utf-8"))
    except (CartographieError, UnicodeDecodeError):
        return None


def _gabarits(data: bytes | None) -> list[Gabarit]:
    if data is None:
        return []
    try:
        loaded = yaml.safe_load(data.decode("utf-8"))
        return parse_gabarits(loaded) if isinstance(loaded, dict) else []
    except (CartographieError, UnicodeDecodeError, yaml.YAMLError):
        return []


def _by_name(items: Iterable[Gabarit]) -> dict[str, Gabarit]:
    return {g.name: g for g in producing(items)}


@dataclass
class _Plan:
    """Ce qu'il faut recalculer, et ce qui disparaît."""

    objects: set[str] = field(default_factory=set)  # refs : toutes leurs fiches
    whole: set[str] = field(default_factory=set)  # types : toutes leurs fiches
    pairs: set[tuple[str, str]] = field(default_factory=set)  # (type, gabarit)
    fiches: set[str] = field(default_factory=set)  # chemins de fiches du brouillon
    # Fiches qui disparaissent : (type, objet, gabarit), None valant « tous ».
    gone: set[tuple[str, str | None, str | None]] = field(default_factory=set)


def _around(space: Cartographie, ref: str) -> set[str]:
    """Les relations qui désignent `ref` et les objets à leur autre bout."""
    out: set[str] = set()
    for relation in space.users(ref):
        out.add(relation)
        out.update(end for end in space.ends(space.objects[relation][1]) if end is not None)
    return out


def _dangling(space: Cartographie, gone: set[str]) -> set[str]:
    """Les relations qui désignent encore un objet supprimé (`gone` : ses désignations,
    `type/CLÉ` et clé seule) et les objets à leur autre bout. L'index des relations ne les
    connaît pas : un bout introuvable n'y est pas rangé."""
    out: set[str] = set()
    if not gone:
        return out
    for ref, (_path, obj) in space.objects.items():
        if obj.source in gone or obj.target in gone:
            out.add(ref)
            out.update(end for end in space.ends(obj) if end is not None)
    return out


def _plan(space: Cartographie, changes: list[Change], cat: Catalog) -> _Plan:
    plan = _Plan()
    by_path = space.by_path()
    schemas: dict[str, bytes | None] = {}
    deleted: set[str] = set()
    for change in changes:
        if fiche_of_path(change.path) is not None:
            plan.fiches.add(change.path)
        elif (location := object_location(change.path)) is not None:
            before, after = _object(change.before), by_path.get(change.path)
            if after is not None:
                plan.objects.add(after.ref)
                plan.objects |= _around(space, after.ref)
                if after.is_relation:
                    plan.objects.update(e for e in space.ends(after) if e is not None)
            if before is not None:
                plan.objects |= _around(space, before.ref)
                for end in (before.source, before.target):
                    resolved = space.resolve(end)
                    if resolved is not None:
                        plan.objects.add(resolved)
            if after is None:
                plan.gone.add((location[0], location[1], None))
                if before is not None and before.ref not in space.objects:
                    deleted |= {before.ref, before.key}
        elif (location := links_location(change.path)) is not None:
            # Les contrats liés d'un objet s'écrivent dans sa fiche et dans celles de ses
            # voisins (ticket 0318d40d) : comme un changement de l'objet lui-même.
            found = by_path.get(object_path(*location))
            if found is not None:
                plan.objects.add(found.ref)
                plan.objects |= _around(space, found.ref)
                if found.is_relation:
                    plan.objects.update(e for e in space.ends(found) if e is not None)
        elif (slug := _type_slug(change.path, TYPE_SUFFIX)) is not None:
            schemas[slug] = change.before
            if slug in space.types:
                plan.whole.add(slug)
            else:
                plan.gone.add((slug, None, None))
        elif (slug := _type_slug(change.path, EXTEND_SUFFIX)) is not None:
            before_items = _by_name(_gabarits(change.before))
            after_items = _by_name(space.gabarits.get(slug, []))
            for name, item in after_items.items():
                if before_items.get(name) != item:
                    plan.pairs.add((slug, name))
            for name in before_items.keys() - after_items.keys():
                plan.gone.add((slug, None, name))
            # Cocher ou décocher « contrat » ajoute ou retire une ligne de l'arbre du type,
            # et de celui des types qu'il relie : rare, toutes les fiches sont refaites.
            if _allowed(change.before) != space.allowed_links.get(slug, frozenset()):
                plan.whole |= set(space.gabarits)
    plan.objects |= _dangling(space, deleted)
    if schemas:
        plan.whole |= _moved_trees(space, schemas, cat)
    return plan


def _moved_trees(
    space: Cartographie, schemas: Mapping[str, bytes | None], cat: Catalog
) -> set[str]:
    """Les types à gabarits dont l'arbre n'est plus celui d'avant la publication : l'arbre
    d'avant se calcule sur les types seuls, les schémas changés remis dans leur version de
    la branche."""
    types = dict(space.types)
    for slug, data in schemas.items():
        old = _ctype(slug, data)
        if old is None:
            types.pop(slug, None)
        else:
            types[slug] = old
    before = Cartographie(types=types)
    moved: set[str] = set()
    for slug, items in space.gabarits.items():
        if slug not in space.types or not producing(items):
            continue
        try:
            old_tree = type_tree(before, slug, cat).payload()
        except CartographieError:
            moved.add(slug)
            continue
        tree = type_tree(space, slug, cat)
        # Ticket 6991e1d8 : les lignes d'une section citent les propriétés de la relation,
        # rendues par le schéma de son type (libellé d'une valeur énumérée…). Un schéma de
        # type de relation changé recalcule donc les fiches des types qui ont une case de
        # cette relation, même quand l'arbre (noms et libellés des propriétés) ne bouge pas.
        if old_tree != tree.payload() or any(c.case.relation in schemas for c in tree.cases):
            moved.add(slug)
    return moved


def produce(
    root: Path,
    changes: list[Change],
    head: Mapping[str, str],
    link: Linker,
    progress: Progress | None = None,
    cat: Catalog | None = None,
) -> Production:
    """Les fiches que la publication doit écrire ou supprimer. `root` : l'arbre de travail,
    qui porte déjà les changements publiés ; `changes` : ces changements ; `head` : les
    fiches de la branche (chemin → empreinte Git) ; `link` : le lien vers la page d'un
    objet. Lève `FicheFailed` sur la première fiche qui ne se calcule pas."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    plan = _plan(space, [c for c in changes if is_relevant(c.path)], cat)
    by_path = space.by_path()
    gabarits = {slug: producing(items) for slug, items in space.gabarits.items()}
    # Ce qu'il faut calculer : chemin de la fiche → (chemin de l'objet, objet, gabarit).
    todo: dict[str, tuple[str, CartoObject, Gabarit]] = {}

    def want(path: str, obj: CartoObject, only: str | None = None) -> None:
        for item in gabarits.get(obj.type, []):
            if only is None or item.name == only:
                todo[fiche_path_of(path, item.name)] = (path, obj, item)

    for slug in plan.whole:
        for path, obj in space.objects_of(slug):
            want(path, obj)
    for slug, name in plan.pairs:
        if slug not in plan.whole:
            for path, obj in space.objects_of(slug):
                want(path, obj, name)
    for ref in plan.objects:
        found = space.objects.get(ref)
        if found is not None:
            want(*found)
    for fiche in plan.fiches:
        type_slug, stem, name = fiche_of_path(fiche) or ("", "", "")
        object_file = f"{OBJECTS_DIR}/{type_slug}/{stem}{OBJECT_SUFFIX}"
        owner = by_path.get(object_file)
        if owner is not None and owner.type == type_slug:
            want(object_file, owner, name)

    desired: dict[str, bytes | None] = {}
    trees: dict[str, TypeTree] = {}
    total = len(todo)
    if progress is not None:
        progress(0, total)
    for done, fiche in enumerate(sorted(todo), start=1):
        _path, obj, item = todo[fiche]
        desired[fiche] = render_or_fail(space, obj, item, trees, link, cat)
        if progress is not None:
            progress(done, total)

    # Ce qui disparaît : les fiches de la branche qu'aucun calcul ne remplace.
    for fiche in head:
        parts = fiche_of_path(fiche)
        if parts is None or fiche in desired:
            continue
        type_slug, stem, name = parts
        if any(
            gone_type == type_slug
            and (gone_stem is None or gone_stem == stem)
            and (gone_name is None or gone_name == name)
            for gone_type, gone_stem, gone_name in plan.gone
        ):
            desired[fiche] = None
    # Une fiche du brouillon que rien ne produit plus (objet ou gabarit disparu) est retirée.
    for fiche in plan.fiches:
        desired.setdefault(fiche, None)

    out = Production(computed=total)
    for fiche in sorted(desired):
        content = desired[fiche]
        current = head.get(fiche)
        if content is None:
            if current is not None:
                out.removed.append(fiche)
            if current is not None or fiche in plan.fiches:
                out.writes.append(Write(fiche, None))
            continue
        if current != blob_sha(content):
            out.written.append(fiche)
            out.writes.append(Write(fiche, content))
        elif fiche in plan.fiches:
            # Le brouillon a écrit cette fiche : l'arbre reprend celle de la branche.
            out.writes.append(Write(fiche, content))
    return out
