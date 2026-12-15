"""Lecture et écriture des référentiels dans la vue d'une branche (`root`).

Fonctions pures sur le dossier de travail : elles vérifient tout **avant**
d'écrire et lèvent ReferentielError sinon. L'écriture dans le brouillon de la
personne passe par `service.py`.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ossie_studio.imports import files
from ossie_studio.imports.columns import follow_renames, rename_template_keys
from ossie_studio.imports.declaration import Import, ImportDeclaration
from ossie_studio.imports.engine import ExampleError, read_example
from ossie_studio.imports.errors import ImportsError
from ossie_studio.property_conditions import check_conditions, with_renamed_conditions
from ossie_studio.property_controls import (
    check_controls,
    check_units,
    with_renamed_templates,
    without_unfit_controls,
    without_unfit_units,
)
from ossie_studio.property_display import check_display, needs_icons, without_stale_display
from ossie_studio.property_help import check_help
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.model import (
    dump_model,
    load_model,
    model_internal,
    model_key,
    validate_model,
)
from ossie_studio.referentiels.values import (
    dump_values,
    key_of,
    load_values,
    sorted_values,
    validate_values,
)
from ossie_studio.roundtrip import write_document
from ossie_studio.schema_extend import (
    ExtendUnreadable,
    followed,
    property_renames,
    property_settings,
    read_extend,
    write_property_settings,
)
from ossie_studio.slugs import is_valid_slug
from ossie_studio.tree_guard import crosses_link, is_plain_file

REFERENTIELS_DIR = "referentiels"
MODEL_FILE = "modele.schema.yaml"
VALUES_FILE = "valeurs.json"
IMPORTS_DIR = "imports"


@dataclass(frozen=True)
class Referentiel:
    name: str
    model: dict[str, Any]
    values: list[dict[str, Any]]
    imports: list[Import]


def referentiel_dir(name: str) -> str:
    """`referentiels/<nom>` ; le nom : minuscules, chiffres, tirets."""
    if not is_valid_slug(name):
        raise ReferentielError("referentiel_name_invalid", name=name)
    return f"{REFERENTIELS_DIR}/{name}"


def model_path(name: str) -> str:
    return f"{referentiel_dir(name)}/{MODEL_FILE}"


def values_path(name: str) -> str:
    return f"{referentiel_dir(name)}/{VALUES_FILE}"


def imports_dir(name: str) -> str:
    """Le dossier des imports d'un référentiel (cible du module commun d'import)."""
    return f"{referentiel_dir(name)}/{IMPORTS_DIR}"


def import_paths(name: str, decl: ImportDeclaration) -> list[str]:
    return files.import_paths(imports_dir(name), decl)


def _exists(root: Path, name: str) -> bool:
    """Le référentiel existe : son modèle est un fichier ordinaire. Règle de sécurité
    (ticket 15e80eea) : un modèle, un dossier `referentiels/<nom>` ou `referentiels/`
    qui est un lien symbolique du dépôt désigne un fichier du serveur ; le référentiel
    n'existe alors pas, pour la liste comme pour la lecture, l'écriture et la suppression
    (toutes passent par ici)."""
    return is_plain_file(root, root / model_path(name))


def _refuse_linked(root: Path, name: str) -> None:
    """Refuse (`draft_path_invalid`) d'écrire un référentiel dont le modèle ou les
    valeurs passent par un lien symbolique : l'écriture irait dans un fichier du serveur
    (ticket 15e80eea)."""
    if any(crosses_link(root, root / rel) for rel in (model_path(name), values_path(name))):
        raise ReferentielError("draft_path_invalid", name=name)


def list_referentiels(root: Path) -> list[str]:
    base = root / REFERENTIELS_DIR
    if not base.is_dir():
        return []
    return sorted(
        d.name
        for d in base.iterdir()
        if d.is_dir() and is_valid_slug(d.name) and _exists(root, d.name)
    )


# --- Lecture ------------------------------------------------------------------------------


@contextmanager
def _as_referentiel() -> Iterator[None]:
    """Un refus du module commun d'import devient un refus du référentiel, au même
    code : ses appelants (routes, tests) ne voient pas la différence."""
    try:
        yield
    except ReferentielError:
        raise
    except ImportsError as exc:
        raise ReferentielError(exc.code, exc.status, exc.problems, **exc.detail) from None


def read_imports(root: Path, name: str) -> list[Import]:
    with _as_referentiel():
        return files.read_imports(root, imports_dir(name))


def read_referentiel(root: Path, name: str) -> Referentiel:
    if not _exists(root, name):
        raise ReferentielError("referentiel_not_found", 404, name=name)
    # Ticket cd2326e5 : un modèle ou des valeurs non UTF-8 sont illisibles, avec le refus
    # nommé d'un contenu faux, que les règles de validation savent ranger ; non converti,
    # `UnicodeDecodeError` faisait échouer les règles `referentiel` et `domain`.
    try:
        model = load_model((root / model_path(name)).read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        raise ReferentielError("model_unreadable", name=name) from None
    if not isinstance(model, dict):
        raise ReferentielError("model_unreadable", name=name)
    values_file = root / values_path(name)
    # Des valeurs liées ne sont pas lues (ticket 15e80eea) : comme un fichier absent.
    plain = is_plain_file(root, values_file)
    try:
        values = load_values(values_file.read_text(encoding="utf-8")) if plain else []
    except UnicodeDecodeError:
        raise ReferentielError("values_unreadable", name=name) from None
    if not isinstance(values, list):
        raise ReferentielError("values_unreadable", name=name)
    return Referentiel(name, model, values, read_imports(root, name))


# --- Réglages d'affichage des propriétés (ticket 675c2a5a) ------------------------------
# Dans le fichier d'extension du modèle, `referentiels/<nom>/modele.extend.yaml`, par le
# service commun à tous les schémas ; un fichier illisible se lit comme un référentiel
# illisible.


def read_model_settings(root: Path, name: str) -> dict[str, dict[str, Any]]:
    """Les réglages par propriété du modèle (toutes clés comprises ; {} sans fichier)."""
    try:
        return property_settings(read_extend(root, model_path(name)))
    except ExtendUnreadable as exc:
        raise ReferentielError("extend_unreadable", name=name, detail=exc.detail) from None


# Le référentiel des icônes de l'affichage par valeur (tickets 65cacaec, 1341837e) : lu
# ici, à côté des autres référentiels, pour servir aussi bien la cartographie que les
# modèles de référentiels.
ICONS_REFERENTIEL = "icones"


def read_icons(root: Path) -> dict[str, dict[str, str]] | None:
    """Les icônes du référentiel `icones` par code ({code: {label, svg}}) ; None s'il
    manque ou est illisible (l'affichage se fait alors sans icône)."""
    try:
        ref = read_referentiel(root, ICONS_REFERENTIEL)
    except (ReferentielError, OSError, ValueError):
        return None
    out: dict[str, dict[str, str]] = {}
    for value in ref.values:
        if not isinstance(value, dict):
            continue
        code, svg = value.get("code"), value.get("svg")
        if isinstance(code, str) and isinstance(svg, str) and code:
            label = value.get("libelle")
            out[code] = {"label": label if isinstance(label, str) and label else code, "svg": svg}
    return out


def _properties(model: Mapping[str, Any]) -> dict[str, Any]:
    props = model.get("properties")
    return props if isinstance(props, dict) else {}


def model_settings_after(
    root: Path,
    name: str,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    sent: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Les réglages par propriété du modèle `after` : ceux envoyés par l'écran (`sent`),
    sinon ceux du fichier. Ils suivent une propriété renommée et disparaissent avec une
    propriété retirée (même règle que les types de la cartographie) ; une propriété qui
    change de type perd un contrôle qui ne lui convient plus, une valeur retirée de
    l'énumération perd sa règle d'affichage. Un contrôle ou un affichage mal réglé est
    refusé (tickets 2cdb871a, 1341837e), avant toute écriture."""
    return settings_after(root, read_model_settings(root, name), before, after, sent)


def settings_after(
    root: Path,
    stored: Mapping[str, Mapping[str, Any]],
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    sent: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """`model_settings_after` pour tout schéma dont on a lu les réglages (`stored`) :
    le modèle des définitions (ticket 9e8b6b9c) suit les mêmes règles que celui d'un
    référentiel, sans en être un."""
    old, new = _properties(before), _properties(after)
    renames = property_renames(old, new)
    # Un gabarit de lien suit le renommage des propriétés qu'il emploie (ticket 04b3b489),
    # une condition d'affichage aussi (décision de Gael, ticket a8162553, comme pour les
    # types de la cartographie) : sinon elle lit une propriété disparue et masque le champ
    # sur toutes les valeurs. Des deux côtés (`settings` et `before`) : `check_conditions`
    # ne revérifie que ce qui change.
    settings = with_renamed_conditions(
        with_renamed_templates(followed(stored if sent is None else sent, renames, new), renames),
        renames,
    )
    renamed_props = {renames.get(k, k): v for k, v in old.items()}
    settings = without_unfit_controls(settings, renamed_props, new)
    settings = without_unfit_units(settings, renamed_props, new)
    settings = without_stale_display(settings, renamed_props, new)
    before = with_renamed_conditions(
        with_renamed_templates(followed(stored, renames, new), renames), renames
    )
    check_controls(new, settings, renamed_props, before)
    check_units(new, settings, renamed_props, before)
    # Aide d'une propriété (ticket 77e13556) : `description`, 300 caractères au plus.
    check_help(new, renamed_props)
    # Condition d'affichage (ticket 10b654fa) : expression JSLT, jamais sur une propriété
    # obligatoire.
    required = after.get("required")
    check_conditions(settings, required if isinstance(required, list) else [], before)
    # Affichage par valeur (ticket 1341837e) : icônes connues, couleurs, valeurs de
    # l'énumération ; les icônes ne se lisent que s'il y en a un.
    if needs_icons(settings):
        check_display(new, settings, read_icons(root), (), renamed_props, before)
    return settings


def follow_import_renames(
    root: Path, name: str, before: Mapping[str, Any], after: Mapping[str, Any]
) -> None:
    """Une propriété renommée dans le modèle l'est aussi dans les imports déclarés du
    référentiel (Gael, 11/12/2026, ticket fdc18553 : comme ceux d'un type de la
    cartographie, `cartographie/renames.py`) : correspondances des colonnes et clés du
    template JSLT. Premier niveau seulement : ce sont les seules propriétés qu'une colonne
    vise (`api/referentiel_imports._properties`)."""
    old, new = _properties(before), _properties(after)
    renames = property_renames(old, new)
    if not renames:
        return
    folder = imports_dir(name)
    for imp in files.read_imports(root, folder):
        decl = imp.declaration
        mapping = decl.mapping
        if decl.header:
            try:
                columns = read_example(decl, imp.example).columns
            except ExampleError:
                columns = []
            mapping = follow_renames(columns, list(old), list(new), decl.mapping, renames)
        template = rename_template_keys(imp.template, renames)
        if mapping == decl.mapping and template == imp.template:
            continue
        files.write_import(
            root, folder, replace(decl, mapping=mapping), template, imp.example, create=False
        )


def write_model_settings(root: Path, name: str, settings: Mapping[str, Mapping[str, Any]]) -> None:
    """Remplace les réglages par propriété (rien n'est écrit s'ils ne changent pas). Le
    fichier n'est créé qu'avec un premier réglage, et disparaît avec le dernier."""
    try:
        if dict(settings) != read_model_settings(root, name):
            write_property_settings(root, model_path(name), settings)
    except ExtendUnreadable as exc:
        raise ReferentielError("extend_unreadable", name=name, detail=exc.detail) from None


def is_internal(root: Path, name: str) -> bool:
    """Le référentiel est-il à usage interne (`x-interne`, ticket 46a4c5cb) ? Ne lit
    que le modèle : la garde des routes le demande à chaque requête, et les valeurs
    d'un gros référentiel coûtent cher. Absent, mal nommé ou illisible : faux (la
    route refuse ensuite avec son propre code)."""
    try:
        path = root / model_path(name)
    except ReferentielError:
        return False
    if not is_plain_file(root, path):
        return False
    try:
        model = load_model(path.read_text(encoding="utf-8"))
    except (ReferentielError, UnicodeDecodeError):
        return False
    return isinstance(model, dict) and model_internal(model)


# --- Écriture -----------------------------------------------------------------------------


def write_referentiel(
    root: Path,
    name: str,
    model: Any,
    values: Any,
    *,
    create: bool,
) -> Referentiel:
    """Écrit le modèle et les valeurs d'un référentiel. `create` : le nom doit
    être libre (« referentiel_name_taken ») ; sinon il doit exister. Modèle puis
    valeurs validés avant toute écriture ; sortie déterministe."""
    referentiel_dir(name)
    _refuse_linked(root, name)
    checked_model = validate_model(model)
    checked_values = validate_values(checked_model, values)
    exists = _exists(root, name)
    if create and exists:
        raise ReferentielError("referentiel_name_taken", 409, name=name)
    if not create and not exists:
        raise ReferentielError("referentiel_not_found", 404, name=name)
    # Aller-retour (14bb8eb8) : modèle et valeurs écrits sur le texte existant.
    # Valeurs rapprochées par leur clé : l'ordre du fichier est gardé, une
    # nouvelle valeur va à sa place dans l'ordre des clés (Gael, 28/11).
    key = model_key(checked_model)
    write_document(root / model_path(name), checked_model, dump_model)
    write_document(
        root / values_path(name),
        sorted_values(checked_model, checked_values),
        lambda values: dump_values(checked_model, values),
        identity=lambda value: key_of(value, key) if isinstance(value, dict) else None,
        keep_order=True,
    )
    return Referentiel(
        name,
        checked_model,
        sorted_values(checked_model, checked_values),
        read_imports(root, name),
    )


def delete_referentiel(root: Path, name: str) -> None:
    """Retire tout le dossier du référentiel (modèle, valeurs, imports déclarés), dans
    le brouillon (ticket e2518639). Les usages se vérifient avant, côté appelant."""
    require_referentiel(root, name)
    shutil.rmtree(root / referentiel_dir(name))


def require_referentiel(root: Path, name: str) -> None:
    """Refus « referentiel_not_found » si le référentiel n'existe pas."""
    if not _exists(root, name):
        raise ReferentielError("referentiel_not_found", 404, name=name)


def write_import(
    root: Path,
    name: str,
    decl: ImportDeclaration,
    template: str,
    example: bytes,
    *,
    create: bool,
) -> Import:
    """Écrit les trois fichiers d'un import du référentiel (module commun)."""
    require_referentiel(root, name)
    with _as_referentiel():
        return files.write_import(root, imports_dir(name), decl, template, example, create=create)


def delete_import(root: Path, name: str, slug: str) -> None:
    require_referentiel(root, name)
    with _as_referentiel():
        files.delete_import(root, imports_dir(name), slug)


def read_import(root: Path, name: str, slug: str) -> Import:
    require_referentiel(root, name)
    with _as_referentiel():
        return files.read_import(root, imports_dir(name), slug)
