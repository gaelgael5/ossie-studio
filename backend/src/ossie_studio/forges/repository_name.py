"""Le nom d'un dépôt envoyé à une forge (ticket ad34d808, epic sécurité 2008f734).

Une source Git cite un dépôt par son nom (`repository` du manifeste) : `owner/repo` sur
GitHub, `groupe/sous-groupe/projet` sur GitLab, `projet/dépôt` sur Azure DevOps. Ossie en
fait l'adresse de l'API de la forge et l'adresse de clone, avec le jeton de la connexion.
Un nom comme `../../autre/o/r` faisait sortir l'appel du chemin du dépôt : l'hôte restait
celui de la connexion, mais l'API était appelée, avec ce jeton, sur un chemin qui n'est
pas celui d'un dépôt.

Une seule règle (`repository_name_valid`), appelée par la validation du manifeste (écran,
agent, restauration, manifeste poussé hors d'Ossie : la source est en erreur, ni collectée
ni cherchée), la liste des branches du formulaire de source, la surveillance de branche
d'une source et, en garde finale, par chaque stratégie de forge avant de construire
l'adresse d'un dépôt cité par une source : branches, branche par défaut, adresse de clone
(`checked_repository`, `repository_path`). Le dépôt de l'espace (pull requests de
publication, surveillance de sa branche de base) n'est pas concerné : son adresse est
réglée par un administrateur, par un autre chemin.

- des segments séparés par `/`, aucun vide (ni `/` au début ou à la fin, ni `//`), ni
  `.` ni `..` ;
- ni `\\`, ni `?`, ni `#`, ni `:` (une adresse `https://…` n'est pas un nom), ni caractère
  de contrôle ;
- pas d'espace au début ou à la fin d'un segment.

Les espaces à l'intérieur d'un segment et le `%` restent permis : Azure DevOps les accepte
dans les noms de projet et de dépôt (décision de Gael, 19/12/2026, « Encoder le nom »).
Chaque segment est donc encodé quand l'adresse est construite (`repository_path`) : il ne
peut plus en sortir, `o%2F..%2Fr` y reste un seul segment.
"""

from __future__ import annotations

from urllib.parse import quote

from ossie_studio.forges.base import ForgeError

# Refus nommé, sans aucun appel à la forge.
REPOSITORY_INVALID = "forge_repository_invalid"

_FORBIDDEN = frozenset("\\?#:")


def _segment_valid(segment: str) -> bool:
    return (
        segment not in ("", ".", "..")
        and segment == segment.strip()
        and not any(c in _FORBIDDEN or ord(c) < 32 or ord(c) == 127 for c in segment)
    )


def repository_name_valid(name: str) -> bool:
    """Vrai si `name` a la forme d'un chemin de dépôt (voir l'en-tête du module)."""
    return all(_segment_valid(segment) for segment in name.split("/"))


def checked_repository(name: str) -> str:
    """`name` tel quel s'il est valide ; sinon le refus `REPOSITORY_INVALID`."""
    if not repository_name_valid(name):
        raise ForgeError(REPOSITORY_INVALID)
    return name


def repository_path(name: str) -> str:
    """Le nom contrôlé, chaque segment encodé, à placer dans une adresse."""
    return "/".join(quote(segment, safe="") for segment in checked_repository(name).split("/"))
