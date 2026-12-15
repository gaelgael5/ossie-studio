"""Les cultures gérées par l'application : la section « Cultures » de la page Réglages
(ticket docflow 01e335eb, epic « Définitions d'entreprise » b4ec4298).

Gael, 15/12/2026 : « Dans les réglages ajoute une section pour selectionner les cultures
que l'on veut gérer dans l'application. apres ca dans la liste n'affiche que ce qui est
déclaré comme géré. le choix des cultures est à mettre dans le git. »

Stockage : `definitions/_modele/cultures.yaml`, à côté du modèle des définitions, écrit
dans le brouillon et publié avec le reste (Git est la source de vérité). Le glossaire est
aujourd'hui le seul écran qui choisit une culture ; le fichier suit donc la règle de son
modèle : le lire suit `definitions:read`, l'écrire demande `cartographie:write`
(`authz/paths.py`, dossier `definitions/_modele/`).

    cultures:
      - fr-FR
      - en-GB

Une liste absente ou vide : aucune restriction, les listes proposent toutes les cultures.
Le réglage ne filtre que les **listes** de l'écran : une définition déjà écrite dans une
culture qui n'est plus gérée reste valide et garde sa culture.

Une entrée illisible est ignorée à la lecture et signalée : un réglage abîmé ne doit pas
fermer le glossaire. L'écriture, elle, refuse tout code invalide ou en double.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ossie_studio.definitions.format import culture_code
from ossie_studio.definitions.values import MODEL_DIR
from ossie_studio.tree_guard import is_plain_file, plain_path, read_plain_text

CULTURES_PATH = f"{MODEL_DIR}/cultures.yaml"
_KEY = "cultures"

# Codes stables (`errors.py`), pour un refus d'enregistrement comme pour un constat de la
# validation avant publication.
CULTURE_INVALID = "managed_culture_invalid"
CULTURE_DUPLICATE = "managed_culture_duplicate"
UNREADABLE = "managed_cultures_unreadable"

_HEADER = (
    "# Les cultures gérées par l'application : les listes de cultures du glossaire ne\n"
    "# proposent qu'elles (page Réglages, section « Cultures »). Liste vide : toutes.\n"
)


class ManagedCulturesError(Exception):
    """Un enregistrement refusé : un code stable et ses arguments ; rien n'a été écrit."""

    def __init__(self, code: str, **args: object) -> None:
        super().__init__(code)
        self.code = code
        self.args_dict = args


@dataclass(frozen=True)
class ManagedCultures:
    # Les codes gérés, dans l'ordre du fichier, sous leur forme usuelle et sans doublon.
    cultures: tuple[str, ...] = ()
    # Ce que la lecture a ignoré : `(code, arguments)`.
    problems: tuple[tuple[str, dict[str, str]], ...] = field(default=())


def read_managed_cultures(root: Path) -> ManagedCultures:
    """Les cultures gérées dans la vue `root` ; aucune s'il n'y a pas de fichier. Un lien
    symbolique n'est pas suivi (règle de `tree_guard`)."""
    target = root / CULTURES_PATH
    if not is_plain_file(root, target):
        return ManagedCultures()
    try:
        data = yaml.safe_load(read_plain_text(root, target))
    except (yaml.YAMLError, OSError, UnicodeDecodeError) as exc:
        return ManagedCultures(problems=((UNREADABLE, {"detail": str(exc)}),))
    if data is None:
        return ManagedCultures()
    if not isinstance(data, dict):
        return ManagedCultures(problems=((UNREADABLE, {"detail": "objet attendu"}),))
    raw = data.get(_KEY)
    if raw is None:
        return ManagedCultures()
    if not isinstance(raw, list):
        detail = f"« {_KEY} » : une liste de codes est attendue"
        return ManagedCultures(problems=((UNREADABLE, {"detail": detail}),))
    cultures: list[str] = []
    problems: list[tuple[str, dict[str, str]]] = []
    for entry in raw:
        code = culture_code(entry) if isinstance(entry, str) else None
        if code is None:
            problems.append((CULTURE_INVALID, {"culture": str(entry)}))
        elif code in cultures:
            problems.append((CULTURE_DUPLICATE, {"culture": code}))
        else:
            cultures.append(code)
    return ManagedCultures(tuple(cultures), tuple(problems))


def check_cultures(raw: Sequence[str]) -> tuple[str, ...]:
    """Les codes sous leur forme usuelle ; `ManagedCulturesError` au premier code
    invalide ou en double."""
    cultures: list[str] = []
    for entry in raw:
        code = culture_code(entry)
        if code is None:
            raise ManagedCulturesError(CULTURE_INVALID, culture=entry)
        if code in cultures:
            raise ManagedCulturesError(CULTURE_DUPLICATE, culture=code)
        cultures.append(code)
    return tuple(cultures)


def save_managed_cultures(root: Path, raw: Sequence[str]) -> tuple[str, ...]:
    """Écrit la liste dans la vue `root` et la rend. Une liste vide retire le fichier :
    sans réglage, toutes les cultures sont proposées."""
    cultures = check_cultures(raw)
    target = plain_path(root, root / CULTURES_PATH)
    if not cultures:
        if target.is_file():
            target.unlink()
        return cultures
    target.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"  - {code}\n" for code in cultures)
    target.write_text(f"{_HEADER}{_KEY}:\n{body}", encoding="utf-8")
    return cultures


def managed_cultures_detail(root: Path) -> dict[str, object]:
    """Ce que l'API rend : le fichier, les codes gérés et ce que la lecture a ignoré."""
    found = read_managed_cultures(root)
    return {
        "path": CULTURES_PATH,
        "cultures": list(found.cultures),
        "problems": [{"code": code, "args": args} for code, args in found.problems],
    }
