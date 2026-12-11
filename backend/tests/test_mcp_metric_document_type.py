"""Métriques de modèle par les primitives communes (ticket docflow 82701310, évolution
de 68acadff) : l'agent lit, écrit et supprime une métrique par les mêmes opérations que
l'écran (`domains/metrics.py`) ; l'index la range et la relie à ses datasets."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI

from ossie_studio.doc_index.extract import doc_key, index_file
from ossie_studio.domains.documents import Domain, write_domain
from tests.space_fixture import ApiSpace
from tests.test_index_search_domains import VENTES
from tests.test_mcp_domain_document_types import (  # noqa: F401
    CLIENT,
    COMMANDE,
    DOMAIN,
    PANIER,
    _call,
    _files,
    _write,
    space,
)


def _metric(name: str, expression: str, *datasets: str, **extension: Any) -> dict[str, Any]:
    return {
        "document_type": "metrique_dataset",
        "identity": {"domain": "ventes", "name": name},
        "content": {
            "ossie": {
                "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": expression}]},
                "description": f"Métrique {name}.",
            },
            "extension": {"datasets": list(datasets), **extension},
        },
    }


CA = _metric("ca", "SUM(commande.id)", "commande", "client", datatype="Decimal")


async def test_ecrire_lire_lister_supprimer(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    error, body = await _write(app, space, DOMAIN, CLIENT, COMMANDE, CA)
    assert not error, body
    files = await _files(app, space)
    head = yaml.safe_load(files["ventes.domain.yaml"])
    # La métrique garde la forme standard d'Ossie, dans `ventes.domain.yaml` (ticket
    # 8962ed8d) ; ses datasets et son type à côté.
    assert head["metrics"] == [
        {
            "name": "ca",
            "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "SUM(commande.id)"}]},
            "description": "Métrique ca.",
        }
    ]
    assert head["metric_extensions"] == {
        "ca": {"datasets": ["commande", "client"], "datatype": "Decimal"}
    }
    for file in ("ventes.client.dataset.yaml", "ventes.commande.dataset.yaml"):
        assert "metrics" not in yaml.safe_load(files[file])["semantic_model"][0]

    error, listed = await _call(
        app, space, "list_documents", document_type="metrique_dataset", view="draft"
    )
    [item] = listed["documents"]
    assert item["path"] == "domaines/ventes.domain.yaml"
    assert (item["datasets"], item["datatype"]) == (["commande", "client"], "Decimal")
    error, read = await _call(
        app, space, "read_document", document_type="metrique_dataset",
        identity=CA["identity"], view="draft",
    )  # fmt: skip
    assert read["content"]["ossie"]["name"] == "ca"
    assert read["content"]["extension"] == {
        "datasets": ["commande", "client"],
        "datatype": "Decimal",
    }
    error, schema = await _call(app, space, "read_schema", document_type="metrique_dataset")
    assert not error and schema["schema"]["properties"]["ossie"] == {"$ref": "#/$defs/Metric"}

    # La même métrique à l'écran du domaine.
    detail = (await space.client.get(f"{space.base}/domains/ventes")).json()
    assert [m["name"] for m in detail["metrics"]] == ["ca"]

    # Rejeu : réécrire à l'identique ne change rien.
    before = await _files(app, space)
    same = {"document_type": "metrique_dataset", "identity": CA["identity"]}
    error, body = await _write(app, space, {**same, "content": read["content"]})
    assert not error, body
    assert await _files(app, space) == before

    error, body = await _call(
        app, space, "write_documents", message="domaine",
        documents=[{**same, "version": read["version"], "delete": True}],
    )  # fmt: skip
    assert not error, body
    head = yaml.safe_load((await _files(app, space))["ventes.domain.yaml"])
    assert "metrics" not in head and "metric_extensions" not in head


async def test_memes_refus_que_l_ecran(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    cases = [
        (_metric("vide", "  ", "commande"), "$.documents[3].content.ossie.expression",
         "metric_expression_required"),
        (_metric("mixte", "COUNT(*)", "commande", "panier"),
         "$.documents[3].content.extension.datasets", "metric_cross_document"),
        (_metric("absent", "COUNT(*)", "fantome"), "$.documents[3].content.extension.datasets",
         "metric_dataset_missing"),
    ]  # fmt: skip
    for metric, path, problem in cases:
        error, body = await _write(app, space, DOMAIN, COMMANDE, PANIER, metric)
        assert error, metric
        [refusal] = body["errors"]
        assert (refusal["path"], refusal["problem"]) == (path, problem)
    # Type hors liste et aucun dataset : refusés par le schéma du contenu.
    for metric in (_metric("t", "COUNT(*)", "commande", datatype="Entier"), _metric("d", "1")):
        error, body = await _write(app, space, DOMAIN, COMMANDE, metric)
        assert error and body["errors"][0]["code"] == "write_content_invalid"
    # Une propriété d'Ossie que le service ne garde pas est refusée, pas perdue.
    lost = _metric("perdue", "COUNT(*)", "commande")
    lost["content"]["ossie"]["ai_context"] = "x"
    error, body = await _write(app, space, DOMAIN, COMMANDE, lost)
    assert error and "ai_context" in body["errors"][0]["message"]


def _indexed(root: Path, rel: str) -> Any:
    found = index_file(rel, (root / rel).read_bytes())
    assert found is not None
    return found


def test_index_range_la_metrique_et_la_relie_a_ses_datasets(tmp_path: Path) -> None:
    write_domain(tmp_path, VENTES)
    head = _indexed(tmp_path, "domaines/ventes.domain.yaml")
    assert doc_key("metrique_dataset", "ventes", "nb_commandes") in head.keys
    assert doc_key("dataset", "ventes", "Commandes") in head.refs
    # Le dataset cité porte cette clé, dans son propre fichier.
    dataset = _indexed(tmp_path, "domaines/ventes.commandes.dataset.yaml")
    assert doc_key("dataset", "ventes", "Commandes") in dataset.keys
    assert not any(k.startswith("metrique_dataset") for k in dataset.keys)
    # Domaine sans métrique : rien de plus dans l'index.
    write_domain(tmp_path, Domain(name="vide", datasets=VENTES.datasets[:1]))
    empty = _indexed(tmp_path, "domaines/vide.domain.yaml")
    assert not any(k.startswith("metrique_dataset") for k in empty.keys)


async def test_nom_non_canonique_refuse_sans_rien_ecrire(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    """Ticket b14a2694 : le service range le nom rogné (` ca` devient `ca`) alors que la
    primitive le localise tel quel ; l'écriture était acceptée et la métrique introuvable
    sous l'identité donnée. Un nom entouré d'espaces ou porteur d'un caractère de contrôle
    est refusé sur `name`, rien n'est écrit ; le nom canonique se relit et se rejoue."""
    error, body = await _write(app, space, DOMAIN, CLIENT, COMMANDE)
    assert not error, body
    before = await _files(app, space)
    for given in (" ca", "ca ", "a\nb", "\tca"):
        error, body = await _write(app, space, _metric(given, "SUM(commande.id)", "commande"))
        assert error, given
        [refusal] = body["errors"]
        assert refusal["code"] == "write_identity_invalid", (given, refusal)
        assert refusal["path"].endswith("identity.name"), (given, refusal)
    assert await _files(app, space) == before

    error, body = await _write(app, space, CA)
    assert not error, body
    error, read = await _call(
        app, space, "read_document", document_type="metrique_dataset",
        identity=CA["identity"], view="draft",
    )  # fmt: skip
    assert not error and read["content"]["ossie"]["name"] == "ca"
    written = await _files(app, space)
    same = {"document_type": "metrique_dataset", "identity": CA["identity"]}
    error, body = await _write(app, space, {**same, "content": read["content"]})
    assert not error, body
    assert await _files(app, space) == written
