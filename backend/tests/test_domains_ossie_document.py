"""Document Ossie complet d'un domaine, assemblé à la demande (ticket docflow 02705240, epic
« Modèle sémantique Ossie »).

Gael, 5 décembre 2026 : à la demande, le modèle complet d'un domaine (ses datasets, leurs
relations, leurs métriques) en un seul document Ossie 0.1.1 standard, téléchargé sous
`<domaine>.ossie.yaml` (consultable) ou `<domaine>.virtuel.ossie.yaml` (virtuel), calculé
depuis les fichiers du domaine et jamais écrit.

Référence (critère 4) : `tests/fixtures/ossie_documents/` contient les documents que
produisait le code d'avant le ticket 8962ed8d (`render_domain` du commit `d0f46e9^`) pour
les domaines d'essai ci-dessous, construits à l'identique avec les mêmes classes. Domaines
abstraits et inventés."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.domains.documents import (
    AssetRef,
    Dataset,
    Domain,
    DomainError,
    DomainField,
    Metric,
    Reference,
    Relationship,
    _ossie_validator,
    assemble_ossie_document,
    read_domain,
    render_domain,
    write_domain,
)
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.sources.explorer import clear_caches
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api import _as

REFERENCES = Path(__file__).parent / "fixtures" / "ossie_documents"


# --- Les domaines d'essai (les mêmes que ceux qui ont produit les références) ---------------


def ventes() -> Domain:
    commandes = Dataset(
        "Commandes", "dbo.commandes", True, True,
        asset=AssetRef("base-essai", "dbo.commandes.schema.yaml"),
        description="Les commandes passées dans la boutique d'essai.",
        fields=[
            DomainField("id", "id", "Numéro de la commande", "Identifiant", "Integer", "id"),
            DomainField("client_id", "client_id", datatype="Integer", property="client_id"),
            DomainField("montant", "montant", "Montant toutes taxes comprises", "Montant",
                        "Decimal", "montant"),
            DomainField("passee_le", "passee_le", datatype="DateTime", property="passee_le"),
        ],
        primary_key=["id"],
        unique_keys=[["id", "client_id"]],
    )  # fmt: skip
    clients = Dataset(
        "Clients", "dbo.clients", True, True,
        asset=AssetRef("base-essai", "dbo.clients.schema.yaml"),
        fields=[
            DomainField("id", "id", datatype="Integer", property="id"),
            DomainField("nom", "nom", label="Nom", datatype="String", property="nom"),
        ],
        primary_key=["id"],
    )  # fmt: skip
    return Domain(
        name="ventes",
        label="Ventes d'essai",
        description="Les ventes de la boutique d'essai.",
        datasets=[commandes, clients],
        relationships=[
            Relationship("commandes_client", "Commandes", "Clients", ["client_id"], ["id"])
        ],
        metrics=[
            Metric("chiffre_affaires", "SUM(Commandes.montant)", ["Commandes"], "Decimal",
                   "Somme des montants des commandes."),
        ],
    )  # fmt: skip


def expedition() -> Domain:
    article = Dataset(
        "Article", "raw:depot-essai/article.schema.yaml", False, True,
        asset=AssetRef("depot-essai", "article.schema.yaml"),
        description="Un article à expédier.",
        fields=[
            DomainField("Numero", "Numero", "Numéro de l'article", datatype="String",
                        property="Numero"),
            DomainField("AdresseId", "AdresseId", datatype="String", property="AdresseId"),
            DomainField("Poids", "Poids", label="Poids (kg)", datatype="Float", property="Poids"),
        ],
        primary_key=["Numero"],
    )  # fmt: skip
    adresse = Dataset(
        "Adresse", "raw:depot-essai/adresse.schema.yaml", False, True,
        asset=AssetRef("depot-essai", "adresse.schema.yaml"),
        fields=[
            DomainField("Id", "Id", datatype="String", property="Id"),
            DomainField("Ville", "Ville", datatype="String", property="Ville"),
        ],
        primary_key=["Id"],
    )  # fmt: skip
    return Domain(
        name="expedition",
        datasets=[article, adresse],
        relationships=[
            Relationship("article_adresse", "Article", "Adresse", ["AdresseId"], ["Id"])
        ],
        # Une référence ne s'exprime pas en relation Ossie 0.1.1 : jamais dans le document.
        references=[
            Reference("Article_Adresse", "Article", "AdresseId", "Adresse", "field", "n:1")
        ],
        metrics=[Metric("poids_total", "SUM(Article.Poids)", ["Article"], "Float")],
    )


def mixte() -> Domain:
    lignes = Dataset(
        "Lignes", "dbo.lignes", True, True,
        asset=AssetRef("base-essai", "dbo.lignes.schema.yaml"),
        fields=[
            DomainField("id", "id", datatype="Integer", property="id"),
            DomainField("produit_id", "produit_id", datatype="Integer", property="produit_id"),
            DomainField("quantite", "quantite", datatype="Integer", property="quantite"),
        ],
        primary_key=["id"],
    )  # fmt: skip
    produits = Dataset(
        "Produits", "dbo.produits", True, False,
        description="Saisi à la main.",
        fields=[DomainField("id", "id", datatype="Integer"), DomainField("libelle", "libelle")],
        primary_key=["id"],
    )  # fmt: skip
    panier = Dataset(
        "Panier", "raw:depot-essai/panier.schema.yaml", False, True,
        asset=AssetRef("depot-essai", "panier.schema.yaml"),
        fields=[
            DomainField("Code", "Code", datatype="String", property="Code"),
            DomainField("ArticleCode", "ArticleCode", datatype="String", property="ArticleCode"),
        ],
    )  # fmt: skip
    article = Dataset(
        "Article", "raw:depot-essai/article.schema.yaml", False, True,
        asset=AssetRef("depot-essai", "article.schema.yaml"),
        fields=[DomainField("Code", "Code", datatype="String", property="Code")],
        primary_key=["Code"],
    )  # fmt: skip
    return Domain(
        name="mixte",
        description="Des datasets consultables et virtuels.",
        datasets=[lignes, panier, produits, article],
        relationships=[
            Relationship("lignes_produit", "Lignes", "Produits", ["produit_id"], ["id"]),
            Relationship("panier_article", "Panier", "Article", ["ArticleCode"], ["Code"]),
        ],
        metrics=[
            Metric("quantite_totale", "SUM(Lignes.quantite)", ["Lignes"], "Integer"),
            Metric("nb_paniers", "COUNT(Panier.Code)", ["Panier"], "Integer",
                   "Nombre de paniers.", consultable=False),
        ],
    )  # fmt: skip


def _stored(tmp_path: Path, domain: Domain) -> Domain:
    """Le domaine tel que les fichiers d'aujourd'hui le rendent : écrit (un fichier par
    dataset), puis relu."""
    write_domain(tmp_path, domain)
    again = read_domain(tmp_path, domain.name)
    assert again is not None and again.warnings == []
    return again


def _assert_standard(text: str) -> dict[str, Any]:
    doc: dict[str, Any] = load_schema(text)
    errors = [e.message for e in _ossie_validator().iter_errors(doc)]
    assert errors == []
    return doc


def _model(text: str) -> dict[str, Any]:
    model: dict[str, Any]
    (model,) = _assert_standard(text)["semantic_model"]
    return model


# --- Critère 4 : le même contenu que l'ancien `<nom>.ossie.yaml` ----------------------------


@pytest.mark.parametrize("make", [ventes, expedition, mixte], ids=lambda f: f.__name__)
def test_meme_contenu_que_l_ancien_format(tmp_path: Path, make) -> None:  # type: ignore[no-untyped-def]
    domain = _stored(tmp_path, make())
    for consultable, suffix in ((True, ".ossie.yaml"), (False, ".virtuel.ossie.yaml")):
        reference = REFERENCES / f"{domain.name}{suffix}"
        if reference.exists():
            assert assemble_ossie_document(domain, consultable) == reference.read_text("utf-8")
        else:  # l'ancien code n'écrivait pas ce document : il n'y en a pas
            with pytest.raises(DomainError) as refused:
                assemble_ossie_document(domain, consultable)
            assert refused.value.code == "domain_ossie_empty"


def test_les_references_sont_celles_de_l_ancien_code() -> None:
    assert sorted(p.name for p in REFERENCES.iterdir()) == [
        "expedition.virtuel.ossie.yaml",
        "mixte.ossie.yaml",
        "mixte.virtuel.ossie.yaml",
        "ventes.ossie.yaml",
    ]


# --- Critères 1 à 3 : contenu, norme, aucune donnée propre à Ossie-studio ------------------


def test_domaine_consultable(tmp_path: Path) -> None:
    text = assemble_ossie_document(_stored(tmp_path, ventes()), True)
    model = _model(text)
    assert model["name"] == "ventes"
    assert [d["name"] for d in model["datasets"]] == ["Commandes", "Clients"]
    assert [r["name"] for r in model["relationships"]] == ["commandes_client"]
    assert [m["name"] for m in model["metrics"]] == ["chiffre_affaires"]
    for studio in ("asset", "base-essai", "datatype", "Decimal", "consultable", "derived",
                   "custom_extensions", "property", "Ventes d'essai"):  # fmt: skip
        assert studio not in text, studio


def test_domaine_virtuel(tmp_path: Path) -> None:
    domain = _stored(tmp_path, expedition())
    text = assemble_ossie_document(domain, False)
    model = _model(text)
    assert [d["name"] for d in model["datasets"]] == ["Article", "Adresse"]
    assert model["datasets"][0]["source"] == "raw:depot-essai/article.schema.yaml"
    assert [r["name"] for r in model["relationships"]] == ["article_adresse"]
    assert [m["name"] for m in model["metrics"]] == ["poids_total"]
    assert "Article_Adresse" not in text and "n:1" not in text  # une référence n'y est pas
    with pytest.raises(DomainError) as refused:
        assemble_ossie_document(domain, True)
    assert (refused.value.code, refused.value.detail) == (
        "domain_ossie_empty",
        "expedition.ossie.yaml",
    )


def test_domaine_mixte_chaque_lien_dans_un_seul_document(tmp_path: Path) -> None:
    domain = _stored(tmp_path, mixte())
    consultable = _model(assemble_ossie_document(domain, True))
    virtual = _model(assemble_ossie_document(domain, False))
    assert [d["name"] for d in consultable["datasets"]] == ["Lignes", "Produits"]
    assert [d["name"] for d in virtual["datasets"]] == ["Panier", "Article"]
    assert [r["name"] for r in consultable["relationships"]] == ["lignes_produit"]
    assert [r["name"] for r in virtual["relationships"]] == ["panier_article"]
    assert [m["name"] for m in consultable["metrics"]] == ["quantite_totale"]
    assert [m["name"] for m in virtual["metrics"]] == ["nb_paniers"]


# --- Critères 5, 6 et 8 : sans dataset, déterministe, fichier invalide ----------------------


def test_domaine_sans_dataset_aucun_document() -> None:
    for consultable in (True, False):
        with pytest.raises(DomainError) as refused:
            assemble_ossie_document(Domain(name="vide"), consultable)
        assert refused.value.code == "domain_ossie_empty"


def test_memes_octets_a_chaque_demande(tmp_path: Path) -> None:
    domain = _stored(tmp_path, mixte())
    assert assemble_ossie_document(domain, True) == assemble_ossie_document(
        _stored(tmp_path, mixte()), True
    )


def test_domaine_incoherent_refuse_avec_la_regle() -> None:
    domain = ventes()
    domain.relationships[0].to_columns = ["absente"]
    with pytest.raises(DomainError) as refused:
        assemble_ossie_document(domain, True)
    assert (refused.value.code, refused.value.detail) == (
        "relationship_column_unknown",
        "Clients.absente",
    )


# --- Par l'API : route, noms de fichiers, brouillon intact, refus ---------------------------


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    files: dict[str, str | None] = {}
    for make in (ventes, expedition, mixte):
        files.update({f"domaines/{n}": t for n, t in render_domain(make()).items()})
    forge_edit(space, files)
    return space


def _url(sp: ApiSpace, name: str, kind: str | None = None) -> str:
    query = f"?kind={kind}" if kind else ""
    return f"{sp.base}/domains/{name}/ossie-document{query}"


async def _draft(sp: ApiSpace) -> list[dict[str, Any]]:
    response = await sp.client.get(f"{sp.base}/draft")
    assert response.status_code == 200, response.text
    objects: list[dict[str, Any]] = response.json()["objects"]
    return objects


@pytest.mark.parametrize(
    ("name", "kind", "filename"),
    [
        ("ventes", None, "ventes.ossie.yaml"),
        ("ventes", "consultable", "ventes.ossie.yaml"),
        ("expedition", "virtual", "expedition.virtuel.ossie.yaml"),
        ("mixte", "consultable", "mixte.ossie.yaml"),
        ("mixte", "virtual", "mixte.virtuel.ossie.yaml"),
    ],
)
async def test_telecharger_le_document(sp: ApiSpace, name: str, kind: str, filename: str) -> None:
    """Critères 4, 6 et 11 : le document de l'ancien format, à l'octet près, sous son nom."""
    first = await sp.client.get(_url(sp, name, kind))
    assert first.status_code == 200, first.text
    assert first.headers["content-disposition"] == f'attachment; filename="{filename}"'
    assert first.headers["content-type"].startswith("application/yaml")
    assert first.content == (REFERENCES / filename).read_bytes()
    again = await sp.client.get(_url(sp, name, kind))
    assert again.content == first.content


async def test_rien_n_est_ecrit_dans_le_brouillon(sp: ApiSpace) -> None:
    """Critère 7 : le brouillon a une modification en cours ; télécharger n'y change rien."""
    created = await sp.client.post(f"{sp.base}/domains", json={"name": "vide"})
    assert created.status_code == 201, created.text
    before = await _draft(sp)
    assert [(o["path"], o["state"]) for o in before] == [("domaines/vide.domain.yaml", "created")]
    statuses = [
        (await sp.client.get(_url(sp, name, kind))).status_code
        for name, kind in (("ventes", "consultable"), ("mixte", "virtual"), ("vide", "consultable"))
    ]
    # Deux documents servis, un refus (domaine sans dataset) : aucun n'écrit dans le brouillon.
    assert statuses == [200, 200, 404]
    assert await _draft(sp) == before


async def test_sans_dataset_de_la_sorte_un_code_stable(sp: ApiSpace) -> None:
    """Critère 5 : un domaine sans dataset, ou sans dataset de la nature demandée."""
    assert (await sp.client.post(f"{sp.base}/domains", json={"name": "vide"})).status_code == 201
    for name, kind, detail in (
        ("vide", "consultable", "vide.ossie.yaml"),
        ("vide", "virtual", "vide.virtuel.ossie.yaml"),
        ("ventes", "virtual", "ventes.virtuel.ossie.yaml"),
        ("expedition", "consultable", "expedition.ossie.yaml"),
    ):
        refused = await sp.client.get(_url(sp, name, kind))
        assert refused.status_code == 404, refused.text
        assert refused.json()["error"] == "domain_ossie_empty"
        assert refused.json()["error_args"]["detail"] == detail


async def test_fichier_de_dataset_invalide_aucun_document(sp: ApiSpace) -> None:
    """Critère 8 : un fichier écrit à la main hors de la norme ; la règle est nommée."""
    texts = render_domain(ventes())
    broken = texts["ventes.clients.dataset.yaml"].replace("source: dbo.clients", "source: 12")
    assert broken != texts["ventes.clients.dataset.yaml"]
    forge_edit(sp, {"domaines/ventes.clients.dataset.yaml": broken})
    refused = await sp.client.get(_url(sp, "ventes", "consultable"))
    assert refused.status_code == 400, refused.text
    body = refused.json()
    assert body["error"] == "domain_invalid"
    # Le fichier, le chemin dans ce fichier et la règle du schéma Ossie qu'il enfreint.
    assert body["error_args"]["detail"] == (
        "ventes.clients.dataset.yaml : semantic_model/0/datasets/0/source : "
        "12 is not of type 'string'"
    )


async def test_relation_ecrite_a_la_main_vers_un_champ_absent(sp: ApiSpace) -> None:
    head = render_domain(ventes())["ventes.domain.yaml"]
    forge_edit(sp, {"domaines/ventes.domain.yaml": head.replace("- client_id", "- inconnu")})
    refused = await sp.client.get(_url(sp, "ventes"))
    assert (refused.status_code, refused.json()["error"]) == (400, "relationship_column_unknown")
    assert refused.json()["error_args"]["detail"] == "Commandes.inconnu"


async def test_domaine_introuvable(sp: ApiSpace) -> None:
    """Critère 10."""
    for name in ("absent", "Nom Invalide"):
        refused = await sp.client.get(_url(sp, name))
        assert (refused.status_code, refused.json()["error"]) == (404, "domain_not_found")


async def test_sans_le_droit_de_lire_la_curation_refuse(app: FastAPI, sp: ApiSpace) -> None:
    """Critère 9 : `curation:read` est demandé ; avec lui, le document est servi."""
    without = await _as(app, "ana@example.org", ["spaces:read"])
    reader = await _as(app, "leo@example.org", ["spaces:read", "curation:read"])
    try:
        assert (await without.get(_url(sp, "ventes"))).status_code == 403
        allowed = await reader.get(_url(sp, "ventes"))
        assert allowed.status_code == 200, allowed.text
        assert allowed.content == (REFERENCES / "ventes.ossie.yaml").read_bytes()
    finally:
        await without.aclose()
        await reader.aclose()


async def test_sorte_inconnue_refusee(sp: ApiSpace) -> None:
    assert (await sp.client.get(_url(sp, "ventes", "autre"))).status_code == 422
