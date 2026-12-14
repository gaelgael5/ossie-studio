"""Ce que citent les liens d'un objet (ticket 0318d40d) : contrats, datasets et pages de
documentation, vérifiés contre leur espace. Une cible disparue est **signalée** sur l'objet,
jamais refusée ni retirée (même règle que les contrats des flux depuis le ticket 38b57b11) :
retirer un dataset ou déplacer une page ne doit pas empêcher de toucher à la cartographie.

À part de `space` : ces vérifications lisent les espaces Contrats, Domaines et
Documentation, qui lisent eux-mêmes la cartographie (imports tardifs)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.errors import Problem
from ossie_studio.cartographie.model import FLOW_CONTRACTS
from ossie_studio.cartographie.object_links import (
    DATASET_DOMAIN,
    DATASET_NAME,
    DOCUMENT_ID,
    ObjectLinks,
)

DATASETS_FIELD = "datasets"
DOCUMENTS_FIELD = "documentation"


def dataset_detail(item: dict[str, Any]) -> str:
    return f"{item.get(DATASET_DOMAIN, '')} · {item.get(DATASET_NAME, '')}"


class DatasetIndex:
    """Les datasets de chaque domaine, lus une fois par domaine. None : le domaine
    n'existe pas, ou ne se lit pas (on ne dit pas alors qu'un dataset y manque : le
    domaine est déjà signalé par sa propre validation)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._names: dict[str, set[str] | None] = {}
        self._unreadable: set[str] = set()

    def _read(self, domain: str) -> set[str] | None:
        # Import tardif : le module des domaines lit la cartographie.
        from ossie_studio.domains.documents import DomainError, read_domain

        try:
            found = read_domain(self.root, domain)
        except DomainError:
            self._unreadable.add(domain)
            return None
        return {d.name for d in found.datasets} if found is not None else None

    def exists(self, domain: str, dataset: str) -> bool:
        if domain not in self._names:
            self._names[domain] = self._read(domain)
        names = self._names[domain]
        if names is None:
            return domain in self._unreadable
        return dataset in names


def document_exists(root: Path, doc_id: str) -> bool:
    # Import tardif : l'espace Documentation lit les contrats, qui lisent la cartographie.
    from ossie_studio.documentation.format import find_document

    return find_document(root, doc_id) is not None


def broken_links(root: Path, citing: Iterable[tuple[str, ObjectLinks]]) -> list[Problem]:
    """Les liens cassés des objets `citing` ((chemin du fichier de l'objet, liens)) :
    contrat, opération, fichier ou schéma disparu (mêmes codes qu'avant le ticket
    0318d40d), dataset ou page introuvable."""
    # Import tardif : l'espace Contrats lit la cartographie (clés), pas l'inverse.
    from ossie_studio.contrats.operations import ContractIndex, flow_refs, ref_detail
    from ossie_studio.contrats.raw import scoped_raw

    contracts: ContractIndex | None = None
    datasets = DatasetIndex(root)
    out: list[Problem] = []
    for path, links in citing:
        if links.contracts:
            contracts = contracts or ContractIndex(root, scoped_raw())
            for broken in contracts.broken(flow_refs(list(links.contracts))):
                # Le schéma et sa version cités (ticket 3d6e0c06) entrent dans le détail.
                detail = ref_detail(broken.ref) if broken.ref is not None else broken.contract
                out.append(Problem(path, broken.code, detail, field=FLOW_CONTRACTS))
        for item in links.datasets:
            domain, name = item.get(DATASET_DOMAIN), item.get(DATASET_NAME)
            if isinstance(domain, str) and isinstance(name, str):
                if not datasets.exists(domain, name):
                    out.append(
                        Problem(
                            path,
                            "object_link_dataset_unknown",
                            dataset_detail(item),
                            field=DATASETS_FIELD,
                        )
                    )
        for item in links.documents:
            doc_id = item.get(DOCUMENT_ID)
            if isinstance(doc_id, str) and not document_exists(root, doc_id):
                out.append(
                    Problem(path, "object_link_document_unknown", doc_id, field=DOCUMENTS_FIELD)
                )
    return out


def described_links(root: Path, links: ObjectLinks) -> dict[str, list[dict[str, Any]]]:
    """Les liens d'un objet pour sa fiche : chaque entrée telle qu'écrite, avec `broken`
    (le code du signalement, vide si la cible existe) ; une page de documentation porte
    aussi son titre (vide si elle est introuvable)."""
    # Import tardif : l'espace Contrats lit la cartographie (clés), pas l'inverse.
    from ossie_studio.contrats.operations import ContractIndex, flow_refs
    from ossie_studio.contrats.raw import scoped_raw
    from ossie_studio.documentation.format import find_document

    contracts = ContractIndex(root, scoped_raw()) if links.contracts else None
    datasets = DatasetIndex(root)
    out: dict[str, list[dict[str, Any]]] = {
        FLOW_CONTRACTS: [],
        DATASETS_FIELD: [],
        DOCUMENTS_FIELD: [],
    }
    for item in links.contracts:
        refs = flow_refs([item])
        broken = contracts.broken(refs) if contracts is not None and refs else []
        out[FLOW_CONTRACTS].append({**item, "broken": broken[0].code if broken else ""})
    for item in links.datasets:
        domain, name = item.get(DATASET_DOMAIN), item.get(DATASET_NAME)
        known = isinstance(domain, str) and isinstance(name, str) and datasets.exists(domain, name)
        broken = "" if known else "object_link_dataset_unknown"
        out[DATASETS_FIELD].append({**item, "broken": broken})
    for item in links.documents:
        doc_id = item.get(DOCUMENT_ID)
        found = find_document(root, doc_id) if isinstance(doc_id, str) else None
        out[DOCUMENTS_FIELD].append(
            {
                **item,
                "title": found.title if found is not None else "",
                "broken": "" if found is not None else "object_link_document_unknown",
            }
        )
    return out
