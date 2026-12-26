"""La clé d'un diagramme d'après le nom de son fichier, et les fichiers mal nommés
(défaut D7 de la campagne du 24/12/2026, cause commune 95c13cb5).

Séquences, processus, décisions et modèles ont pour clé le nom de leur fichier. Un
fichier poussé par Git sans passer par l'écran peut avoir un nom qui ne donne pas de clé
valide (`flux_paiement.mmd`, `commande.v2.mmd`) ou dont la clé ne mène pas à lui
(`Commande.mmd` : la clé `COMMANDE` désigne `commande.mmd`). Un tel fichier ne fait plus
tomber la liste de son genre ni la fiche des objets : il n'a pas de clé, il est écarté
des lectures et la validation le nomme (`file_name_invalid`). Il n'est ni renommé ni
supprimé : son auteur le corrige dans Git."""

from __future__ import annotations

from collections.abc import Callable

from ossie_studio.cartographie.model import is_valid_key
from ossie_studio.repo_files import RepoFiles

# Le code du constat de validation sur un fichier mal nommé.
FILE_NAME_INVALID = "file_name_invalid"


def upper_key(name: str) -> str | None:
    """La clé fonctionnelle d'un nom de fichier (séquence, processus, décision) : le nom
    en majuscules, s'il en fait une clé valide."""
    key = name.upper()
    return key if is_valid_key(key) else None


def _named(
    files: RepoFiles,
    folder: str,
    suffix: str,
    key_of: Callable[[str], str | None],
    path_of: Callable[[str], str],
) -> tuple[list[str], list[str]]:
    keys: list[str] = []
    misnamed: list[str] = []
    for rel in files.files_in(folder, suffix, recursive=False):
        key = key_of(rel.rsplit("/", 1)[-1][: -len(suffix)])
        # La clé doit mener à ce fichier même : sinon les lectures, qui recalculent le
        # chemin depuis la clé, ouvriraient un autre fichier ou aucun.
        if key is not None and path_of(key) == rel:
            keys.append(key)
        else:
            misnamed.append(rel)
    return sorted(keys), misnamed


def file_keys(
    files: RepoFiles,
    folder: str,
    suffix: str,
    key_of: Callable[[str], str | None],
    path_of: Callable[[str], str],
) -> list[str]:
    """Les clés des fichiers de `folder` bien nommés : `key_of` donne la clé d'un nom
    (None s'il n'en donne pas), `path_of` le chemin d'une clé."""
    return _named(files, folder, suffix, key_of, path_of)[0]


def misnamed_files(
    files: RepoFiles,
    folder: str,
    suffix: str,
    key_of: Callable[[str], str | None],
    path_of: Callable[[str], str],
) -> list[str]:
    """Les fichiers de `folder` dont le nom ne donne pas une clé qui mène à eux."""
    return _named(files, folder, suffix, key_of, path_of)[1]
