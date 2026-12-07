"""Domaines de l'espace Contrats (Gael, 07/12/2026 : « dans contrat tu vas ajouter un
bouton Nouveau domaine […] les domaines doivent apparaître sur l'écran »).

Un domaine peut exister sans contrat : il est décrit par `contrats/<domaine>.yaml`, qui
porte son libellé (`libelle`). Le nom a **deux** morceaux, et non
`<domaine>.domain.yaml` comme les domaines des modèles : un fichier de contrat en a
toujours au moins trois (`<domaine>.<clé>.<…>`), et `x.domain.yaml` aurait été lu comme
un fichier du contrat de clé `DOMAIN` (préfixe `x.domain.`). Deux morceaux ne peuvent
appartenir à aucun contrat (`split_contract_file` les écarte, aucun préfixe
`<domaine>.<clé>.` ne les couvre).

La liste des domaines est l'union des fichiers de domaine et des domaines où des
contrats sont rangés ; un domaine sans fichier (rangé par un agent, ou d'avant ce
fichier) a son slug pour libellé.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import yaml

from ossie_studio.contrats.format import (
    CONTRATS_DIR,
    Contract,
    ContractError,
    contract_domains,
    domain_slug,
    is_valid_domain,
)
from ossie_studio.referentiels.model import dump_model

DOMAIN_SUFFIX = ".yaml"
_LABEL = "libelle"


@dataclass(frozen=True)
class ContractDomain:
    slug: str
    label: str
    contracts: int = 0

    def payload(self) -> dict[str, object]:
        return {"slug": self.slug, "label": self.label, "contracts": self.contracts}


def domain_file(slug: str) -> str:
    return f"{CONTRATS_DIR}/{slug}{DOMAIN_SUFFIX}"


def is_domain_file(rel: str) -> bool:
    """`contrats/<domaine>.yaml` : deux morceaux, le premier un domaine valide."""
    parts = rel.split("/")
    if len(parts) != 2 or parts[0] != CONTRATS_DIR or not parts[1].endswith(DOMAIN_SUFFIX):
        return False
    return is_valid_domain(parts[1][: -len(DOMAIN_SUFFIX)])


def _label(path: Path, slug: str) -> str:
    """Le libellé d'un fichier de domaine ; illisible ou sans libellé : le slug (le
    domaine reste listé, rien n'est perdu)."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return slug
    label = data.get(_LABEL) if isinstance(data, dict) else None
    return label.strip() if isinstance(label, str) and label.strip() else slug


def file_domain_labels(root: Path) -> dict[str, str]:
    """Les domaines décrits par un fichier, et leur libellé."""
    base = root / CONTRATS_DIR
    if not base.is_dir():
        return {}
    return {
        f.name[: -len(DOMAIN_SUFFIX)]: _label(f, f.name[: -len(DOMAIN_SUFFIX)])
        for f in sorted(base.iterdir())
        if f.is_file() and is_domain_file(f"{CONTRATS_DIR}/{f.name}")
    }


def list_domains(root: Path, contracts: list[Contract]) -> list[ContractDomain]:
    """Fichiers de domaine et domaines des contrats présents, triés par libellé."""
    labels = file_domain_labels(root)
    counts = Counter(c.domain for c in contracts if c.domain)
    slugs = set(labels) | set(counts) | set(contract_domains(root))
    found = [ContractDomain(s, labels.get(s, s), counts.get(s, 0)) for s in slugs]
    return sorted(found, key=lambda d: (d.label.casefold(), d.slug))


def domain_label(root: Path, slug: str) -> str:
    path = root / domain_file(slug)
    return _label(path, slug) if path.is_file() else slug


def file_write_domain(root: Path, slug: str, label: str) -> None:
    target = root / domain_file(slug)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dump_model({_LABEL: label.strip()}), encoding="utf-8")


def resolve_create_domain(root: Path, label: str) -> ContractDomain:
    """Crée le domaine d'un libellé saisi. Refusé si le libellé n'a rien d'exploitable
    (`contract_domain_invalid`) ou si le domaine existe déjà, décrit ou utilisé
    (`contract_domain_taken`)."""
    slug = domain_slug(label)
    if not slug:
        raise ContractError("contract_domain_invalid", label)
    if (root / domain_file(slug)).is_file() or slug in contract_domains(root):
        raise ContractError("contract_domain_taken", slug)
    file_write_domain(root, slug, label)
    return ContractDomain(slug, label.strip())


def ensure_domain_file(root: Path, slug: str, label: str) -> None:
    """Un contrat rangé dans un domaine qui n'a pas encore de fichier le crée avec le
    libellé saisi (Gael, 07/12/2026) : sans quoi le libellé tapé serait perdu et le
    domaine n'aurait que son slug à l'écran. Un fichier existant n'est pas touché."""
    if not (root / domain_file(slug)).is_file():
        file_write_domain(root, slug, label)
