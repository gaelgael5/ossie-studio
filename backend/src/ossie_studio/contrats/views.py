"""Les vues des contrats : la section « Vues des contrats » de la page Réglages (ticket
docflow 9cfc2116, epic e2ce2a30).

Gael, 15/12/2026 : « C'est le même contrat, mais un est exposé en direct dans le réseau
local, le deuxième est la vue qu'on en a derrière la passerelle d'API. Pour gérer ça correctement on
va ajouter la notion de vue dans les versions du contrat. » Une vue se déclare pour un
format ; une version en porte au plus une (`ContractVersion.view`, dans `format.py`).

Stockage : `contrats/_reglages/vues.yaml`, écrit dans le brouillon et publié avec les
contrats, puisque la validation des contrats le lit. Un sous-dossier, et non un fichier à
plat de `contrats/` : un nom à deux morceaux y serait lu comme un fichier de domaine
(`domains.py`), et aucun fichier de contrat n'a de sous-dossier.

    vues:
      - cle: passerelle
        libelle: Passerelle
        format: openapi

La clé est le slug du libellé à la création et ne change plus : renommer ne touche que le
libellé, les versions qui portent la vue restent valables. Deux formats peuvent avoir une
vue de même clé : une version la désigne dans le format de son contrat.

Une entrée illisible est ignorée à la lecture : un réglage abîmé ne doit pas fermer
l'espace Contrats ; les versions qui la portaient sont alors signalées comme toute vue
inconnue.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.contrats.format import (
    CONTRATS_DIR,
    FORMATS,
    ContractError,
    plain_target,
    read_contracts,
)
from ossie_studio.referentiels.model import dump_model
from ossie_studio.slugs import slugify
from ossie_studio.tree_guard import is_plain_file, read_plain_text

VIEWS_PATH = f"{CONTRATS_DIR}/_reglages/vues.yaml"
_LIST = "vues"
_HEADER = (
    "# Les vues des contrats (page Réglages, section « Vues des contrats ») : une version\n"
    "# de contrat en porte au plus une, du format de son contrat.\n"
)
# Un libellé reste court : il s'affiche en badge dans la liste des versions.
LABEL_MAX = 60


@dataclass(frozen=True)
class ContractView:
    key: str
    label: str
    format: str

    def mapping(self) -> dict[str, str]:
        return {"cle": self.key, "libelle": self.label, "format": self.format}

    def payload(self) -> dict[str, str]:
        return {"key": self.key, "label": self.label, "format": self.format}


@dataclass(frozen=True)
class ViewUse:
    """Une version qui porte une vue : le retrait de la vue la nomme."""

    contract_key: str
    contract_name: str
    version: str

    def payload(self) -> dict[str, str]:
        return {
            "contract_key": self.contract_key,
            "contract_name": self.contract_name,
            "version": self.version,
        }


def _view(row: Any) -> ContractView | None:
    if not isinstance(row, dict):
        return None
    key, label, fmt = row.get("cle"), row.get("libelle"), row.get("format")
    if not (isinstance(key, str) and isinstance(label, str) and isinstance(fmt, str)):
        return None
    if fmt not in FORMATS or slugify(key, fallback="") != key or not label.strip():
        return None
    return ContractView(key, label.strip(), fmt)


def read_views(root: Path) -> tuple[ContractView, ...]:
    """Les vues déclarées dans la vue `root`, sans doublon (format, clé) ; aucune sans
    fichier. Un lien symbolique n'est pas suivi (`tree_guard`)."""
    target = root / VIEWS_PATH
    if not is_plain_file(root, target):
        return ()
    try:
        data = yaml.safe_load(read_plain_text(root, target))
    except (yaml.YAMLError, OSError, UnicodeDecodeError):
        return ()
    rows = data.get(_LIST) if isinstance(data, dict) else None
    out: list[ContractView] = []
    seen: set[tuple[str, str]] = set()
    for row in rows if isinstance(rows, list) else []:
        view = _view(row)
        if view is not None and (view.format, view.key) not in seen:
            seen.add((view.format, view.key))
            out.append(view)
    return tuple(out)


def find_view(views: tuple[ContractView, ...], fmt: str, key: str) -> ContractView | None:
    return next((v for v in views if v.format == fmt and v.key == key), None)


def _save(root: Path, views: list[ContractView]) -> None:
    ordered = sorted(views, key=lambda v: (v.format, v.label.lower(), v.key))
    text = _HEADER + dump_model({_LIST: [v.mapping() for v in ordered]})
    target = plain_target(root, VIEWS_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _label(label: str) -> str:
    text = " ".join(label.split())
    if not text or len(text) > LABEL_MAX:
        raise ContractError("contract_view_label_invalid", text[:LABEL_MAX])
    return text


def add_view(root: Path, fmt: str, label: str) -> ContractView:
    """Déclare une vue. Refusé : format inconnu, libellé vide ou trop long, ou une vue de
    ce format a déjà cette clé (même libellé à la casse et aux accents près)."""
    if fmt not in FORMATS:
        raise ContractError("contract_format_unknown", fmt)
    text = _label(label)
    key = slugify(text, fallback="")
    if not key:
        raise ContractError("contract_view_label_invalid", text)
    views = list(read_views(root))
    if find_view(tuple(views), fmt, key) is not None:
        raise ContractError("contract_view_duplicate", text)
    created = ContractView(key, text, fmt)
    _save(root, [*views, created])
    return created


def rename_view(root: Path, fmt: str, key: str, label: str) -> ContractView:
    """Change le libellé d'une vue ; sa clé, que portent les versions, ne change pas."""
    views = read_views(root)
    found = find_view(views, fmt, key)
    if found is None:
        raise ContractError("contract_view_not_found", key)
    renamed = ContractView(key, _label(label), fmt)
    _save(root, [renamed if v == found else v for v in views])
    return renamed


def remove_view(root: Path, fmt: str, key: str) -> None:
    """Retire une vue, même portée par des versions (Gael, ticket 9cfc2116) : la
    validation avant publication les signale alors en erreur bloquante."""
    views = read_views(root)
    found = find_view(views, fmt, key)
    if found is None:
        raise ContractError("contract_view_not_found", key)
    _save(root, [v for v in views if v != found])


def view_uses(root: Path, fmt: str, key: str) -> list[ViewUse]:
    """Les versions des contrats de ce format qui portent la vue."""
    return [
        ViewUse(contract.key, contract.name, version.name)
        for contract in read_contracts(root).contracts
        if contract.format == fmt
        for version in contract.versions
        if version.view == key
    ]
