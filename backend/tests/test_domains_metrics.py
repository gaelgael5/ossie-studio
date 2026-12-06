"""Métriques de modèle d'un domaine (ticket docflow 68acadff ; option « modèle
seul » décidée par Gael le 29/11/2026) : la métrique est un objet `Metric` d'Ossie,
au niveau du modèle. Depuis le ticket 8962ed8d, elle est rangée sous cette forme dans
`<domaine>.domain.yaml` (`metrics`), ses datasets et son type à côté
(`metric_extensions`) ; aucun fichier de dataset ne la porte."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI

from ossie_studio.domains.derive import remove_dataset
from ossie_studio.domains.documents import (
    AssetRef,
    Dataset,
    Domain,
    DomainError,
    DomainField,
    _ossie_document,
    _ossie_validator,
    domain_documents,
    read_domain,
    write_domain,
)
from ossie_studio.domains.manual import DatasetInput, FieldInput, save_manual_dataset
from ossie_studio.domains.metrics import MetricInput, delete_metric, save_metric
from tests.space_fixture import ApiSpace
from tests.test_curation_referentiel_links import ASSET, _fresh_caches, sp  # noqa: F401


def _consultable(name: str, derived: bool = False) -> Dataset:
    return Dataset(
        name, f"dwh.{name.lower()}", True, derived,
        asset=AssetRef("dwh", f"{name.lower()}.schema.yaml") if derived else None,
        description=name, fields=[DomainField("montant", "montant", datatype="Decimal")],
    )  # fmt: skip


def _virtual(name: str) -> Dataset:
    return Dataset(
        name, f"manuel:ventes/{name}", False, False, description=name,
        fields=[DomainField("id", "id")],
    )  # fmt: skip


def _domain() -> Domain:
    return Domain(
        name="ventes",
        datasets=[
            _consultable("Commande", derived=True),
            _consultable("Ligne"),
            _virtual("Panier"),
        ],
    )


def test_metrique_sur_un_dataset_derive_au_niveau_du_modele() -> None:
    domain = _domain()
    save_metric(
        domain,
        MetricInput("ca_total", "SUM(Commande.montant)", ["Commande"], "Decimal", "Chiffre"),
    )
    docs = domain_documents(domain)  # chaque fichier validé contre son schéma
    head = docs["ventes.domain.yaml"]
    assert head["metrics"] == [
        {
            "name": "ca_total",
            "expression": {
                "dialects": [{"dialect": "ANSI_SQL", "expression": "SUM(Commande.montant)"}]
            },
            "description": "Chiffre",
        }
    ]
    # Le type et les datasets restent hors du standard.
    assert head["metric_extensions"] == {
        "ca_total": {"datasets": ["Commande"], "datatype": "Decimal"}
    }
    # Le dataset dérivé n'a pas bougé, et aucun fichier de dataset ne porte la métrique.
    assert [f.name for f in domain.datasets[0].fields] == ["montant"]
    for name in (
        "ventes.commande.dataset.yaml",
        "ventes.ligne.dataset.yaml",
        "ventes.panier.vdataset.yaml",
    ):
        assert set(docs[name]["semantic_model"][0]) == {"name", "datasets"}
    # Le document Ossie complet (ticket 02705240) la remet dans le modèle, valide
    # contre le schéma officiel 0.1.1.
    full = _ossie_document(domain, True)
    assert full is not None
    assert full["semantic_model"][0]["metrics"] == head["metrics"]
    assert list(_ossie_validator().iter_errors(full)) == []
    virtual = _ossie_document(domain, False)
    assert virtual is not None and "metrics" not in virtual["semantic_model"][0]


def test_metrique_sur_deux_datasets_consultables_ecrite_puis_relue(tmp_path: Path) -> None:
    domain = _domain()
    save_metric(domain, MetricInput("panier_moyen", "AVG(Ligne.montant)", ["Commande", "Ligne"]))
    write_domain(tmp_path, domain)
    read = read_domain(tmp_path, "ventes")
    assert read is not None and read.warnings == []
    [metric] = read.metrics
    assert (metric.name, metric.datasets, metric.consultable) == (
        "panier_moyen",
        ["Commande", "Ligne"],
        True,
    )


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (MetricInput("m", "COUNT(*)", ["Commande", "Panier"]), "metric_cross_document"),
        (MetricInput("m", "  ", ["Commande"]), "metric_expression_required"),
        (MetricInput("m", "COUNT(*)", ["Commande"], "Entier"), "metric_datatype_invalid"),
        (MetricInput("m", "COUNT(*)", []), "metric_datasets_required"),
        (MetricInput("m", "COUNT(*)", ["Absent"]), "metric_dataset_missing"),
    ],
)
def test_metrique_refusee(data: MetricInput, code: str) -> None:
    with pytest.raises(DomainError) as exc:
        save_metric(_domain(), data)
    assert exc.value.code == code


def test_nom_pris_modifier_et_supprimer() -> None:
    domain = _domain()
    save_metric(domain, MetricInput("nb", "COUNT(*)", ["Commande"]))
    with pytest.raises(DomainError) as exc:
        save_metric(domain, MetricInput("nb", "COUNT(*)", ["Ligne"]))
    assert exc.value.code == "metric_name_taken"
    domain.metrics = domain.metrics[:1]
    save_metric(domain, MetricInput("nb_commandes", "COUNT(*)", ["Commande"]), "nb")
    assert [m.name for m in domain.metrics] == ["nb_commandes"]
    delete_metric(domain, "nb_commandes")
    assert domain.metrics == []
    with pytest.raises(DomainError):
        delete_metric(domain, "nb_commandes")


def test_retirer_ou_renommer_un_dataset_fait_suivre_ses_metriques() -> None:
    domain = _domain()
    save_metric(domain, MetricInput("nb_paniers", "COUNT(*)", ["Panier"]))
    save_metric(domain, MetricInput("nb_lignes", "COUNT(*)", ["Ligne"]))
    _ds, impacts = save_manual_dataset(
        domain,
        DatasetInput("Caddie", consultable=False, fields=[FieldInput("id", previous="id")]),
        "Panier",
    )
    assert ("metric", "nb_paniers", "follows") in {(i.kind, i.name, i.effect) for i in impacts}
    assert domain.metrics[0].datasets == ["Caddie"]
    remove_dataset(domain, "Ligne")
    assert [m.name for m in domain.metrics] == ["nb_paniers"]


async def test_api_creer_lister_supprimer(sp: ApiSpace, app: FastAPI) -> None:  # noqa: F811
    api = f"{sp.base}/domains"
    assert (await sp.client.post(api, json={"name": "ventes"})).status_code == 201
    body = {"assets": [{"source": "app", "path": ASSET}]}
    assert (await sp.client.post(f"{api}/ventes/assets", json=body)).status_code == 200
    metric = {"name": "nb", "datasets": ["Order"], "expression": "COUNT(*)", "datatype": "Integer"}
    r = await sp.client.post(f"{api}/ventes/metrics", json=metric)
    assert r.status_code == 201, r.text
    detail = (await sp.client.get(f"{api}/ventes")).json()
    assert [(m["name"], m["datasets"], m["datatype"]) for m in detail["metrics"]] == [
        ("nb", ["Order"], "Integer")
    ]
    r = await sp.client.post(f"{api}/ventes/metrics", json=metric)
    assert r.status_code == 409 and r.json()["error"] == "metric_name_taken"
    r = await sp.client.put(f"{api}/ventes/metrics/nb", json={**metric, "expression": ""})
    assert r.status_code == 400 and r.json()["error"] == "metric_expression_required"
    assert (await sp.client.delete(f"{api}/ventes/metrics/nb")).status_code == 200
    assert (await sp.client.get(f"{api}/ventes")).json()["metrics"] == []
