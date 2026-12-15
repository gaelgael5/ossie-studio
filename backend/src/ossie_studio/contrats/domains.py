"""Domaines de l'espace Contrats (Gael, 07/12/2026 : « dans contrat tu vas ajouter un
bouton Nouveau domaine […] les domaines doivent apparaître sur l'écran »).

Un domaine peut exister sans contrat : il est décrit par `contrats/<domaine>.yaml`, qui
porte son libellé (`libelle`). Le nom a **deux** morceaux, et non
`<domaine>.domain.yaml` comme les domaines des modèles : un fichier de contrat en a
toujours au moins trois (`<domaine>.<clé>.<…>`), et `x.domain.yaml` aurait été lu comme
un fichier du contrat de clé `DOMAIN` (préfixe `x.domain.`). Deux morceaux ne peuvent
appartenir à aucun contrat (`split_contract_file` les écarte, aucun préfixe
`<domaine>.<clé>.` ne les couvre).

Le fichier porte aussi des liens (`liens`, Gael, 07/12/2026 : « sur un domaine on doit
être capable de référencer des liens URL », par exemple vers un portail développeur) :
une liste `{libelle, url}`, http(s) seulement.

La liste des domaines est l'union des fichiers de domaine et des domaines où des
contrats sont rangés ; un domaine sans fichier (rangé par un agent, ou d'avant ce
fichier) a son slug pour libellé.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from ossie_studio.contrats.format import (
    CONTRATS_DIR,
    Contract,
    ContractError,
    contract_domains,
    domain_slug,
    is_valid_domain,
    plain_target,
)
from ossie_studio.referentiels.model import dump_model
from ossie_studio.slugs import SLUG_MAX_LENGTH
from ossie_studio.tree_guard import crosses_link, is_plain_dir, is_plain_file

DOMAIN_SUFFIX = ".yaml"
_LABEL = "libelle"
_LINKS = "liens"
_URL = "url"


@dataclass(frozen=True)
class DomainLink:
    label: str
    url: str

    def mapping(self) -> dict[str, str]:
        return {_LABEL: self.label, _URL: self.url}

    def payload(self) -> dict[str, str]:
        return {"label": self.label, "url": self.url}


@dataclass(frozen=True)
class ContractDomain:
    slug: str
    label: str
    contracts: int = 0
    links: tuple[DomainLink, ...] = ()

    def payload(self) -> dict[str, object]:
        return {
            "slug": self.slug,
            "label": self.label,
            "contracts": self.contracts,
            "links": [link.payload() for link in self.links],
        }


def is_link_url(url: str) -> bool:
    """Une adresse web absolue : http ou https, avec un hôte. Le reste (javascript:,
    chemin relatif, mailto:) est refusé : le lien s'ouvre d'un clic dans le navigateur."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def check_links(raw: list[tuple[str, str]]) -> tuple[DomainLink, ...]:
    """Les liens saisis, nettoyés : sans libellé, l'adresse en tient lieu. Une adresse
    invalide lève `contract_domain_link_invalid` (l'adresse en détail)."""
    links: list[DomainLink] = []
    for label, url in raw:
        url = url.strip()
        if not is_link_url(url):
            raise ContractError("contract_domain_link_invalid", url)
        links.append(DomainLink(label.strip() or url, url))
    return tuple(links)


def domain_file(slug: str) -> str:
    return f"{CONTRATS_DIR}/{slug}{DOMAIN_SUFFIX}"


def is_domain_file(rel: str) -> bool:
    """`contrats/<domaine>.yaml` : deux morceaux, le premier un domaine valide."""
    parts = rel.split("/")
    if len(parts) != 2 or parts[0] != CONTRATS_DIR or not parts[1].endswith(DOMAIN_SUFFIX):
        return False
    return is_valid_domain(parts[1][: -len(DOMAIN_SUFFIX)])


def _read(path: Path, slug: str) -> ContractDomain:
    """Le libellé et les liens d'un fichier de domaine ; illisible ou sans libellé : le
    slug (le domaine reste listé, rien n'est perdu). Un lien mal formé (sans adresse
    http(s)) est ignoré à la lecture, sans faire tomber les autres."""
    try:
        data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return ContractDomain(slug, slug)
    if not isinstance(data, dict):
        return ContractDomain(slug, slug)
    label = data.get(_LABEL)
    raw_links = data.get(_LINKS)
    links: list[DomainLink] = []
    for row in raw_links if isinstance(raw_links, list) else []:
        url = row.get(_URL) if isinstance(row, dict) else None
        if not isinstance(url, str) or not is_link_url(url.strip()):
            continue
        text = row.get(_LABEL)
        links.append(
            DomainLink(
                text.strip() if isinstance(text, str) and text.strip() else url.strip(), url.strip()
            )
        )
    return ContractDomain(
        slug,
        label.strip() if isinstance(label, str) and label.strip() else slug,
        links=tuple(links),
    )


def file_domains(root: Path) -> dict[str, ContractDomain]:
    """Les domaines décrits par un fichier (libellé et liens ; sans compte de contrats)."""
    base = root / CONTRATS_DIR
    # Aucun lien symbolique du dépôt n'est suivi (ticket 15e80eea) : ni le dossier, ni
    # un fichier de domaine, dont le libellé et les liens partent à l'écran.
    if not is_plain_dir(root, base):
        return {}
    return {
        f.name[: -len(DOMAIN_SUFFIX)]: _read(f, f.name[: -len(DOMAIN_SUFFIX)])
        for f in sorted(base.iterdir())
        if f.is_file() and not f.is_symlink() and is_domain_file(f"{CONTRATS_DIR}/{f.name}")
    }


def file_domain_labels(root: Path) -> dict[str, str]:
    """Les domaines décrits par un fichier, et leur libellé."""
    return {slug: d.label for slug, d in file_domains(root).items()}


def list_domains(root: Path, contracts: list[Contract]) -> list[ContractDomain]:
    """Fichiers de domaine et domaines des contrats présents, triés par libellé."""
    described = file_domains(root)
    counts = Counter(c.domain for c in contracts if c.domain)
    slugs = set(described) | set(counts) | set(contract_domains(root))
    found = [
        ContractDomain(
            s,
            described[s].label if s in described else s,
            counts.get(s, 0),
            described[s].links if s in described else (),
        )
        for s in slugs
    ]
    return sorted(found, key=lambda d: (d.label.casefold(), d.slug))


def read_domain(root: Path, slug: str) -> ContractDomain:
    """Le domaine tel que son fichier le décrit ; sans fichier : son slug, sans lien."""
    path = root / domain_file(slug)
    return _read(path, slug) if is_plain_file(root, path) else ContractDomain(slug, slug)


def domain_label(root: Path, slug: str) -> str:
    return read_domain(root, slug).label


def file_write_domain(
    root: Path, slug: str, label: str, links: tuple[DomainLink, ...] = ()
) -> None:
    # Jamais à travers un lien symbolique du dépôt (ticket 15e80eea) : `plain_target`.
    target = plain_target(root, domain_file(slug))
    target.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {_LABEL: label.strip()}
    if links:
        data[_LINKS] = [link.mapping() for link in links]
    target.write_text(dump_model(data), encoding="utf-8")


def save_domain_links(root: Path, slug: str, raw: list[tuple[str, str]]) -> ContractDomain:
    """Remplace les liens d'un domaine existant (décrit par un fichier ou utilisé par un
    contrat ; sans fichier, il en reçoit un, libellé = slug). Lève
    `contract_domain_not_found` pour un domaine inconnu, `contract_domain_link_invalid`
    pour une adresse refusée ; rien n'est écrit alors."""
    # Ticket 799adf87 : le slug vient tel quel de l'URL. Avec un point il nommerait le
    # manifeste ou la version d'un contrat (`contrats/<d>.<clé>.contrat.yaml`), que
    # l'écriture des liens remplacerait : la règle de nommage s'applique avant tout.
    if not is_valid_domain(slug) or len(slug) > SLUG_MAX_LENGTH:
        raise ContractError("contract_domain_not_found", slug)
    if not is_plain_file(root, root / domain_file(slug)) and slug not in contract_domains(root):
        raise ContractError("contract_domain_not_found", slug)
    links = check_links(raw)
    current = read_domain(root, slug)
    file_write_domain(root, slug, current.label, links)
    return ContractDomain(slug, current.label, links=links)


def resolve_create_domain(root: Path, label: str) -> ContractDomain:
    """Crée le domaine d'un libellé saisi. Refusé si le libellé n'a rien d'exploitable
    (`contract_domain_invalid`) ou si le domaine existe déjà, décrit ou utilisé
    (`contract_domain_taken`)."""
    slug = domain_slug(label)
    if not slug:
        raise ContractError("contract_domain_invalid", label)
    if is_plain_file(root, root / domain_file(slug)) or slug in contract_domains(root):
        raise ContractError("contract_domain_taken", slug)
    file_write_domain(root, slug, label)
    return ContractDomain(slug, label.strip())


def delete_empty_domain(root: Path, slug: str) -> None:
    """Supprime un domaine vide (Gael, 15/12/2026 : « Je veux pouvoir supprimer un
    domaine vide ») : son fichier `contrats/<domaine>.yaml`, avec son libellé et ses
    liens. Lève `contract_domain_not_empty` tant qu'un contrat y est rangé (même un
    contrat illisible : son manifeste compte), `contract_domain_not_found` pour un slug
    invalide ou un domaine sans fichier ; rien n'est supprimé alors."""
    # Même règle de nommage que les liens (ticket 799adf87) : un slug avec un point
    # nommerait le manifeste ou la version d'un contrat, qui serait supprimé.
    if not is_valid_domain(slug) or len(slug) > SLUG_MAX_LENGTH:
        raise ContractError("contract_domain_not_found", slug)
    if slug in contract_domains(root):
        raise ContractError("contract_domain_not_empty", slug)
    if not is_plain_file(root, root / domain_file(slug)):
        raise ContractError("contract_domain_not_found", slug)
    plain_target(root, domain_file(slug)).unlink()


def ensure_domain_file(root: Path, slug: str, label: str) -> None:
    """Un contrat rangé dans un domaine qui n'a pas encore de fichier le crée avec le
    libellé saisi (Gael, 07/12/2026) : sans quoi le libellé tapé serait perdu et le
    domaine n'aurait que son slug à l'écran. Un fichier existant n'est pas touché."""
    target = root / domain_file(slug)
    # Un lien symbolique à cet emplacement n'est ni suivi ni remplacé (ticket 15e80eea),
    # et ne fait pas refuser le contrat pour autant : seul le libellé saisi n'est pas
    # gardé, le domaine garde son slug à l'écran.
    if not target.is_file() and not crosses_link(root, target):
        file_write_domain(root, slug, label)
