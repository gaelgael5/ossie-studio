"""Les gabarits des producteurs de contenu (epic bc81f597 « Producteurs de contenu »,
ticket 47a22a91).

Gael (09/12/2026) : « Construire des fiches d'analyse dédiées à l'indexation. » « Cet objet
serait paramétrable par type d'objet et je choisis les types sur lesquels je veux en
produire. » Un **gabarit** est un réglage posé sur un type de la cartographie : il dit quoi
écrire dans la **fiche** Markdown de chaque objet de ce type. Une fiche est un fichier de
l'espace, produit à la publication, qu'un moteur de recherche documentaire indexe.

**Le gabarit** — section `gabarits` du fichier d'extension du type
(`cartographie/types/<slug>.extend.yaml`, à côté de `presentations` et `vues`) : une liste
ordonnée d'entrées, chacune avec :

- `nom` : un slug sans point (le point sépare les parties du nom de fichier d'une fiche),
  unique dans le type ; il ne se renomme pas (on crée le nouveau, on supprime l'ancien) ;
- `proprietes_decochees` : les propriétés de l'objet à ne pas écrire ;
- `relations_decochees` : les cases de relation décochées, `{relation, sens}` ;
- `titres` : les titres saisis à la place du titre calculé, `{relation, sens, titre}` ;
- `plafond_par_section` : le nombre de lignes au plus d'une section de relation de la fiche
  (200 par défaut, écrit seulement s'il diffère) ; au-delà, la fiche dit combien de liens ne
  sont pas affichés (décision de Gael du 11/12/2026) ;
- `vus` : `{proprietes, relations}`, l'arbre du type tel qu'il était au dernier réglage du
  gabarit ; un élément de l'arbre qui n'y figure pas est apparu depuis (l'écran le montre
  coché et signalé comme nouveau). Absente : rien n'est signalé.

`sens` vaut `sortantes` (l'objet est la source) ou `entrantes` (l'objet est la cible), les
mots des présentations.

**On enregistre ce qui est décoché, pas ce qui est coché** (Gael : « il faut que ce soit
dynamique ») : une propriété ou un type de relation ajoutés plus tard entrent dans les
fiches sans que personne ne revienne régler le gabarit. Une entrée qui désigne une
propriété ou un type de relation qui n'existe plus est lue sans erreur et retirée à la
prochaine écriture (`cleaned`).

Lecture : une forme illisible (pas une liste, une entrée qui n'est pas un objet…) rend le
fichier d'extension illisible, comme pour les autres sections. Un nom invalide ou en double,
écrit à la main, est signalé sur le fichier (`problems`) sans bloquer le reste ; une case au
sens inconnu ne désigne rien : elle est signalée et n'est pas lue ; un plafond qui n'est pas
un entier positif est signalé, et le plafond par défaut s'applique. Écriture (`check`) : refus
nommés, rien n'est écrit.

**La fiche** — `cartographie/generated/<type>/<objet>.<gabarit>.gab.md`, où `<objet>` est le
nom du fichier de l'objet sans son extension (celui que la cartographie utilise pour ranger
ses objets, `object_path`). Elle commence par un en-tête YAML (`type`, `cle`, `gabarit`)
pour qu'une fiche lue seule reste identifiable ; son corps est calculé par `fiches.py`.

**Droits** (décision de Gael du 11/12/2026) : une fiche est un fichier du dépôt Git de
l'espace, et l'index du moteur de recherche documentaire a les droits de ce dépôt. Toute
personne qui lit le dépôt lit les fiches, dans le dépôt comme dans l'index ; rien n'y est
filtré par type. Seules les lectures d'Ossie (`fiche_documents.py`) suivent le droit de voir
l'objet.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

import yaml

from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.model import CARTO_DIR, OBJECT_SUFFIX, OBJECTS_DIR
from ossie_studio.slugs import is_valid_slug

GABARITS_KEY = "gabarits"
NAME_KEY = "nom"
PROPERTIES_KEY = "proprietes_decochees"
CASES_KEY = "relations_decochees"
TITLES_KEY = "titres"
SEEN_KEY = "vus"
CAP_KEY = "plafond_par_section"
# Le plafond de lignes d'une section de relation (Gael, 11/12/2026 : « 200 lignes par
# section par défaut », réglable dans chaque gabarit).
DEFAULT_CAP = 200
MIN_CAP = 1
OUTGOING = "sortantes"  # l'objet est la source
INCOMING = "entrantes"  # l'objet est la cible
DIRECTIONS = (OUTGOING, INCOMING)
# Le titre d'une case est un titre de deuxième niveau de la fiche : une ligne, comme le
# titre d'une présentation ou d'une vue.
MAX_TITLE = 80

GENERATED_DIR = f"{CARTO_DIR}/generated"
FICHE_SUFFIX = ".gab.md"
_HEADER_FENCE = "---"


@dataclass(frozen=True, order=True)
class Case:
    """Une case de relation de l'arbre d'un type : un type de relation, et le sens (l'objet
    est la source : `sortantes` ; la cible : `entrantes`)."""

    relation: str
    direction: str

    def payload(self) -> dict[str, str]:
        return {"relation": self.relation, "sens": self.direction}


@dataclass(frozen=True)
class Seen:
    """L'arbre d'un type tel qu'il était au dernier réglage d'un gabarit."""

    properties: tuple[str, ...] = ()
    cases: tuple[Case, ...] = ()

    def payload(self) -> dict[str, Any]:
        return {"proprietes": list(self.properties), "relations": [c.payload() for c in self.cases]}


@dataclass(frozen=True)
class Gabarit:
    """Un gabarit : son nom, ce qui y est décoché, retitré, vu, et son plafond de lignes par
    section."""

    name: str
    unchecked_properties: tuple[str, ...] = ()
    unchecked_cases: tuple[Case, ...] = ()
    titles: tuple[tuple[Case, str], ...] = ()
    seen: Seen | None = None
    cap: int = DEFAULT_CAP
    _titles: dict[Case, str] = field(default_factory=dict, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self._titles.update(self.titles)

    def is_checked_property(self, name: str) -> bool:
        return name not in self.unchecked_properties

    def is_checked(self, case: Case) -> bool:
        return case not in self.unchecked_cases

    def title_of(self, case: Case) -> str | None:
        """Le titre saisi pour une case ; None : le titre calculé."""
        return self._titles.get(case)

    def payload(self) -> dict[str, Any]:
        """L'entrée à écrire : le nom, puis les seules listes non vides, le plafond s'il
        diffère du défaut, puis `vus`."""
        out: dict[str, Any] = {NAME_KEY: self.name}
        if self.unchecked_properties:
            out[PROPERTIES_KEY] = list(self.unchecked_properties)
        if self.unchecked_cases:
            out[CASES_KEY] = [c.payload() for c in self.unchecked_cases]
        if self.titles:
            out[TITLES_KEY] = [{**c.payload(), "titre": t} for c, t in self.titles]
        if self.cap != DEFAULT_CAP:
            out[CAP_KEY] = self.cap
        if self.seen is not None:
            out[SEEN_KEY] = self.seen.payload()
        return out


# --- Lecture -------------------------------------------------------------------------------


def _unreadable(detail: str) -> CartographieError:
    return CartographieError("type_extend_unreadable", detail=f"{GABARITS_KEY} : {detail}")


def _texts(raw: Any, where: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(v, str) for v in raw):
        raise _unreadable(f"{where} : liste de noms attendue")
    return tuple(raw)


def _cases(raw: Any, where: str, with_title: bool = False) -> list[tuple[Case, str]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise _unreadable(f"{where} : liste attendue")
    out: list[tuple[Case, str]] = []
    for index, entry in enumerate(raw):
        keys = ("relation", "sens", "titre") if with_title else ("relation", "sens")
        if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) for k in keys):
            raise _unreadable(f"{where}[{index}] : {{{', '.join(keys)}}} attendu")
        out.append((Case(entry["relation"], entry["sens"]), str(entry.get("titre", ""))))
    return out


def _known(cases: Iterable[tuple[Case, str]]) -> list[tuple[Case, str]]:
    return [(c, t) for c, t in cases if c.direction in DIRECTIONS]


def _valid_cap(raw: Any) -> bool:
    return isinstance(raw, int) and not isinstance(raw, bool) and raw >= MIN_CAP


def _cap(raw: Any) -> int:
    """Le plafond lu : absent ou invalide, le plafond par défaut (`problems` signale
    l'invalide)."""
    return raw if _valid_cap(raw) else DEFAULT_CAP


def _shown(raw: Any) -> str:
    """Une valeur écrite à la main, telle qu'on la lit dans le fichier."""
    return str(raw).lower() if isinstance(raw, bool) else str(raw)


def parse_gabarits(data: Mapping[str, Any]) -> list[Gabarit]:
    """La section `gabarits` du fichier d'extension (déjà lu). Forme illisible :
    CartographieError « type_extend_unreadable ». Une case au sens inconnu n'est pas lue
    (`problems` la signale)."""
    raw = data.get(GABARITS_KEY)
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise _unreadable("liste attendue")
    out: list[Gabarit] = []
    for index, entry in enumerate(raw):
        where = f"[{index}]"
        if not isinstance(entry, dict) or not isinstance(entry.get(NAME_KEY), str):
            raise _unreadable(f"{where} : objet avec un nom attendu")
        seen_raw = entry.get(SEEN_KEY)
        seen = None
        if seen_raw is not None:
            if not isinstance(seen_raw, dict):
                raise _unreadable(f"{where}.{SEEN_KEY} : objet attendu")
            seen = Seen(
                _texts(seen_raw.get("proprietes"), f"{where}.{SEEN_KEY}.proprietes"),
                tuple(
                    c
                    for c, _t in _known(
                        _cases(seen_raw.get("relations"), f"{where}.{SEEN_KEY}.relations")
                    )
                ),
            )
        out.append(
            Gabarit(
                entry[NAME_KEY],
                _texts(entry.get(PROPERTIES_KEY), f"{where}.{PROPERTIES_KEY}"),
                tuple(c for c, _t in _known(_cases(entry.get(CASES_KEY), f"{where}.{CASES_KEY}"))),
                tuple(_known(_cases(entry.get(TITLES_KEY), f"{where}.{TITLES_KEY}", True))),
                seen,
                _cap(entry.get(CAP_KEY)),
            )
        )
    return out


def problems(path: str, data: Mapping[str, Any]) -> list[Problem]:
    """Ce qu'un fichier écrit à la main peut porter de faux, signalé sur le fichier sans
    bloquer le reste : un nom vide, avec un point, invalide ou déjà pris ; une case au sens
    inconnu ; un plafond qui n'est pas un entier positif. La section doit être lisible
    (`parse_gabarits`)."""
    found: list[Problem] = []
    names: set[str] = set()
    for entry in data.get(GABARITS_KEY) or []:
        name = str(entry[NAME_KEY])
        code = _name_problem(name.strip())
        if code is None and name in names:
            code = "gabarit_name_taken"
        if code is not None:
            found.append(Problem(path, code, name, field=GABARITS_KEY))
        names.add(name)
        cap = entry.get(CAP_KEY)
        if cap is not None and not _valid_cap(cap):
            found.append(
                Problem(path, "gabarit_cap_invalid", f"{name} : {_shown(cap)}", field=GABARITS_KEY)
            )
        for key in (CASES_KEY, TITLES_KEY):
            for case in entry.get(key) or []:
                if case["sens"] not in DIRECTIONS:
                    found.append(
                        Problem(
                            path,
                            "gabarit_direction_unknown",
                            f"{name} : {case['relation']}/{case['sens']}",
                            field=GABARITS_KEY,
                        )
                    )
    return found


def gabarits_section(items: Iterable[Gabarit]) -> list[dict[str, Any]] | None:
    """La section à écrire, dans l'ordre (None : retirée)."""
    return [item.payload() for item in items] or None


# --- Écriture : nettoyage et refus nommés -----------------------------------------------


def _name_problem(name: str) -> str | None:
    if not name:
        return "gabarit_name_empty"
    if "." in name:
        return "gabarit_name_dot"
    if not is_valid_slug(name):
        return "gabarit_name_invalid"
    return None


def _title(text: str) -> str:
    """Un titre sur une ligne : rogné, blancs intérieurs réduits à une espace."""
    return re.sub(r"\s+", " ", text).strip()


def normalized(item: Gabarit) -> Gabarit:
    """Le gabarit tel qu'il s'écrit : nom rogné, titres sur une ligne, un titre vide retiré
    (le titre calculé reste), chaque entrée une seule fois."""
    titles: dict[Case, str] = {}
    for case, text in item.titles:
        if _title(text):
            titles[case] = _title(text)
    seen = item.seen
    if seen is not None:
        seen = Seen(tuple(dict.fromkeys(seen.properties)), tuple(dict.fromkeys(seen.cases)))
    return Gabarit(
        item.name.strip(),
        tuple(dict.fromkeys(item.unchecked_properties)),
        tuple(dict.fromkeys(item.unchecked_cases)),
        tuple(titles.items()),
        seen,
        item.cap,
    )


def check(items: list[Gabarit]) -> None:
    """Refus nommés, sur la première entrée fautive (rang à partir de 1) : un nom vide,
    avec un point, qui n'est pas un slug ou déjà pris dans le type ; une case au sens
    inconnu ; un titre de plus de `MAX_TITLE` caractères ; un plafond de lignes par section
    sous `MIN_CAP`. Les gabarits sont normalisés."""
    names: set[str] = set()
    for rank, item in enumerate(items, start=1):
        code = _name_problem(item.name)
        if code == "gabarit_name_empty":
            raise CartographieError(code, status=400, rank=rank)
        if code is not None:
            raise CartographieError(code, status=400, rank=rank, name=item.name)
        if item.name in names:
            raise CartographieError("gabarit_name_taken", status=400, rank=rank, name=item.name)
        names.add(item.name)
        cases = [*item.unchecked_cases, *(c for c, _t in item.titles)]
        if item.seen is not None:
            cases += item.seen.cases
        for case in cases:
            if case.direction not in DIRECTIONS:
                raise CartographieError(
                    "gabarit_direction_unknown",
                    status=400,
                    rank=rank,
                    name=item.name,
                    relation=case.relation,
                    direction=case.direction,
                )
        for case, text in item.titles:
            if len(text) > MAX_TITLE:
                raise CartographieError(
                    "gabarit_title_too_long",
                    status=400,
                    rank=rank,
                    name=item.name,
                    relation=case.relation,
                    direction=case.direction,
                    max=MAX_TITLE,
                )
        if not _valid_cap(item.cap):
            raise CartographieError(
                "gabarit_cap_invalid", status=400, rank=rank, name=item.name, min=MIN_CAP
            )


def _setting(
    item: Gabarit,
) -> tuple[frozenset[str], frozenset[Case], frozenset[tuple[Case, str]], int]:
    return (
        frozenset(item.unchecked_properties),
        frozenset(item.unchecked_cases),
        frozenset(item.titles),
        item.cap,
    )


def with_seen(items: Iterable[Gabarit], saved: Iterable[Gabarit], seen: Seen) -> list[Gabarit]:
    """Les gabarits à écrire, avec leur `vus` : l'arbre `seen` pour un gabarit réglé (nom
    nouveau, ou ce qui est décoché, retitré ou plafonné change, l'ordre des listes n'y
    comptant pas),
    le `vus` enregistré pour un gabarit inchangé. Ce qui est apparu depuis le dernier
    réglage d'un gabarit reste ainsi signalé tant qu'on ne le règle pas, même quand on en
    règle un autre du même type."""
    before: dict[str, Gabarit] = {}
    for item in saved:
        before.setdefault(item.name, item)
    out: list[Gabarit] = []
    for item in items:
        old = before.get(item.name)
        kept = old is not None and _setting(old) == _setting(item)
        out.append(replace(item, seen=old.seen if kept and old is not None else seen))
    return out


def producing(items: Iterable[Gabarit]) -> list[Gabarit]:
    """Les gabarits qui produisent des fiches, dans l'ordre du fichier : un nom invalide
    (écrit à la main) n'en produit pas ; de deux gabarits du même nom, seul le premier en
    produit (les deux sont signalés par `problems`)."""
    out: dict[str, Gabarit] = {}
    for item in items:
        if _name_problem(item.name) is None and item.name not in out:
            out[item.name] = item
    return list(out.values())


def cleaned(item: Gabarit, properties: Iterable[str], relations: Iterable[str]) -> Gabarit:
    """Le gabarit sans les entrées qui ne désignent plus rien : une propriété absente des
    propriétés du type, un type de relation absent de l'espace."""
    props, rels = set(properties), set(relations)
    seen = item.seen
    if seen is not None:
        seen = Seen(
            tuple(p for p in seen.properties if p in props),
            tuple(c for c in seen.cases if c.relation in rels),
        )
    return Gabarit(
        item.name,
        tuple(p for p in item.unchecked_properties if p in props),
        tuple(c for c in item.unchecked_cases if c.relation in rels),
        tuple((c, t) for c, t in item.titles if c.relation in rels),
        seen,
        item.cap,
    )


# --- La fiche : emplacement et en-tête ---------------------------------------------------


def fiche_path(type_slug: str, stem: str, gabarit: str) -> str:
    """Le chemin de la fiche d'un objet pour un gabarit : `stem` est le nom du fichier de
    l'objet sans son extension."""
    return f"{GENERATED_DIR}/{type_slug}/{stem}.{gabarit}{FICHE_SUFFIX}"


def fiche_path_of(object_file: str, gabarit: str) -> str:
    """Le chemin de la fiche de l'objet rangé dans `object_file`
    (`cartographie/objets/<type>/<objet>.yaml`) pour un gabarit."""
    folder, name = posixpath.split(object_file)
    parent, type_slug = posixpath.split(folder)
    if parent != OBJECTS_DIR or not type_slug or not name.endswith(OBJECT_SUFFIX):
        raise ValueError(f"{object_file} : pas le fichier d'un objet de la cartographie")
    return fiche_path(type_slug, name[: -len(OBJECT_SUFFIX)], gabarit)


def fiche_of_path(path: str) -> tuple[str, str, str] | None:
    """(type, objet, gabarit) d'un chemin de fiche ; None pour tout autre chemin."""
    folder, name = posixpath.split(path)
    parent, type_slug = posixpath.split(folder)
    if parent != GENERATED_DIR or not type_slug or not name.endswith(FICHE_SUFFIX):
        return None
    stem, dot, gabarit = name[: -len(FICHE_SUFFIX)].rpartition(".")
    if not dot or not stem or not gabarit:
        return None
    return type_slug, stem, gabarit


def fiche_header(type_slug: str, key: str, gabarit: str) -> str:
    """L'en-tête YAML d'une fiche : son type, la clé de son objet et son gabarit. Rendu
    par le YAML sûr : une valeur qui se lirait autrement qu'en texte (`NO`, `null`) est
    mise entre guillemets."""
    body = yaml.safe_dump(
        {"type": type_slug, "cle": key, "gabarit": gabarit},
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=1_000_000,
    )
    return f"{_HEADER_FENCE}\n{body}{_HEADER_FENCE}\n"


def split_fiche(text: str) -> tuple[dict[str, Any] | None, str]:
    """(en-tête, corps) d'une fiche. Sans en-tête lisible (fichier modifié à la main) :
    (None, le texte entier)."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != _HEADER_FENCE:
        return None, text
    for index in range(1, len(lines)):
        if lines[index].rstrip("\r\n") == _HEADER_FENCE:
            try:
                header = yaml.safe_load("".join(lines[1:index]))
            except yaml.YAMLError:
                return None, text
            if not isinstance(header, dict):
                return None, text
            return {str(k): v for k, v in header.items()}, "".join(lines[index + 1 :])
    return None, text
