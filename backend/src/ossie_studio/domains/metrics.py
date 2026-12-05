"""Métriques de modèle d'un domaine (ticket docflow 68acadff, epic « Modèle
sémantique Ossie »).

Gael, 29/11/2026 : option « métriques de modèle seulement ». Une métrique est une
entrée `SemanticModel.metrics` d'Ossie, écrite sous cette forme dans
`<domaine>.domain.yaml` (ticket 8962ed8d) ; ses datasets et son type sont des
extensions, à côté d'elle dans le même fichier (`metric_extensions`). Une métrique
« de dataset » est une métrique de modèle qui porte sur un seul dataset. Les
métriques restent modifiables au niveau du modèle, y compris pour les datasets
dérivés (Gael, 19/11).

Fonctions pures, appelées par l'API dans le brouillon de la personne ; le domaine
est vérifié en entier (`check_domain`) avant d'être écrit.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ossie_studio.domains.documents import Domain, DomainError, Metric, check_domain


@dataclass
class MetricInput:
    name: str
    expression: str = ""
    datasets: list[str] = field(default_factory=list)
    datatype: str = ""
    description: str = ""


def _build(domain: Domain, data: MetricInput) -> Metric:
    datasets = list(dict.fromkeys(d for d in data.datasets if d))
    if not datasets:
        # Ses datasets disent sa nature : le document Ossie complet où elle va.
        raise DomainError("metric_datasets_required", data.name.strip())
    found = domain.dataset(datasets[0])
    return Metric(
        name=data.name.strip(),
        expression=data.expression.strip(),
        datasets=datasets,
        datatype=data.datatype,
        description=data.description.strip(),
        consultable=found.consultable if found is not None else True,
    )


def save_metric(domain: Domain, data: MetricInput, current: str | None = None) -> Metric:
    """Crée (`current` None) ou remplace la métrique `current` ; lève DomainError."""
    metric = _build(domain, data)
    if current is None:
        domain.metrics.append(metric)
    else:
        index = next((i for i, m in enumerate(domain.metrics) if m.name == current), None)
        if index is None:
            raise DomainError("metric_not_found", current)
        domain.metrics[index] = metric
    check_domain(domain)
    return metric


def delete_metric(domain: Domain, name: str) -> None:
    before = len(domain.metrics)
    domain.metrics = [m for m in domain.metrics if m.name != name]
    if len(domain.metrics) == before:
        raise DomainError("metric_not_found", name)
