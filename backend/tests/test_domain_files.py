"""Fichiers d'un domaine : un jeu de fichiers par dataset et un `<domaine>.domain.yaml`
(ticket docflow 8962ed8d). Gael, 05/12/2026 : « le nom des fichiers dataset doivent
porter le nom du domaine. <domaine>.<nom>.dataset.yaml et <domaine>.<nom>.vdataset.yaml
pour les virtuel. […] <domaine>.<nom>.extend.yaml. »

Les critères d'acceptation de la fiche, à la porte d'écriture des domaines
(`domains/documents.py`) ; le numéro du critère est dans le nom ou la docstring de
chaque test.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from ossie_studio.definitions.links import DatasetRef
from ossie_studio.domains.derive import dataset_from_asset, dataset_name, remove_dataset
from ossie_studio.domains.documents import (
    DOMAIN_SCHEMA,
    EXTEND_SCHEMA,
    Dataset,
    Domain,
    DomainError,
    DomainField,
    DomainFile,
    Metric,
    Reference,
    Relationship,
    _ossie_document,
    dataset_slug,
    delete_domain,
    domain_documents,
    is_valid_domain_name,
    list_domain_names,
    list_domains,
    parse_file_name,
    read_domain,
    read_layout,
    render_domain,
    write_domain,
    write_layout,
)
from ossie_studio.domains.manual import DatasetInput, FieldInput, save_manual_dataset
from ossie_studio.parsers.conventions import dump_schema, load_schema
from tests.link_repo import linked_tree

_OSSIE = Draft202012Validator(
    json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "src/ossie_studio/domains/schemas/osi-schema-0.1.1.json"
        ).read_text(encoding="utf-8")
    )
)


def _valid_ossie(doc: Any) -> None:
    errors = list(_OSSIE.iter_errors(doc))
    assert errors == [], [e.message for e in errors]


def _fields(*names: str) -> list[DomainField]:
    return [DomainField(n, n) for n in names]


def _ventes() -> Domain:
    """Le domaine du critère 1 : deux datasets consultables, une relation entre eux."""
    return Domain(
        name="ventes",
        label="Ventes",
        description="Les ventes de la boutique.",
        datasets=[
            Dataset("Client web", "crm.client", True, False, fields=_fields("id")),
            Dataset("Commande", "crm.commande", True, False, fields=_fields("id", "client_id")),
        ],
        relationships=[
            Relationship("commande_client", "Commande", "Client web", ["client_id"], ["id"])
        ],
    )


def _complet() -> Domain:
    """Le même, avec un dataset virtuel, une référence et une métrique."""
    domain = _ventes()
    domain.datasets.append(
        Dataset("Panier", "raw:app/panier.schema.yaml", False, True, fields=_fields("client"))
    )
    domain.references.append(
        Reference("panier_client", "Panier", "client", "Client web", "field", "n:1")
    )
    domain.metrics.append(Metric("nb_commandes", "COUNT(*)", ["Commande"], "Integer", "Nombre."))
    return domain


def _names(root: Path) -> list[str]:
    return sorted(p.name for p in (root / "domaines").iterdir())


def _bytes(root: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in (root / "domaines").iterdir()}


def _doc(root: Path, name: str) -> Any:
    return load_schema((root / "domaines" / name).read_text(encoding="utf-8"))


def _put(root: Path, name: str, doc: Any) -> None:
    (root / "domaines").mkdir(parents=True, exist_ok=True)
    (root / "domaines" / name).write_text(dump_schema(doc), encoding="utf-8")


# --- Noms de fichiers ---------------------------------------------------------------


def test_un_nom_de_fichier_se_decoupe_sans_ambiguite() -> None:
    assert parse_file_name("ventes.domain.yaml") == DomainFile(
        "ventes.domain.yaml", "ventes", "domain"
    )
    assert parse_file_name("ventes.client-web.dataset.yaml") == DomainFile(
        "ventes.client-web.dataset.yaml", "ventes", "dataset", "client-web"
    )
    virtual = parse_file_name("ventes-b2b.panier.vdataset.yaml")
    assert virtual is not None
    assert (virtual.domain, virtual.kind, virtual.dataset) == ("ventes-b2b", "vdataset", "panier")
    extend = parse_file_name("ventes.client-web.extend.yaml")
    assert extend is not None and (extend.kind, extend.dataset) == ("extend", "client-web")
    # Mises en page des diagrammes (ticket 05744921) : reconnues, jamais des datasets.
    layout, dataset_layout = (
        parse_file_name("ventes.class.yaml"),
        parse_file_name("ventes.client-web.class.yaml"),
    )
    assert layout is not None and (layout.kind, layout.dataset) == ("class", "")
    assert dataset_layout is not None
    assert (dataset_layout.kind, dataset_layout.dataset) == ("class", "client-web")
    # Un dataset peut s'appeler « domain » ou « class » : le nombre de parties tranche.
    named = parse_file_name("ventes.domain.dataset.yaml")
    assert named is not None and (named.kind, named.dataset) == ("dataset", "domain")
    for other in (
        "ventes.ossie.yaml",
        "ventes.virtuel.ossie.yaml",
        "ventes.extend.yaml",
        "ventes.yaml",
        "Ventes.domain.yaml",
        "ventes.Client.dataset.yaml",
        "ventes.client.dataset.yml",
        "README.md",
        # Saut de ligne final (ticket 8f1b381c) : `$` de `re.match` l'acceptait.
        "ventes\n.domain.yaml",
        "ventes.clients\n.dataset.yaml",
    ):
        assert parse_file_name(other) is None, other


@pytest.mark.parametrize(
    ("name", "valid"),
    [
        ("ventes\n", False),
        ("\nventes", False),
        ("ventes\r", False),
        ("", False),
        ("a" * 65, False),
        ("ventes", True),
        ("ventes-b2b", True),
        ("a1", True),
        ("a" * 64, True),
    ],
)
def test_is_valid_domain_name_forme_exacte(name: str, valid: bool) -> None:
    # Ticket 8f1b381c : le nom devient un nom de fichier, écrit dans Git.
    assert is_valid_domain_name(name) is valid


def test_dataset_ref_au_domaine_termine_par_un_saut_de_ligne_invalide() -> None:
    assert not DatasetRef("ventes\n", "clients").is_valid()
    assert DatasetRef("ventes", "clients").is_valid()


def test_slug_d_un_nom_de_dataset() -> None:
    assert dataset_slug("Client web") == "client-web"
    assert dataset_slug("Référence_Produit.v2") == "reference-produit-v2"
    assert dataset_slug("???") == ""
    # La règle de slug de l'application, sans son nom de repli : les cas partagés avec
    # l'écran (`frontend/src/slugCases.json`, `tests/test_slugs.py`), dont « Main
    # d'œuvre » → `main-d-oeuvre` (Gael, 05/12/2026).
    cases = json.loads(
        (Path(__file__).resolve().parents[2] / "frontend/src/slugCases.json").read_text("utf-8")
    )
    assert ["Main d'œuvre", "main-d-oeuvre"] in cases
    for label, slug in cases:
        assert dataset_slug(label) == slug, label


# --- Critères d'acceptation ---------------------------------------------------------


def test_critere_1_un_jeu_de_fichiers_par_dataset(tmp_path: Path) -> None:
    write_domain(tmp_path, _ventes())
    assert _names(tmp_path) == [
        "ventes.client-web.dataset.yaml",
        "ventes.client-web.extend.yaml",
        "ventes.commande.dataset.yaml",
        "ventes.commande.extend.yaml",
        "ventes.domain.yaml",
    ]
    for file, name in (
        ("ventes.client-web.dataset.yaml", "Client web"),
        ("ventes.commande.dataset.yaml", "Commande"),
    ):
        doc = _doc(tmp_path, file)
        _valid_ossie(doc)
        assert doc["version"] == "0.1.1"
        [model] = doc["semantic_model"]
        # Un seul modèle, nommé comme le domaine, ce seul dataset : ni relation, ni
        # métrique, ni description du domaine (elles sont dans `ventes.domain.yaml`).
        assert set(model) == {"name", "datasets"} and model["name"] == "ventes"
        assert [d["name"] for d in model["datasets"]] == [name]
        # Aucune donnée propre à Ossie-studio dans le document Ossie.
        text = (tmp_path / "domaines" / file).read_text(encoding="utf-8")
        for word in ("asset", "datatype", "consultable", "derived", "custom_extensions", "label"):
            assert word not in text, (file, word)


def test_critere_2_dataset_tire_d_une_classe_dans_un_vdataset(tmp_path: Path) -> None:
    article = dataset_from_asset(
        ("shop-backend", "article.schema.yaml"),
        {
            "title": "Article",
            "type": "object",
            "x-kind": "class",
            "properties": {"Numero": {"type": "string"}},
        },
        "Article",
    )
    write_domain(tmp_path, Domain(name="expedition", datasets=[article]))
    assert _names(tmp_path) == [
        "expedition.article.extend.yaml",
        "expedition.article.vdataset.yaml",
        "expedition.domain.yaml",
    ]
    doc = _doc(tmp_path, "expedition.article.vdataset.yaml")
    _valid_ossie(doc)
    assert (
        doc["semantic_model"][0]["datasets"][0]["source"] == "raw:shop-backend/article.schema.yaml"
    )
    # Ce qui sort de la norme est dans l'extension du dataset — sans sa nature, que le
    # suffixe du fichier porte seul.
    assert _doc(tmp_path, "expedition.article.extend.yaml") == {
        "version": 1,
        "derived": True,
        "asset": {"source": "shop-backend", "path": "article.schema.yaml"},
        "fields": {"Numero": {"datatype": "String", "property": "Numero"}},
    }
    again = read_domain(tmp_path, "expedition")
    assert again is not None and again.datasets == [article] and not article.consultable


def test_critere_3_domaine_sans_dataset(tmp_path: Path) -> None:
    write_domain(tmp_path, Domain(name="vide"))
    assert _names(tmp_path) == ["vide.domain.yaml"]
    assert _doc(tmp_path, "vide.domain.yaml") == {"version": 1}
    assert list_domain_names(tmp_path) == ["vide"]
    assert list_domains(tmp_path) == [Domain(name="vide")]
    assert read_domain(tmp_path, "vide") == Domain(name="vide")


def test_critere_4_le_niveau_du_domaine_est_dans_domain_yaml(tmp_path: Path) -> None:
    domain = _complet()
    write_domain(tmp_path, domain)
    head = _doc(tmp_path, "ventes.domain.yaml")
    assert list(Draft202012Validator(DOMAIN_SCHEMA).iter_errors(head)) == []
    assert (head["label"], head["description"]) == ("Ventes", "Les ventes de la boutique.")
    # Les relations et les métriques gardent les clés de la norme Ossie.
    assert head["relationships"] == [
        {
            "name": "commande_client",
            "from": "Commande",
            "to": "Client web",
            "from_columns": ["client_id"],
            "to_columns": ["id"],
        }
    ]
    assert head["metrics"] == [
        {
            "name": "nb_commandes",
            "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "COUNT(*)"}]},
            "description": "Nombre.",
        }
    ]
    assert head["metric_extensions"] == {
        "nb_commandes": {"datasets": ["Commande"], "datatype": "Integer"}
    }
    assert head["references"] == [
        {
            "name": "panier_client",
            "from": "Panier",
            "field": "client",
            "to": "Client web",
            "kind": "field",
            "cardinality": "n:1",
        }
    ]
    assert head["datasets"] == ["Client web", "Commande", "Panier"]
    # Le même modèle en mémoire qu'avant ce ticket : l'API en tire la même réponse.
    assert read_domain(tmp_path, "ventes") == domain


def test_critere_4_l_ordre_des_datasets_est_celui_d_avant(tmp_path: Path) -> None:
    """Avant ce ticket, la lecture rendait les datasets consultables (dans leur ordre),
    puis les virtuels : l'ordre que rend encore l'API."""
    domain = Domain(
        name="d",
        datasets=[
            Dataset("Zoe", "t.zoe", True, False),
            Dataset("Virtuel", "raw:s/v", False, True),
            Dataset("Alba", "t.alba", True, False),
        ],
    )
    write_domain(tmp_path, domain)
    again = read_domain(tmp_path, "d")
    assert again is not None
    assert [d.name for d in again.datasets] == ["Zoe", "Alba", "Virtuel"]
    # Une seconde écriture ne déplace rien.
    before = _bytes(tmp_path)
    write_domain(tmp_path, again)
    assert _bytes(tmp_path) == before


def test_critere_5_deux_noms_de_meme_slug(tmp_path: Path) -> None:
    domain = _ventes()
    write_domain(tmp_path, domain)
    before = _bytes(tmp_path)
    with pytest.raises(DomainError) as exc:
        save_manual_dataset(domain, DatasetInput("client-web", source="crm.autre"))
    # Le message nomme le dataset déjà présent.
    assert (exc.value.code, exc.value.detail) == ("dataset_slug_taken", "Client web")
    # À la porte d'écriture aussi (un autre appelant), même si l'un est virtuel.
    domain.datasets.append(Dataset("client-web", "raw:s/c", False, True))
    with pytest.raises(DomainError) as exc:
        write_domain(tmp_path, domain)
    assert (exc.value.code, exc.value.detail) == ("dataset_slug_taken", "Client web")
    assert _bytes(tmp_path) == before  # rien n'est écrit


def test_critere_5_renommer_vers_un_slug_pris_nomme_l_autre_dataset() -> None:
    domain = _ventes()
    with pytest.raises(DomainError) as exc:
        save_manual_dataset(domain, DatasetInput("COMMANDE", source="crm.client"), "Client web")
    assert (exc.value.code, exc.value.detail) == ("dataset_slug_taken", "Commande")
    # Changer la casse de son propre nom n'est pas un doublon.
    renamed, _impacts = save_manual_dataset(
        domain, DatasetInput("CLIENT WEB", source="crm.client"), "Client web"
    )
    assert renamed.name == "CLIENT WEB"


def test_critere_6_nom_sans_lettre_ni_chiffre(tmp_path: Path) -> None:
    domain = _ventes()
    write_domain(tmp_path, domain)
    before = _bytes(tmp_path)
    with pytest.raises(DomainError) as exc:
        save_manual_dataset(domain, DatasetInput("???", source="crm.autre"))
    assert (exc.value.code, exc.value.detail) == ("dataset_slug_empty", "???")
    domain = _ventes()
    domain.datasets.append(Dataset("???", "t.x", True, False))
    with pytest.raises(DomainError) as exc:
        write_domain(tmp_path, domain)
    assert exc.value.code == "dataset_slug_empty"
    assert _bytes(tmp_path) == before  # rien n'est écrit, aucun nom de repli


def test_critere_6_nom_d_un_autre_alphabet_l_asset_en_cause_nomme(tmp_path: Path) -> None:
    """Gael, 05/12/2026 : le refus est gardé pour un nom sans lettre latine ni chiffre ;
    pour un dataset dérivé, dont le nom vient du titre de son asset, le message dit
    quel asset."""
    key = ("app", "privet.schema.yaml")
    asset = {"title": "Привет", "type": "object", "properties": {"id": {"type": "integer"}}}
    derived = dataset_from_asset(key, asset, dataset_name(asset, key, set()))
    assert derived.name == "Привет"
    with pytest.raises(DomainError) as exc:
        write_domain(tmp_path, Domain(name="d", datasets=[derived]))
    assert (exc.value.code, exc.value.detail) == (
        "dataset_slug_empty",
        "Привет (asset app/privet.schema.yaml)",
    )
    assert not (tmp_path / "domaines").exists()
    # Avec des lettres latines que la règle de slug sait écrire, le nom passe.
    write_domain(tmp_path, Domain(name="d", datasets=[Dataset("Main d'œuvre", "t.m", True, False)]))
    assert "d.main-d-oeuvre.dataset.yaml" in _names(tmp_path)


def test_nom_long_le_slug_est_coupe_a_64_caracteres(tmp_path: Path) -> None:
    """Ticket e5f34151 : la règle de slug coupe à 64 caractères. Un nom long garde donc
    un nom de fichier court ; deux noms longs qui ne diffèrent qu'après la coupe se
    disputent les mêmes fichiers, et le second est refusé en nommant le premier."""
    long = "Référentiel des clients et des fournisseurs de la région Europe du Nord"
    slug = "referentiel-des-clients-et-des-fournisseurs-de-la-region-europe"
    assert dataset_slug(long) == slug and len(slug) == 63
    domain = Domain(name="d", datasets=[Dataset(long, "t.a", True, False)])
    write_domain(tmp_path, domain)
    assert _names(tmp_path) == ["d.domain.yaml", f"d.{slug}.dataset.yaml", f"d.{slug}.extend.yaml"]
    reread = read_domain(tmp_path, "d")
    assert reread is not None and [ds.name for ds in reread.datasets] == [long]
    before = _bytes(tmp_path)
    other = long.replace("du Nord", "du Sud")
    with pytest.raises(DomainError) as exc:
        save_manual_dataset(domain, DatasetInput(other, source="t.b"))
    assert (exc.value.code, exc.value.detail) == ("dataset_slug_taken", long)
    assert _bytes(tmp_path) == before


def test_apostrophe_typographique_dans_un_nom_de_dataset(tmp_path: Path) -> None:
    """Ticket e5f34151 : un caractère non reconnu sépare, il n'est pas supprimé —
    « Main d'œuvre » écrit avec l'apostrophe typographique (U+2019) donne
    `main-d-oeuvre` (avant : `main-doeuvre`), comme avec l'apostrophe droite. Les deux
    noms se disputent donc les mêmes fichiers."""
    typographic = "Main d\u2019œuvre"
    domain = Domain(name="ventes", datasets=[Dataset(typographic, "t.m", True, False)])
    write_domain(tmp_path, domain)
    assert "ventes.main-d-oeuvre.dataset.yaml" in _names(tmp_path)
    with pytest.raises(DomainError) as exc:
        save_manual_dataset(domain, DatasetInput("Main d'œuvre", source="t.n"))
    assert (exc.value.code, exc.value.detail) == ("dataset_slug_taken", typographic)


def test_critere_7_renommer_un_dataset_renomme_ses_fichiers(tmp_path: Path) -> None:
    domain = _complet()
    domain.metrics.append(Metric("nb_clients", "COUNT(*)", ["Client web"]))
    write_domain(tmp_path, domain)
    data = DatasetInput("Client", source="crm.client", fields=[FieldInput("id", "id")])
    _renamed, impacts = save_manual_dataset(domain, data, "Client web")
    assert sorted((i.kind, i.name, i.effect) for i in impacts) == [
        ("metric", "nb_clients", "follows"),
        ("reference", "panier_client", "follows"),
        ("relationship", "commande_client", "follows"),
    ]
    write_domain(tmp_path, domain)
    # Dans la même écriture : les nouveaux fichiers, aucun ancien.
    assert _names(tmp_path) == [
        "ventes.client.dataset.yaml",
        "ventes.client.extend.yaml",
        "ventes.commande.dataset.yaml",
        "ventes.commande.extend.yaml",
        "ventes.domain.yaml",
        "ventes.panier.extend.yaml",
        "ventes.panier.vdataset.yaml",
    ]
    head = _doc(tmp_path, "ventes.domain.yaml")
    assert head["datasets"] == ["Client", "Commande", "Panier"]
    assert head["relationships"][0]["to"] == "Client"
    assert head["references"][0]["to"] == "Client"
    assert head["metric_extensions"]["nb_clients"] == {"datasets": ["Client"]}
    again = read_domain(tmp_path, "ventes")
    assert again is not None and again.warnings == []
    assert [d.name for d in again.datasets] == ["Client", "Commande", "Panier"]


def test_critere_8_dataset_et_vdataset_de_meme_nom(tmp_path: Path) -> None:
    write_domain(tmp_path, _ventes())
    virtual = _doc(tmp_path, "ventes.commande.dataset.yaml")
    _put(tmp_path, "ventes.commande.vdataset.yaml", virtual)
    with pytest.raises(DomainError) as exc:
        read_domain(tmp_path, "ventes")
    assert exc.value.code == "dataset_file_duplicate"
    assert exc.value.detail == "ventes.commande.dataset.yaml, ventes.commande.vdataset.yaml"
    # Le domaine reste listé, avec le motif (l'écran et la publication le montrent).
    [listed] = list_domains(tmp_path)
    assert listed.warnings == [
        "dataset_file_duplicate:ventes.commande.dataset.yaml, ventes.commande.vdataset.yaml"
    ]


def test_critere_9_retirer_un_dataset(tmp_path: Path) -> None:
    domain = _complet()
    domain.metrics.append(Metric("nb_clients", "COUNT(*)", ["Client web"]))
    write_domain(tmp_path, domain)
    assert remove_dataset(domain, "Client web")
    write_domain(tmp_path, domain)
    assert _names(tmp_path) == [
        "ventes.commande.dataset.yaml",
        "ventes.commande.extend.yaml",
        "ventes.domain.yaml",
        "ventes.panier.extend.yaml",
        "ventes.panier.vdataset.yaml",
    ]
    head = _doc(tmp_path, "ventes.domain.yaml")
    # La relation, la référence et la métrique qui le touchaient sont parties.
    assert "relationships" not in head and "references" not in head
    assert [m["name"] for m in head["metrics"]] == ["nb_commandes"]
    assert set(head["metric_extensions"]) == {"nb_commandes"}
    assert head["datasets"] == ["Commande", "Panier"]
    again = read_domain(tmp_path, "ventes")
    assert again is not None and again.warnings == []


def test_critere_10_supprimer_un_domaine_ne_touche_pas_son_voisin(tmp_path: Path) -> None:
    write_domain(tmp_path, _complet())
    voisin = Domain(name="ventes-b2b", datasets=[Dataset("Client web", "b2b.client", True, False)])
    write_domain(tmp_path, voisin)
    # Mises en page de diagrammes (ticket 05744921) : elles partent avec le domaine.
    for layout in ("ventes.class.yaml", "ventes.client-web.class.yaml", "ventes-b2b.class.yaml"):
        _put(tmp_path, layout, {"version": 1})
    kept = {n: b for n, b in _bytes(tmp_path).items() if n.startswith("ventes-b2b.")}
    assert len(kept) == 4
    assert delete_domain(tmp_path, "ventes")
    assert _bytes(tmp_path) == kept
    assert list_domain_names(tmp_path) == ["ventes-b2b"]
    assert not delete_domain(tmp_path, "ventes")  # il n'existe plus


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout


def test_critere_11_ecriture_deterministe_et_locale(tmp_path: Path) -> None:
    domain = _complet()
    write_domain(tmp_path, domain)
    first = _bytes(tmp_path)
    other = tmp_path / "ailleurs"
    write_domain(other, _complet())
    assert _bytes(other) == first  # deux écritures identiques → mêmes octets
    write_domain(tmp_path, domain)
    assert _bytes(tmp_path) == first
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "domaines")
    _git(tmp_path, "commit", "-q", "-m", "domaine")

    # Modifier un seul dataset (description, type d'un champ) : seuls ses fichiers.
    again = read_domain(tmp_path, "ventes")
    assert again is not None
    commande = again.dataset("Commande")
    assert commande is not None
    commande.description = "Une commande d'un client."
    commande.fields[0].datatype = "Integer"
    write_domain(tmp_path, again)
    changed = _git(tmp_path, "diff", "--name-only").split()
    assert changed == [
        "domaines/ventes.commande.dataset.yaml",
        "domaines/ventes.commande.extend.yaml",
    ]
    # Aller-retour : seules les lignes changées bougent (la description s'ajoute en
    # tête du dataset, le tiret de liste passe de `fields` à elle).
    stat = _git(tmp_path, "diff", "--numstat", "--", "domaines/ventes.commande.dataset.yaml")
    assert stat.split()[:2] == ["2", "1"]
    # Changer le libellé du domaine ne touche aucun fichier de dataset.
    _git(tmp_path, "commit", "-q", "-am", "commande")
    again.label = "Ventes en ligne"
    write_domain(tmp_path, again)
    assert _git(tmp_path, "diff", "--name-only").split() == ["domaines/ventes.domain.yaml"]


def _two_datasets(doc: dict[str, Any]) -> None:
    model = doc["semantic_model"][0]
    model["datasets"].append({"name": "Autre", "source": "crm.autre"})


def _a_relation(doc: dict[str, Any]) -> None:
    doc["semantic_model"][0]["relationships"] = [
        {"name": "r", "from": "Commande", "to": "Commande", "from_columns": ["id"],
         "to_columns": ["id"]}
    ]  # fmt: skip


def _a_metric(doc: dict[str, Any]) -> None:
    doc["semantic_model"][0]["metrics"] = [
        {"name": "m", "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "1"}]}}
    ]


def _no_source(doc: dict[str, Any]) -> None:
    del doc["semantic_model"][0]["datasets"][0]["source"]


def _two_models(doc: dict[str, Any]) -> None:
    doc["semantic_model"].append(
        {"name": "ventes", "datasets": [{"name": "Autre", "source": "crm.autre"}]}
    )


def _other_model_name(doc: dict[str, Any]) -> None:
    doc["semantic_model"][0]["name"] = "achats"


def _other_dataset_name(doc: dict[str, Any]) -> None:
    doc["semantic_model"][0]["datasets"][0]["name"] = "Facture"


@pytest.mark.parametrize(
    ("alter", "code", "said"),
    [
        (_no_source, "ossie_invalid", "source"),
        (_two_datasets, "dataset_document_datasets", "2"),
        (_a_relation, "dataset_document_links", "relationships"),
        (_a_metric, "dataset_document_links", "metrics"),
        (_two_models, "dataset_document_models", "2"),
        (_other_model_name, "dataset_document_model_name", "achats"),
        (_other_dataset_name, "dataset_document_file_name", "Facture"),
    ],
)
def test_critere_12_fichier_de_dataset_refuse_a_la_lecture(
    tmp_path: Path, alter: Any, code: str, said: str
) -> None:
    write_domain(tmp_path, _ventes())
    doc = _doc(tmp_path, "ventes.commande.dataset.yaml")
    alter(doc)
    _put(tmp_path, "ventes.commande.dataset.yaml", doc)
    with pytest.raises(DomainError) as exc:
        read_domain(tmp_path, "ventes")
    # La règle en cause (le code), le fichier et ce qui ne va pas (le détail).
    assert exc.value.code == code
    assert exc.value.detail.startswith("ventes.commande.dataset.yaml : ")
    assert said in exc.value.detail


def test_critere_12_extension_et_domain_yaml_invalides(tmp_path: Path) -> None:
    write_domain(tmp_path, _ventes())
    _put(tmp_path, "ventes.commande.extend.yaml", {"version": 1, "derived": False, "x": 1})
    with pytest.raises(DomainError) as exc:
        read_domain(tmp_path, "ventes")
    assert exc.value.code == "extend_invalid"
    assert exc.value.detail.startswith("ventes.commande.extend.yaml : ")
    # La nature du dataset ne se répète pas dans son extension.
    assert "consultable" not in EXTEND_SCHEMA["properties"]
    write_domain(tmp_path, _ventes())
    _put(tmp_path, "ventes.domain.yaml", {"version": 1, "datasets": "Commande"})
    with pytest.raises(DomainError) as exc:
        read_domain(tmp_path, "ventes")
    assert exc.value.code == "domain_document_invalid"
    assert exc.value.detail.startswith("ventes.domain.yaml : datasets")


def test_critere_13_extension_sans_dataset_signalee(tmp_path: Path) -> None:
    write_domain(tmp_path, _ventes())
    _put(tmp_path, "ventes.fantome.extend.yaml", {"version": 1, "derived": True})
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None
    assert domain.warnings == ["extend_orphan_dataset:ventes.fantome.extend.yaml"]
    assert [d.name for d in domain.datasets] == ["Client web", "Commande"]
    # Comme une entrée orpheline d'avant : elle part à l'écriture suivante.
    write_domain(tmp_path, domain)
    assert "ventes.fantome.extend.yaml" not in _names(tmp_path)


def test_critere_13_entrees_orphelines_du_domain_yaml(tmp_path: Path) -> None:
    write_domain(tmp_path, _complet())
    head = _doc(tmp_path, "ventes.domain.yaml")
    head["metric_extensions"]["fantome"] = {"datatype": "Integer"}
    head["references"].append(
        {"name": "vers_rien", "from": "Panier", "field": "client", "to": "Absent", "kind": "field"}
    )
    head["datasets"].append("Absent")  # un nom sans fichier : ignoré
    _put(tmp_path, "ventes.domain.yaml", head)
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None
    assert domain.warnings == ["extend_orphan_metric:fantome", "extend_orphan_reference:vers_rien"]
    assert [r.name for r in domain.references] == ["panier_client"]


def test_critere_14_anciens_fichiers_ignores(tmp_path: Path) -> None:
    old = {
        "ventes.ossie.yaml": {"version": "0.1.1", "semantic_model": 3},  # même invalide
        "ventes.virtuel.ossie.yaml": {"version": "0.1.1", "semantic_model": []},
        "ventes.extend.yaml": {"version": 1, "name": "ventes", "datasets": {"A": {}}},
    }
    for name, doc in old.items():
        _put(tmp_path, name, doc)
    before = _bytes(tmp_path)
    # Pas d'erreur, aucun domaine listé à partir d'eux.
    assert list_domain_names(tmp_path) == [] and list_domains(tmp_path) == []
    assert read_domain(tmp_path, "ventes") is None
    assert not delete_domain(tmp_path, "ventes")
    # Un domaine du même nom, écrit depuis : ils ne sont ni lus, ni touchés.
    write_domain(tmp_path, _ventes())
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None and domain.warnings == []
    assert [d.name for d in domain.datasets] == ["Client web", "Commande"]
    assert {n: b for n, b in _bytes(tmp_path).items() if n in old} == before
    assert delete_domain(tmp_path, "ventes")
    assert _bytes(tmp_path) == before


def test_critere_17_relation_entre_consultable_et_virtuel_refusee(tmp_path: Path) -> None:
    domain = _complet()
    domain.relationships.append(Relationship("r", "Commande", "Panier", ["id"], ["client"]))
    with pytest.raises(DomainError) as exc:
        write_domain(tmp_path, domain)
    assert (exc.value.code, exc.value.detail) == ("relationship_cross_document", "r")
    assert not (tmp_path / "domaines").exists()


# --- Autour des critères --------------------------------------------------------------


def test_mises_en_page_ni_domaines_ni_datasets(tmp_path: Path) -> None:
    """Hors de ce ticket (05744921), mais ce ticket ne doit pas les prendre pour des
    datasets : un `.class.yaml` seul ne fait pas un domaine, et n'en change aucun."""
    _put(tmp_path, "achats.class.yaml", {"version": 1})
    _put(tmp_path, "achats.facture.class.yaml", {"version": 1})
    assert list_domain_names(tmp_path) == [] and read_domain(tmp_path, "achats") is None
    write_domain(tmp_path, _ventes())
    _put(tmp_path, "ventes.class.yaml", {"version": 1})
    _put(tmp_path, "ventes.commande.class.yaml", {"version": 1})
    assert read_domain(tmp_path, "ventes") == _ventes()


def test_changer_de_nature_deplace_le_fichier(tmp_path: Path) -> None:
    domain = Domain(name="d", datasets=[Dataset("Article", "t.article", True, False)])
    write_domain(tmp_path, domain)
    assert "d.article.dataset.yaml" in _names(tmp_path)
    domain.datasets[0].consultable = False
    domain.datasets[0].source = "manuel:d/Article"
    write_domain(tmp_path, domain)
    assert _names(tmp_path) == ["d.article.extend.yaml", "d.article.vdataset.yaml", "d.domain.yaml"]
    again = read_domain(tmp_path, "d")
    assert again is not None and again.datasets[0].consultable is False


def test_dataset_pose_a_la_main_sans_extension(tmp_path: Path) -> None:
    """Un `.dataset.yaml` valide posé à la main : un dataset manuel, rangé après ceux
    que `<domaine>.domain.yaml` ordonne."""
    write_domain(tmp_path, _ventes())
    _put(
        tmp_path,
        "ventes.article.dataset.yaml",
        {
            "version": "0.1.1",
            "semantic_model": [
                {"name": "ventes", "datasets": [{"name": "Article", "source": "crm.article"}]}
            ],
        },
    )
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None and domain.warnings == []
    assert [d.name for d in domain.datasets] == ["Client web", "Commande", "Article"]
    article = domain.dataset("Article")
    assert article is not None and (article.consultable, article.derived) == (True, False)


def test_nom_d_un_dataset_derive_unique_par_son_slug() -> None:
    """Deux assets dont les titres ne diffèrent que par la casse : le second est
    suffixé par sa source, comme deux titres identiques."""
    asset = {"title": "commande", "type": "object"}
    assert dataset_name(asset, ("erp", "c.schema.yaml"), {"Commande"}) == "commande_erp"
    assert dataset_name(asset, ("erp", "c.schema.yaml"), {"Client"}) == "commande"
    assert (
        dataset_name(asset, ("erp", "c.schema.yaml"), {"Commande", "commande_erp"})
        == "commande_erp_2"
    )


def test_nom_d_un_dataset_derive_au_titre_long() -> None:
    """Ticket e5f34151 : le slug est coupé à 64 caractères. Un suffixe ajouté après un
    titre plus long tomberait hors du slug et ne départagerait rien : le titre est
    raccourci pour que le suffixe y reste."""
    title = "Referentiel des clients et des fournisseurs de la region Europe du Nord"
    asset = {"title": title, "type": "object"}
    key = ("erp", "r.schema.yaml")
    assert dataset_name(asset, key, set()) == title
    second = dataset_name(asset, key, {title})
    assert second == "Referentiel des clients et des fournisseurs de la region Eur_erp"
    assert dataset_slug(second).endswith("-erp") and dataset_slug(second) != dataset_slug(title)
    third = dataset_name(asset, key, {title, second})
    assert dataset_slug(third).endswith("-erp-2")
    assert len({dataset_slug(name) for name in (title, second, third)}) == 3
    # Une source dont le nom remplit à lui seul le slug : plus rien ne départage, le
    # refus nomme le dataset déjà présent (et la recherche s'arrête).
    wide = ("s" * 64, "r.schema.yaml")
    taken = {title, "s" * 64}
    with pytest.raises(DomainError) as exc:
        dataset_name(asset, wide, taken)
    assert (exc.value.code, exc.value.detail) == ("dataset_slug_taken", "s" * 64)


def test_document_ossie_complet_toujours_assemble() -> None:
    """À garder pour le ticket 02705240 (document Ossie complet servi à la demande) :
    `_ossie_document` assemble les datasets d'une nature, leurs relations et leurs
    métriques, en un document valide ; il n'est plus écrit dans `domaines/`."""
    domain = _complet()
    consultable = _ossie_document(domain, True)
    assert consultable is not None
    _valid_ossie(consultable)
    [model] = consultable["semantic_model"]
    assert (model["name"], model["description"]) == ("ventes", "Les ventes de la boutique.")
    assert [d["name"] for d in model["datasets"]] == ["Client web", "Commande"]
    # Relations et métriques : les objets mêmes de `ventes.domain.yaml`, sans
    # transformation.
    head = domain_documents(domain)["ventes.domain.yaml"]
    assert model["relationships"] == head["relationships"]
    assert model["metrics"] == head["metrics"]
    virtual = _ossie_document(domain, False)
    assert virtual is not None
    _valid_ossie(virtual)
    assert [d["name"] for d in virtual["semantic_model"][0]["datasets"]] == ["Panier"]
    assert "metrics" not in virtual["semantic_model"][0]
    assert _ossie_document(Domain(name="vide"), True) is None


# --- Liens symboliques du dépôt (ticket 15e80eea) ---------------------------------------------

_POSITIONS = "version: 1\npositions:\n  Client web: {x: 111, y: 222}\n"


def _ventes_files() -> dict[str, str]:
    return {f"domaines/{name}": text for name, text in render_domain(_ventes()).items()}


def test_fichiers_d_un_domaine_derriere_un_lien_jamais_lus(tmp_path: Path) -> None:
    tree = linked_tree(
        tmp_path,
        _ventes_files(),
        {
            "domaines/secret.domain.yaml": "{secret}",
            "domaines/casse.domain.yaml": "nulle-part.yaml",
            "domaines/copie.domain.yaml": "ventes.domain.yaml",
            "domaines/ventes.fantome.dataset.yaml": "{secret}",
            "domaines/ventes.class.yaml": "{outside}/positions.yaml",
        },
        outside_files={"positions.yaml": _POSITIONS},
    )
    root = tree.root
    assert list_domain_names(root) == ["ventes"]
    for linked in ("secret", "casse", "copie"):
        assert read_domain(root, linked) is None
    domain = read_domain(root, "ventes")
    assert domain is not None
    assert [d.name for d in domain.datasets] == ["Client web", "Commande"]
    # La mise en page liée n'est pas lue : sans garde, elle rend la position 111, 222.
    layout = read_layout(root, domain)
    assert (layout.positions, layout.ignored) == ({}, [])
    assert [d.name for d in list_domains(root)] == ["ventes"]


def test_dossier_domaines_derriere_un_lien_vide_et_jamais_ecrit(tmp_path: Path) -> None:
    outside = {name.removeprefix("domaines/"): text for name, text in _ventes_files().items()}
    outside["ventes.class.yaml"] = _POSITIONS
    tree = linked_tree(
        tmp_path, {"README.txt": "x\n"}, {"domaines": "{outside}"}, outside_files=outside
    )
    root = tree.root
    assert (root / "domaines/ventes.domain.yaml").is_file()  # sans garde : lu
    assert list_domain_names(root) == []
    assert read_domain(root, "ventes") is None
    assert read_layout(root, _ventes()).positions == {}
    for attempt in (
        lambda: write_domain(root, _ventes()),
        lambda: write_layout(root, _ventes(), {"Client web": {"x": 1, "y": 2}}),
    ):
        with pytest.raises(DomainError) as exc:
            attempt()
        assert exc.value.code == "draft_path_invalid"
    assert delete_domain(root, "ventes") is False
    assert tree.intact()


def test_ecriture_d_un_domaine_sur_un_fichier_lie_refusee(tmp_path: Path) -> None:
    tree = linked_tree(
        tmp_path,
        {"domaines/autre.domain.yaml": render_domain(Domain(name="autre"))["autre.domain.yaml"]},
        {
            "domaines/ventes.domain.yaml": "{secret}",
            "domaines/autre.class.yaml": "{outside}/neuf.yaml",
        },
    )
    root = tree.root
    with pytest.raises(DomainError) as exc:
        write_domain(root, _ventes())
    assert exc.value.code == "draft_path_invalid"
    # Rien d'écrit avant le refus : aucun fichier du domaine n'est apparu.
    assert sorted(p.name for p in (root / "domaines").iterdir() if not p.is_symlink()) == [
        "autre.domain.yaml"
    ]
    with pytest.raises(DomainError) as exc:
        write_layout(root, Domain(name="autre", datasets=[Dataset("A", "a", True, False)]),
                     {"A": {"x": 1, "y": 2}})  # fmt: skip
    assert exc.value.code == "draft_path_invalid"
    assert tree.intact()
