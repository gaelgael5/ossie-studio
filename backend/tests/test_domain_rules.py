"""Règle de publication des domaines (ticket 661efd1c) : assets référencés absents
signalés en avertissement (choix « seulement le dire », bug 206d434c), domaine
illisible en erreur ; fichiers illisibles hors sources lus par `parseable`.

Depuis le ticket 8962ed8d (un jeu de fichiers par dataset), chaque constat est rangé
sur `<domaine>.domain.yaml` et son empreinte couvre tous les fichiers du domaine."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.domains.documents import AssetRef, Dataset, Domain, DomainField, write_domain
from ossie_studio.domains.rules import DomainRule
from ossie_studio.drafts.validation import LoggedFinding, blocking, run_rules
from ossie_studio.parsers.conventions import dump_schema, load_schema


def _dataset(name: str) -> Dataset:
    return Dataset(
        name.title(),
        f"raw:articles/{name}",
        False,
        True,
        asset=AssetRef("articles", f"{name}.schema.yaml"),
        fields=[DomainField("id", "id")],
    )


def _present(root: Path, name: str) -> Path:
    """Un asset retenu avec son objet raw (sans raw, il serait orphelin : ticket
    108a4a81)."""
    for folder in ("assets", "raw"):
        (root / f"sources/articles/{folder}").mkdir(parents=True, exist_ok=True)
        (root / f"sources/articles/{folder}/{name}.schema.yaml").write_text(f"title: {name}\n")
    return root / f"sources/articles/assets/{name}.schema.yaml"


def _domain(root: Path) -> None:
    write_domain(
        root,
        Domain(
            name="shop",
            label="Vente à l'article",
            datasets=[_dataset("paniers"), _dataset("produit")],
        ),
    )


def test_assets_absents_un_avertissement_qui_les_nomme(tmp_path: Path) -> None:
    _domain(tmp_path)
    _present(tmp_path, "produit")
    [finding] = DomainRule().check(tmp_path)
    assert (finding.level, finding.path, finding.message_code) == (
        "warning",
        "domaines/shop.domain.yaml",
        "domain_assets_missing",
    )
    assert finding.args == {
        "domain": "Vente à l'article",
        "count": "1",
        "assets": "articles/paniers.schema.yaml",
    }
    # Avertissement : informe, ne bloque jamais la publication (ticket d7139b17).
    assert blocking([LoggedFinding(finding)]) == []


def test_acceptation_retombe_si_un_autre_asset_disparait(tmp_path: Path) -> None:
    _domain(tmp_path)
    produit = _present(tmp_path, "produit")
    [before] = DomainRule().check(tmp_path)
    produit.unlink()
    [after] = DomainRule().check(tmp_path)
    assert before.key == after.key and before.fingerprint != after.fingerprint
    assert after.args["count"] == "2"


def test_tous_les_assets_presents_rien(tmp_path: Path) -> None:
    _domain(tmp_path)
    for name in ("paniers", "produit"):
        _present(tmp_path, name)
    assert DomainRule().check(tmp_path) == []


def test_domaine_illisible_erreur_bloquante(tmp_path: Path) -> None:
    _domain(tmp_path)
    (tmp_path / "domaines/shop.paniers.extend.yaml").write_text("fields: [pas un objet\n")
    findings = run_rules(tmp_path, [DomainRule()])
    assert [(f.level, f.message_code) for f in findings] == [("error", "domain_unreadable")]
    assert len(blocking([LoggedFinding(f) for f in findings])) == 1


def _present_all(root: Path) -> None:
    _domain(root)
    for name in ("paniers", "produit"):
        _present(root, name)


def test_fichier_de_dataset_refuse_la_regle_et_le_fichier_nommes(tmp_path: Path) -> None:
    """Ticket 8962ed8d, critères 8 et 12 : la publication dit quelle règle et quel
    fichier, et bloque."""
    _present_all(tmp_path)
    base = tmp_path / "domaines"
    virtual = (base / "shop.produit.vdataset.yaml").read_text(encoding="utf-8")
    (base / "shop.produit.dataset.yaml").write_text(virtual, encoding="utf-8")
    [finding] = DomainRule().check(tmp_path)
    assert (finding.level, finding.path, finding.message_code) == (
        "error",
        "domaines/shop.domain.yaml",
        "domain_unreadable",
    )
    assert finding.args == {
        "domain": "shop",
        "code": "dataset_file_duplicate",
        "detail": "shop.produit.dataset.yaml, shop.produit.vdataset.yaml",
    }
    (base / "shop.produit.dataset.yaml").unlink()
    # Deux datasets dans un fichier de dataset.
    doc = load_schema(virtual)
    doc["semantic_model"][0]["datasets"].append({"name": "Autre", "source": "raw:articles/autre"})
    (base / "shop.produit.vdataset.yaml").write_text(dump_schema(doc), encoding="utf-8")
    [finding] = DomainRule().check(tmp_path)
    assert finding.message_code == "domain_unreadable"
    assert finding.args["code"] == "dataset_document_datasets"
    assert finding.args["detail"].startswith("shop.produit.vdataset.yaml : ")


def test_extension_sans_dataset_avertit_sans_bloquer(tmp_path: Path) -> None:
    """Ticket 8962ed8d, critère 13."""
    _present_all(tmp_path)
    (tmp_path / "domaines/shop.fantome.extend.yaml").write_text("version: 1\nderived: true\n")
    [finding] = DomainRule().check(tmp_path)
    assert (finding.level, finding.path, finding.message_code) == (
        "warning",
        "domaines/shop.domain.yaml",
        "domain_extend_orphans",
    )
    assert finding.args == {"domain": "shop", "names": "shop.fantome.extend.yaml"}
    assert blocking([LoggedFinding(finding)]) == []


def test_empreinte_suit_tous_les_fichiers_du_domaine_sauf_la_mise_en_page(tmp_path: Path) -> None:
    """Une acceptation retombe quand un fichier de dataset change, pas quand une boîte
    de diagramme bouge (`.class.yaml`, ticket 05744921)."""
    _domain(tmp_path)
    _present(tmp_path, "produit")
    [before] = DomainRule().check(tmp_path)
    base = tmp_path / "domaines"
    (base / "shop.class.yaml").write_text("version: 1\n")
    (base / "shop.produit.class.yaml").write_text("version: 1\n")
    [same] = DomainRule().check(tmp_path)
    assert same.fingerprint == before.fingerprint
    produit = base / "shop.produit.vdataset.yaml"
    doc = load_schema(produit.read_text(encoding="utf-8"))
    doc["semantic_model"][0]["datasets"][0]["description"] = "Un produit"
    produit.write_text(dump_schema(doc), encoding="utf-8")
    [after] = DomainRule().check(tmp_path)
    assert after.key == before.key and after.fingerprint != before.fingerprint


def test_anciens_fichiers_sans_constat_de_domaine(tmp_path: Path) -> None:
    """Ticket 8962ed8d, critère 14 : aucun domaine n'est lu à partir d'eux."""
    base = tmp_path / "domaines"
    base.mkdir()
    (base / "ventes.ossie.yaml").write_text("version: '0.1.1'\nsemantic_model: 3\n")
    (base / "ventes.virtuel.ossie.yaml").write_text("version: '0.1.1'\nsemantic_model: []\n")
    (base / "ventes.extend.yaml").write_text("version: 1\nname: ventes\n")
    assert DomainRule().check(tmp_path) == []


def test_parseable_lit_cartographie_referentiels_domaines(tmp_path: Path) -> None:
    for rel in (
        "cartographie/objets/t/a.yaml",
        "referentiels/r/valeurs.json",
        "domaines/x.domain.yaml",
    ):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("{cassé: [")
    parseable = [f.path for f in run_rules(tmp_path) if f.rule == "parseable"]
    assert sorted(parseable) == [
        "cartographie/objets/t/a.yaml",
        "domaines/x.domain.yaml",
        "referentiels/r/valeurs.json",
    ]


def test_asset_hors_du_dossier_des_assets_compte_comme_absent(tmp_path: Path) -> None:
    # Ticket df6793fa : la règle ne teste l'existence d'aucun fichier hors de
    # `sources/<source>/assets/` ; un chemin invalide est un asset absent.
    outside = tmp_path / "secret.schema.yaml"
    outside.write_text("title: secret\n")
    _present(tmp_path, "produit")
    (tmp_path / "sources/articles/assets/sub").mkdir()
    (tmp_path / "sources/articles/assets/sub/produit.schema.yaml").write_text("title: produit\n")
    (tmp_path / "sources/articles/assets/lien.schema.yaml").symlink_to(outside)
    paths = [
        "../../../secret.schema.yaml",
        str(outside),
        "sub/produit.schema.yaml",
        "lien.schema.yaml",
    ]
    datasets = [_dataset("produit")]
    for i, path in enumerate(paths):
        ds = _dataset(f"d{i}")
        ds.asset = AssetRef("articles", path)
        datasets.append(ds)
    write_domain(tmp_path, Domain(name="shop", label="Shop", datasets=datasets))
    [finding] = DomainRule().check(tmp_path)
    assert finding.message_code == "domain_assets_missing"
    assert finding.args["count"] == str(len(paths))
