"""Format et rangement d'un thème (enabler docflow c652580c, epic « Thèmes — des
répertoires thématiques de raccourcis vers la cartographie et la documentation »).

Décisions de Gael (3 et 4 décembre 2026) :

- **un répertoire par thème**, `themes/<slug>/` : le slug est le nom du répertoire, proposé
  depuis le label à la création, et ne change plus ensuite (renommer change le label) ;
- dans ce répertoire, **`manifest.yaml`** : le label, la description et la liste des
  références. « C'est un répertoire en prévision de plus tard au cas où on veut ajouter
  des choses en dur dans le répertoire » ;
- une **référence** est un raccourci vers un élément qui vit **à son emplacement
  habituel** : objet de la cartographie, modèle, séquence, processus BPMN, décision DMN,
  document de l'espace Documentation. Retirer une référence efface le lien, jamais
  l'original ; supprimer un thème ne touche à aucun original ;
- les **documents locaux au thème** sont des fichiers Markdown rangés dans le répertoire
  du thème, au format des documents locaux de la Documentation (`documentation/format.py`).
  Ils partent avec le thème quand on le supprime ;
- un même élément peut être référencé par plusieurs thèmes ; un thème ne référence pas
  deux fois le même élément.

```
themes/<slug>/
  manifest.yaml          ← label, description, références
  <slug>.md              ← document local au thème : du Markdown, rien d'autre

label: Parcours client
description: Ce que traverse un client, de la commande à la facture.
references:
- type: carto_objet
  id: application/APP-CRM
- type: sequence
  id: SEQ-COMMANDE
- type: documentation
  id: architecture/guide
```

**Une référence** porte l'identifiant que l'application emploie déjà, jamais un chemin :
`type` est le nom du type de document du registre (`mcp_surface/document_types.py`) et
`id` l'identité du document telle que l'index des documents l'écrit (champs d'identité
dans l'ordre du registre, séparés par `/` ; Conventions — index des documents, docflow
ossie-studio, Documentation).
`<type>:<id>` est donc la clé du document dans l'index (`Reference.key`).

Le type, la forme de l'identité, et ce qui fait que l'élément existe :

- objet de la cartographie (relation comprise) : `carto_objet`, `<type>/<CLÉ>` ; l'objet
  se lit à son chemin (`definitions.links.find_object`) ;
- modèle : `carto_modele`, `<slug>` ; `cartographie/modeles/<slug>.modele.yaml` ;
- séquence : `sequence`, `<CLÉ>` ; `cartographie/sequences/<clé>.mmd` ;
- processus BPMN : `processus`, `<CLÉ>` ; `cartographie/processus/<clé>.bpmn` ;
- décision DMN : `decision`, `<CLÉ>` ; `cartographie/decisions/<clé>.dmn` ;
- document de la Documentation : `documentation`, `<répertoire>/<slug>` ; le document se
  trouve sous `documentation/` (`documentation.format.find_document`).

L'existence se lit dans la copie de travail, par le chemin que le service de l'élément
déduit de son identité : une lecture de fichier par référence, sans index ni base.

**Ordre des références** : par type, dans l'ordre de cette liste (celui des répertoires
de l'écran), puis par identité. L'ordre ne dépend pas de celui des ajouts : même thème,
mêmes octets, et deux personnes qui ajoutent chacune un élément n'écrivent pas la même
ligne.

**Lecture qui signale sans bloquer** : un manifeste illisible est signalé, les autres
thèmes restent lus. Une référence vers un élément disparu reste dans le thème, qui reste
lisible ; `broken_references` les liste (la validation avant publication les contrôlera).
Une référence mal écrite à la main (type inconnu, identité mal formée, doublon) est
signalée, et gardée telle quelle tant qu'on ne la retire pas. Un fichier que rien ne
reconnaît dans le répertoire d'un thème est signalé, jamais supprimé.

Écriture déterministe, dans la copie de travail du brouillon : le travail vit dans Git
(règle « Git source de vérité »), jamais en base.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.cartographie.decision import decision_path
from ossie_studio.cartographie.diagram import diagram_path
from ossie_studio.cartographie.model import is_valid_key
from ossie_studio.cartographie.process import process_path
from ossie_studio.cartographie.sequence import sequence_path
from ossie_studio.definitions.format import fold
from ossie_studio.definitions.links import find_object, is_object_ref
from ossie_studio.documentation import format as documents
from ossie_studio.documentation.format import Document, DocumentationError
from ossie_studio.referentiels.model import dump_model
from ossie_studio.slugs import SLUG_MAX_LENGTH, is_valid_slug, slugify
from ossie_studio.tree_guard import (
    crosses_link,
    is_plain_dir,
    is_plain_file,
    read_plain_text,
)

THEMES_DIR = "themes"
MANIFEST = "manifest.yaml"
LABEL_MAX_LENGTH = 200

# Les clés du manifeste.
LABEL_KEY = "label"
DESCRIPTION_KEY = "description"
REFERENCES_KEY = "references"
TYPE_KEY = "type"
ID_KEY = "id"

# Les types d'éléments qu'un thème référence : les noms du registre des types de document.
CARTO_OBJECT = "carto_objet"
CARTO_MODEL = "carto_modele"
SEQUENCE = "sequence"
PROCESS = "processus"
DECISION = "decision"
DOCUMENTATION = "documentation"

# Dans le répertoire d'un thème, ce fichier n'est pas un document.
_RESERVED = frozenset({MANIFEST})


# --- Les éléments référencés ----------------------------------------------------------------


@dataclass(frozen=True)
class _Kind:
    """Ce que le format sait d'un type d'élément : les champs de son identité (ceux du
    registre, dans son ordre), si une identité est bien formée, et si l'élément existe
    dans la copie de travail."""

    fields: tuple[str, ...]
    is_id: Callable[[str], bool]
    exists: Callable[[Path, str], bool]


def _file(path_of: Callable[[str], str]) -> Callable[[Path, str], bool]:
    """L'élément existe quand son fichier est là : le chemin est celui que son service
    déduit de son identité (le même que pour l'ouvrir ou le supprimer)."""

    def exists(root: Path, ident: str) -> bool:
        # Un lien symbolique n'est pas l'élément (ticket 15e80eea) : répondre « présent »
        # dirait si sa cible existe sur le serveur.
        return is_plain_file(root, root / path_of(ident))

    return exists


def _object_exists(root: Path, ident: str) -> bool:
    return find_object(root, ident) is not None


def _document_exists(root: Path, ident: str) -> bool:
    return documents.find_document(root, ident) is not None


# Dans l'ordre des répertoires de l'écran : objets, modèles, séquences, processus,
# décisions, documents.
_KINDS: dict[str, _Kind] = {
    CARTO_OBJECT: _Kind(("type", "key"), is_object_ref, _object_exists),
    CARTO_MODEL: _Kind(("slug",), is_valid_slug, _file(diagram_path)),
    SEQUENCE: _Kind(("key",), is_valid_key, _file(sequence_path)),
    PROCESS: _Kind(("key",), is_valid_key, _file(process_path)),
    DECISION: _Kind(("key",), is_valid_key, _file(decision_path)),
    DOCUMENTATION: _Kind(("path",), documents.is_valid_id, _document_exists),
}
REFERENCE_TYPES: tuple[str, ...] = tuple(_KINDS)


# --- Modèle ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reference:
    """Un raccourci vers un élément : le type de document du registre et l'identité du
    document telle que l'index l'écrit (`application/APP-CRM`, `SEQ-COMMANDE`,
    `architecture/guide`)."""

    type: str
    id: str

    @property
    def key(self) -> str:
        """La clé du document dans l'index des documents : `<type>:<identité>`."""
        return f"{self.type}:{self.id}"

    def is_valid(self) -> bool:
        """Le type est connu et l'identité bien formée pour ce type (l'élément peut ne
        plus exister : voir `reference_exists`)."""
        kind = _KINDS.get(self.type)
        return kind is not None and kind.is_id(self.id)

    def mapping(self) -> dict[str, str]:
        return {TYPE_KEY: self.type, ID_KEY: self.id}


@dataclass(frozen=True)
class Theme:
    """Un thème : son slug (le nom de son répertoire), son label, sa description et ses
    références, sans doublon et dans l'ordre du format."""

    slug: str
    label: str
    description: str = ""
    references: tuple[Reference, ...] = ()

    def has(self, reference: Reference) -> bool:
        return reference in self.references

    def mapping(self) -> dict[str, Any]:
        """Le manifeste : le slug n'y est pas, c'est le nom du répertoire."""
        out: dict[str, Any] = {LABEL_KEY: self.label}
        if self.description:
            out[DESCRIPTION_KEY] = self.description
        if self.references:
            out[REFERENCES_KEY] = [r.mapping() for r in self.references]
        return out


@dataclass(frozen=True)
class ThemeProblem:
    """Un problème vu à la lecture : le fichier (ou le répertoire) en cause, un code stable
    et ses arguments, traduits par l'écran."""

    path: str
    code: str
    args: dict[str, str] = field(default_factory=dict)

    def payload(self) -> dict[str, object]:
        return {"path": self.path, "code": self.code, "args": dict(self.args)}


class ThemeError(Exception):
    """Une écriture refusée, un thème introuvable ou un manifeste illisible : un code
    stable et ses arguments."""

    def __init__(self, code: str, **args: str) -> None:
        super().__init__(code)
        self.code = code
        self.args_dict = args


@dataclass
class Themes:
    """Les thèmes lus (triés par label), et les problèmes vus à la lecture."""

    themes: list[Theme] = field(default_factory=list)
    problems: list[ThemeProblem] = field(default_factory=list)

    def get(self, slug: str) -> Theme | None:
        return next((t for t in self.themes if t.slug == slug), None)

    def problems_of(self, slug: str) -> list[ThemeProblem]:
        """Les problèmes du thème : son manifeste et les fichiers de son répertoire."""
        folder = theme_dir(slug)
        return [p for p in self.problems if p.path == folder or p.path.startswith(f"{folder}/")]


# --- Chemins (toujours déduits du slug, jamais choisis) ------------------------------------


def theme_dir(slug: str) -> str:
    return f"{THEMES_DIR}/{slug}"


def manifest_path(slug: str) -> str:
    return f"{THEMES_DIR}/{slug}/{MANIFEST}"


def suggest_slug(label: str) -> str:
    """Le slug proposé à la création, déduit du label comme le fait l'écran
    (`frontend/src/slug.ts`) ; vide quand le label n'a aucun caractère exploitable. Ce
    n'est qu'une proposition : un slug déjà pris est refusé, jamais suffixé."""
    return slugify(label, fallback="")[:SLUG_MAX_LENGTH].strip("-")


def identity_of(reference: Reference) -> dict[str, str]:
    """L'identité d'une référence bien formée, par champ du registre des types de
    document (`{"type": "application", "key": "APP-CRM"}`) : ce que demandent ses
    primitives pour lire le document."""
    names = _KINDS[reference.type].fields if reference.type in _KINDS else ()
    return dict(zip(names, reference.id.split("/", len(names) - 1), strict=False))


def _order(reference: Reference) -> tuple[int, str, str]:
    """Par type dans l'ordre du format (un type inconnu, écrit à la main, après les
    autres), puis par identité."""
    known = reference.type in _KINDS
    rank = REFERENCE_TYPES.index(reference.type) if known else len(REFERENCE_TYPES)
    return rank, reference.type, reference.id


def _ordered(references: Iterable[Reference]) -> tuple[Reference, ...]:
    """Sans doublon, dans l'ordre du format."""
    return tuple(sorted(dict.fromkeys(references), key=_order))


# --- Le manifeste ----------------------------------------------------------------------------


def _text(value: Any) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    return str(value)


def _label(value: str) -> str:
    """Un label tient sur une ligne : blancs de bord retirés, blancs intérieurs unifiés."""
    return " ".join(value.split())


def _entries(raw: Any) -> tuple[list[Reference], bool]:
    """Les références d'une rubrique (liste d'objets `type` et `id`, deux textes), et vrai
    si la rubrique est bien formée (absente comprise)."""
    if raw is None:
        return [], True
    if not isinstance(raw, list):
        return [], False
    out: list[Reference] = []
    ok = True
    for item in raw:
        kind = item.get(TYPE_KEY) if isinstance(item, dict) else None
        ident = item.get(ID_KEY) if isinstance(item, dict) else None
        if not isinstance(kind, str) or not isinstance(ident, str):
            ok = False
            continue
        reference = Reference(kind.strip(), ident.strip())
        if not reference.type or not reference.id:
            ok = False
            continue
        out.append(reference)
    return out, ok


def parse_manifest(slug: str, text: str) -> tuple[Theme, list[ThemeProblem]]:
    """Le thème d'un manifeste, lu sans le bloquer, et ce qui y est mal écrit : label
    absent (le thème prend son slug pour label), rubrique des références mal formée (les
    entrées qui ne sont pas un `type` et un `id` sont écartées), référence en double, de
    type inconnu ou d'identité mal formée (gardée : elle se retire comme les autres).
    Lève ThemeError « theme_unreadable » pour un YAML illisible ou qui n'est pas un
    objet."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ThemeError("theme_unreadable", slug=slug, detail=str(exc)) from None
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ThemeError("theme_unreadable", slug=slug, detail="objet attendu")
    path = manifest_path(slug)
    problems: list[ThemeProblem] = []
    label = _label(_text(data.get(LABEL_KEY)))
    if not label:
        problems.append(ThemeProblem(path, "theme_label_missing", {"slug": slug}))
    found, ok = _entries(data.get(REFERENCES_KEY))
    if not ok:
        problems.append(ThemeProblem(path, "theme_references_invalid", {"slug": slug}))
    seen: set[Reference] = set()
    for reference in found:
        args = {"slug": slug, "type": reference.type, "id": reference.id}
        if reference in seen:
            problems.append(ThemeProblem(path, "theme_reference_duplicate", args))
            continue
        seen.add(reference)
        if reference.type not in _KINDS:
            problems.append(ThemeProblem(path, "theme_reference_type_unknown", args))
        elif not reference.is_valid():
            problems.append(ThemeProblem(path, "theme_reference_id_invalid", args))
    theme = Theme(
        slug=slug,
        label=label or slug,
        description=_text(data.get(DESCRIPTION_KEY)).strip(),
        references=_ordered(found),
    )
    return theme, problems


def dump_manifest(theme: Theme) -> str:
    """Le manifeste d'un thème : même thème, mêmes octets."""
    return dump_model(theme.mapping())


# --- Lecture ---------------------------------------------------------------------------------


def _is_trace(folder: Path) -> bool:
    """Un répertoire qui ne contient aucun fichier, à aucun niveau. Git ne garde pas un
    répertoire vide : celui-ci n'est qu'une trace de la copie de travail (un thème supprimé
    dans le brouillon y laisse son répertoire, vidé de ses fichiers ; ticket eae7f3df).
    Ce n'est ni un thème ni un problème : il est ignoré, et son slug reste libre."""
    return (
        folder.is_dir()
        and not folder.is_symlink()
        and not any(not p.is_dir() or p.is_symlink() for p in folder.rglob("*"))
    )


def _folder(root: Path, slug: str) -> Path | None:
    """Le répertoire du thème, s'il existe (un lien symbolique n'en est pas un, un
    répertoire sans aucun fichier non plus : `_is_trace`)."""
    if not is_valid_slug(slug):
        return None
    folder = root / theme_dir(slug)
    # `is_plain_dir` : le répertoire du thème n'est pas un lien, `themes/` non plus
    # (ticket 15e80eea).
    if not is_plain_dir(root, folder) or _is_trace(folder):
        return None
    return folder


def _load(root: Path, slug: str) -> tuple[Theme, list[ThemeProblem]]:
    """Le thème d'un répertoire qui existe. Lève ThemeError « theme_manifest_missing »
    (répertoire sans manifeste) ou « theme_unreadable »."""
    file = root / manifest_path(slug)
    # Un manifeste qui est un lien symbolique n'est pas lu (ticket 15e80eea) : son label
    # et sa description, affichés, seraient le contenu d'un fichier du serveur.
    if not is_plain_file(root, file):
        raise ThemeError("theme_manifest_missing", slug=slug)
    try:
        text = read_plain_text(root, file)
    except (OSError, UnicodeDecodeError) as exc:
        raise ThemeError("theme_unreadable", slug=slug, detail=str(exc)) from None
    return parse_manifest(slug, text)


def _sort_key(theme: Theme) -> tuple[str, str]:
    return fold(theme.label), theme.slug


def _entries_of(root: Path) -> list[Path]:
    """Ce que contient `themes/`, par nom ; ni fichier caché, ni lien symbolique, ni
    répertoire sans aucun fichier (`_is_trace`)."""
    base = root / THEMES_DIR
    if not is_plain_dir(root, base):
        return []
    return sorted(
        (
            p
            for p in base.iterdir()
            if not p.name.startswith(".") and not p.is_symlink() and not _is_trace(p)
        ),
        key=lambda p: p.name,
    )


def _manifest(root: Path, slug: str) -> tuple[Theme | None, list[ThemeProblem]]:
    """Le thème d'un répertoire et les problèmes de son manifeste ; None, et le problème,
    quand le manifeste manque ou ne se lit pas."""
    try:
        return _load(root, slug)
    except ThemeError as exc:
        missing = exc.code == "theme_manifest_missing"
        path = theme_dir(slug) if missing else manifest_path(slug)
        return None, [ThemeProblem(path, exc.code, dict(exc.args_dict))]


def read_themes(root: Path) -> Themes:
    """Lit les thèmes de l'espace et ce qui cloche dans `themes/` : manifeste absent ou
    illisible (le thème n'est pas rendu, les autres restent lus), références mal écrites,
    fichiers que rien ne reconnaît. Ne dit rien des éléments disparus : voir
    `broken_references`."""
    out = Themes()
    for entry in _entries_of(root):
        name = entry.name
        if not entry.is_dir():
            out.problems.append(ThemeProblem(theme_dir(name), "theme_file_unknown", {"name": name}))
            continue
        if not is_valid_slug(name):
            out.problems.append(ThemeProblem(theme_dir(name), "theme_slug_invalid", {"slug": name}))
            continue
        theme, problems = _manifest(root, name)
        if theme is not None:
            out.themes.append(theme)
        out.problems.extend(problems)
        out.problems.extend(_local(root, name)[1])
    out.themes.sort(key=_sort_key)
    return out


def read_theme(root: Path, slug: str) -> Theme | None:
    """Le thème de slug `slug`, ou None s'il n'existe pas. Lève ThemeError pour un
    répertoire sans manifeste (« theme_manifest_missing ») ou un manifeste illisible
    (« theme_unreadable »)."""
    if _folder(root, slug) is None:
        return None
    return _load(root, slug)[0]


def reference_exists(root: Path, reference: Reference) -> bool:
    """L'élément que désigne la référence existe dans la copie de travail. Faux aussi pour
    une référence mal formée : elle ne mène nulle part."""
    return reference.is_valid() and _KINDS[reference.type].exists(root, reference.id)


def broken_references(root: Path, theme: Theme) -> list[Reference]:
    """Les références cassées du thème, dans son ordre : celles dont l'élément a disparu
    (supprimé, déplacé ou renommé ailleurs) et celles qui sont mal formées. Le thème
    reste lisible ; rien n'est retiré ni remplacé."""
    return [r for r in theme.references if not reference_exists(root, r)]


def themes_referencing(root: Path, reference: Reference) -> list[Theme]:
    """Les thèmes qui contiennent l'élément, triés par label (« Ajouter dans un thème » :
    ceux où il est déjà). Un thème illisible n'en fait pas partie."""
    slugs = [p.name for p in _entries_of(root) if p.is_dir() and is_valid_slug(p.name)]
    themes = (_manifest(root, slug)[0] for slug in slugs)
    return sorted((t for t in themes if t is not None and t.has(reference)), key=_sort_key)


# --- Écritures (déterministes, dans la copie de travail du brouillon) ---------------------


def _write(root: Path, theme: Theme) -> Theme:
    target = root / manifest_path(theme.slug)
    # Jamais à travers un lien symbolique du dépôt (ticket 15e80eea) : `themes/`, le
    # répertoire du thème ou son manifeste liés feraient écrire dans un dossier du serveur.
    if crosses_link(root, target):
        raise ThemeError("draft_path_invalid", slug=theme.slug)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dump_manifest(theme), encoding="utf-8")
    return theme


def _checked_label(label: str, slug: str) -> str:
    label = _label(label)
    if not label:
        raise ThemeError("theme_label_missing", slug=slug)
    if len(label) > LABEL_MAX_LENGTH:
        raise ThemeError("theme_label_too_long", slug=slug)
    return label


def _existing(root: Path, slug: str) -> Theme:
    """Le thème à modifier. Refuse un thème introuvable, sans manifeste ou illisible : on
    ne réécrit pas un manifeste qu'on n'a pas su lire."""
    if _folder(root, slug) is None:
        raise ThemeError("theme_not_found", slug=slug)
    return _load(root, slug)[0]


def _checked_free(root: Path, slug: str) -> None:
    """Refuse (ThemeError) un slug invalide, ou déjà pris : le répertoire existe, quel que
    soit l'état de son manifeste. Un répertoire sans aucun fichier ne compte pas
    (`_is_trace`) : son slug reste libre."""
    if not is_valid_slug(slug):
        raise ThemeError("theme_slug_invalid", slug=slug)
    folder = root / theme_dir(slug)
    if (folder.exists() or folder.is_symlink()) and not _is_trace(folder):
        raise ThemeError("theme_slug_taken", slug=slug)


def create_theme(root: Path, slug: str, label: str, description: str = "") -> Theme:
    """Crée le thème : son répertoire et son manifeste, sans référence. Refuse
    (ThemeError, rien d'écrit) un slug invalide (minuscules, chiffres, tirets), un slug
    déjà pris — le répertoire existe, quel que soit l'état de son manifeste ; un
    répertoire sans aucun fichier ne compte pas (`_is_trace`) —, un label vide ou trop
    long."""
    _checked_free(root, slug)
    label = _checked_label(label, slug)
    return _write(root, Theme(slug, label, description.strip()))


def update_theme(
    root: Path, slug: str, *, label: str | None = None, description: str | None = None
) -> Theme:
    """Change le label, la description, ou les deux (None : inchangé) ; le slug, donc le
    répertoire du thème, ses références et ses documents locaux, ne bougent pas. Refuse
    un thème introuvable ou illisible, un label vide ou trop long."""
    theme = _existing(root, slug)
    if label is not None:
        theme = replace(theme, label=_checked_label(label, slug))
    if description is not None:
        theme = replace(theme, description=description.strip())
    return _write(root, theme)


def delete_theme(root: Path, slug: str) -> None:
    """Supprime le thème : son répertoire entier, donc son manifeste et ses documents
    locaux (marqués supprimés dans le brouillon). Les éléments référencés ne sont pas
    touchés : ils vivent ailleurs. Un thème au manifeste illisible se supprime aussi."""
    folder = _folder(root, slug)
    if folder is None:
        raise ThemeError("theme_not_found", slug=slug)
    shutil.rmtree(folder)


def _checked_new(root: Path, slug: str, reference: Reference) -> None:
    """Une référence qu'on ajoute désigne un élément qui existe."""
    args = {"slug": slug, "type": reference.type, "id": reference.id}
    if reference.type not in _KINDS:
        raise ThemeError("theme_reference_type_unknown", **args)
    if not reference.is_valid():
        raise ThemeError("theme_reference_id_invalid", **args)
    if not reference_exists(root, reference):
        raise ThemeError("theme_reference_unknown", **args)


def add_references(root: Path, slug: str, references: Iterable[Reference]) -> Theme:
    """Ajoute des références au thème et rend le thème écrit. Une référence déjà présente
    n'est pas ajoutée une seconde fois (ni signalée : l'ajout est sans effet). Tout ou
    rien : un type inconnu, une identité mal formée ou un élément qui n'existe pas refuse
    l'ajout entier, rien n'est écrit. Les références déjà là dont l'élément a disparu
    restent."""
    theme = _existing(root, slug)
    added: list[Reference] = []
    for given in references:
        reference = Reference(given.type.strip(), given.id.strip())
        if theme.has(reference) or reference in added:
            continue
        _checked_new(root, slug, reference)
        added.append(reference)
    if not added:
        return theme
    return _write(root, replace(theme, references=_ordered([*theme.references, *added])))


def remove_reference(root: Path, slug: str, reference: Reference) -> Theme:
    """Retire une référence du thème et rend le thème écrit : le lien est effacé, jamais
    l'élément. Une référence cassée ou mal formée se retire de la même façon. Refuse une
    référence que le thème ne contient pas."""
    theme = _existing(root, slug)
    if not theme.has(reference):
        raise ThemeError(
            "theme_reference_not_in_theme", slug=slug, type=reference.type, id=reference.id
        )
    kept = tuple(r for r in theme.references if r != reference)
    return _write(root, replace(theme, references=kept))


def save_theme(
    root: Path,
    slug: str,
    label: str,
    description: str,
    references: Iterable[Reference],
    *,
    create: bool,
) -> Theme:
    """Écrit le thème entier d'un seul geste — son label, sa description et la liste de ses
    références — et rend le thème écrit (ticket 12843b76 : une primitive commune écrit un
    document complet). Tout ou rien, rien n'est écrit avant le dernier contrôle.

    À la création, les refus de `create_theme` (slug invalide ou déjà pris, label vide ou
    trop long) ; à la modification, ceux de `update_theme` (thème introuvable, sans
    manifeste ou illisible). Les références sont comparées à celles du thème : une
    référence **nouvelle** doit désigner un élément qui existe (les refus de
    `add_references`) ; une référence déjà là est gardée même cassée ; une référence
    absente de la liste est retirée — le lien seulement, jamais l'élément."""
    if create:
        _checked_free(root, slug)
        current: Theme | None = None
    else:
        current = _existing(root, slug)
    label = _checked_label(label, slug)
    wanted = _ordered(Reference(r.type.strip(), r.id.strip()) for r in references)
    for reference in wanted:
        if current is None or not current.has(reference):
            _checked_new(root, slug, reference)
    return _write(root, Theme(slug, label, description.strip(), wanted))


# --- « Ajouter dans un thème » : les thèmes d'un élément (ticket c3b4d25d) -----------------


@dataclass(frozen=True)
class MembershipChange:
    """Ce qu'a changé « Ajouter dans un thème » pour un élément : les thèmes qui l'ont
    reçu et ceux qui l'ont perdu (leurs slugs, triés par label)."""

    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()


def set_memberships(root: Path, reference: Reference, slugs: Iterable[str]) -> MembershipChange:
    """Fait que l'élément soit dans les thèmes cités, et dans eux seuls (« Ajouter dans un
    thème », ticket c3b4d25d : la fenêtre coche les thèmes d'un élément, plusieurs à la
    fois). Un thème cité qui ne contient pas l'élément le reçoit ; un thème qui le contient
    et n'est pas cité le perd — le lien seulement, jamais l'élément, comme « Retirer du
    thème ». Rend ce qui a changé ; un thème déjà dans l'état voulu n'est pas réécrit.

    Tout ou rien, rien n'est écrit avant le dernier contrôle. Refuse (ThemeError) un thème
    cité introuvable, sans manifeste ou illisible et, dès qu'un thème doit recevoir
    l'élément, une référence de type inconnu, d'identité mal formée ou vers un élément qui
    n'existe pas (les refus de `add_references`). Une référence déjà là, même cassée ou
    mal écrite, reste où elle est citée et se retire ailleurs. Un thème illisible qui
    n'est pas cité est laissé tel quel : on ne réécrit pas un manifeste qu'on n'a pas su
    lire (`themes_referencing` ne le rend pas)."""
    reference = Reference(reference.type.strip(), reference.id.strip())
    wanted = {slug: _existing(root, slug) for slug in dict.fromkeys(s.strip() for s in slugs)}
    receiving = sorted((t for t in wanted.values() if not t.has(reference)), key=_sort_key)
    losing = [t for t in themes_referencing(root, reference) if t.slug not in wanted]
    if receiving:
        _checked_new(root, receiving[0].slug, reference)
    for theme in receiving:
        _write(root, replace(theme, references=_ordered([*theme.references, reference])))
    for theme in losing:
        kept = tuple(r for r in theme.references if r != reference)
        _write(root, replace(theme, references=kept))
    return MembershipChange(
        added=tuple(t.slug for t in receiving), removed=tuple(t.slug for t in losing)
    )


# --- Documents locaux au thème (le format des documents locaux de la Documentation) -------

# Les refus du service des documents, dits avec les codes du thème.
_DOCUMENT_CODES = {
    "documentation_id_invalid": "theme_document_slug_invalid",
    "documentation_document_exists": "theme_document_exists",
    "documentation_not_found": "theme_document_not_found",
    "documentation_unreadable": "theme_document_unreadable",
    # Une copie de raw ou un lien externe, écrits à la main : pas dans un thème.
    "documentation_readonly": "theme_document_unsupported",
    "documentation_nature_mismatch": "theme_document_unsupported",
}

# Les problèmes de lecture du service des documents, dits avec les codes du thème ; les
# autres (annexe ou lien restés seuls) : un fichier que le thème ne reconnaît pas.
_PROBLEM_CODES = {
    "documentation_unreadable": "theme_document_unreadable",
    "documentation_name_invalid": "theme_document_name_invalid",
    "documentation_directory_name_invalid": "theme_directory_unsupported",
}


def _refused(exc: DocumentationError, slug: str, document: str) -> ThemeError:
    code = _DOCUMENT_CODES.get(exc.code, "theme_document_refused")
    return ThemeError(code, slug=slug, document=document)


def _base(root: Path, slug: str, document: str | None = None) -> str:
    """Le répertoire de base des documents du thème (`themes/<slug>`). Refuse un thème
    introuvable, et un slug de document invalide : un document local est à plat dans le
    répertoire du thème, son identité est son slug."""
    if _folder(root, slug) is None:
        raise ThemeError("theme_not_found", slug=slug)
    if document is not None and not is_valid_slug(document):
        raise ThemeError("theme_document_slug_invalid", slug=slug, document=document)
    return theme_dir(slug)


def _local(root: Path, slug: str) -> tuple[list[Document], list[ThemeProblem]]:
    """Les documents locaux du thème (des `<slug>.md` à plat), et ce que son répertoire
    contient d'autre : un sous-répertoire, une copie de raw ou un lien externe (des
    natures de la Documentation, pas d'un thème), un fichier d'un autre genre. Signalés,
    jamais supprimés."""
    base = theme_dir(slug)
    tree = documents.read_tree(root, base, reserved=_RESERVED)
    found: list[Document] = []
    problems: list[ThemeProblem] = []
    covered: set[str] = set()
    for directory in tree.directories:
        if not directory.parent:
            problems.append(
                ThemeProblem(
                    f"{base}/{directory.id}",
                    "theme_directory_unsupported",
                    {"slug": slug, "name": directory.id},
                )
            )
    for document in tree.documents:
        if document.directory:
            continue  # dans un sous-répertoire, déjà signalé
        if document.nature == documents.NATURE_LOCAL:
            found.append(document)
            continue
        covered.update(document.files)
        args = {"slug": slug, "document": document.id, "nature": document.nature}
        problems.extend(ThemeProblem(f, "theme_document_unsupported", args) for f in document.files)
    for problem in tree.problems:
        inner = problem.path[len(base) + 1 :]
        if "/" in inner or problem.path in covered:
            continue
        code = _PROBLEM_CODES.get(problem.code, "theme_file_unknown")
        problems.append(ThemeProblem(problem.path, code, {"slug": slug, "name": inner}))
    return found, sorted(problems, key=lambda p: (p.path, p.code))


def local_documents(root: Path, slug: str) -> list[Document]:
    """Les documents locaux du thème, triés par slug : pour chacun son identité (son slug
    dans le thème), son titre (premier titre de niveau 1, à défaut son slug) et son
    fichier."""
    _base(root, slug)
    return _local(root, slug)[0]


def read_local_document(root: Path, slug: str, document: str) -> tuple[Document, str]:
    """Un document local du thème et son texte Markdown. Refuse un document introuvable,
    illisible, ou qui n'est pas un document local."""
    base = _base(root, slug, document)
    try:
        found, text = documents.read_document(root, document, base)
    except DocumentationError as exc:
        raise _refused(exc, slug, document) from None
    if found.nature != documents.NATURE_LOCAL:
        raise ThemeError("theme_document_unsupported", slug=slug, document=document)
    return found, text


def save_local_document(
    root: Path, slug: str, document: str, text: str, *, create: bool
) -> Document:
    """Écrit un document local du thème (`themes/<slug>/<document>.md`, du Markdown et
    rien d'autre) et rend le document écrit. Refuse un thème introuvable, un slug de
    document invalide ou déjà pris à la création, un document introuvable à la
    modification."""
    base = _base(root, slug, document)
    try:
        return documents.save_local(root, document, text, create=create, base=base)
    except DocumentationError as exc:
        raise _refused(exc, slug, document) from None


def delete_local_document(root: Path, slug: str, document: str) -> None:
    """Supprime un document local du thème (marqué supprimé dans le brouillon)."""
    base = _base(root, slug, document)
    found = documents.find_document(root, document, base)
    if found is None:
        raise ThemeError("theme_document_not_found", slug=slug, document=document)
    if found.nature != documents.NATURE_LOCAL:
        raise ThemeError("theme_document_unsupported", slug=slug, document=document)
    (root / found.file).unlink()
