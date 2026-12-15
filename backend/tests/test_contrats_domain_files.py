"""Fichiers de domaine de l'espace Contrats (Gael, 07/12/2026) : `contrats/<domaine>.yaml`
ne se confond jamais avec les fichiers d'un contrat, même de clé `DOMAIN` ou `YAML`."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.contrats.domains import (
    domain_label,
    is_domain_file,
    list_domains,
    resolve_create_domain,
)
from ossie_studio.contrats.format import (
    Contract,
    ContractError,
    contract_files,
    contract_manifests,
    read_contracts,
    save_contract,
    split_contract_file,
)


def _contract(root: Path, key: str, domain: str) -> Contract:
    contract = Contract(key=key, name=key, format="openapi", domain=domain)
    assert save_contract(root, contract, create=True) == []
    return contract


def test_un_fichier_de_domaine_n_est_pas_un_fichier_de_contrat(tmp_path: Path) -> None:
    resolve_create_domain(tmp_path, "Ventes")
    _contract(tmp_path, "DOMAIN", "ventes")
    _contract(tmp_path, "YAML", "ventes")
    assert is_domain_file("contrats/ventes.yaml")
    assert not is_domain_file("contrats/ventes.domain.contrat.yaml")
    assert split_contract_file("contrats/ventes.yaml") is None
    assert contract_files(tmp_path, "ventes", "DOMAIN") == ["contrats/ventes.domain.contrat.yaml"]
    assert contract_files(tmp_path, "ventes", "YAML") == ["contrats/ventes.yaml.contrat.yaml"]
    assert contract_manifests(tmp_path) == [
        "contrats/ventes.domain.contrat.yaml",
        "contrats/ventes.yaml.contrat.yaml",
    ]
    read = read_contracts(tmp_path)
    assert [c.key for c in read.contracts] == ["DOMAIN", "YAML"] and read.problems == []


def test_liste_union_des_fichiers_et_des_contrats(tmp_path: Path) -> None:
    resolve_create_domain(tmp_path, "Paiement client")
    _contract(tmp_path, "CTR-A", "catalogue")
    domains = list_domains(tmp_path, read_contracts(tmp_path).contracts)
    assert [(d.slug, d.label, d.contracts) for d in domains] == [
        ("catalogue", "catalogue", 1),
        ("paiement-client", "Paiement client", 0),
    ]
    assert domain_label(tmp_path, "paiement-client") == "Paiement client"
    assert domain_label(tmp_path, "catalogue") == "catalogue"


def test_libelle_illisible_rend_le_slug(tmp_path: Path) -> None:
    (tmp_path / "contrats").mkdir()
    (tmp_path / "contrats" / "rh.yaml").write_text("libelle: [", encoding="utf-8")
    assert [(d.slug, d.label) for d in list_domains(tmp_path, [])] == [("rh", "rh")]


@pytest.mark.parametrize(
    ("label", "code"), [("", "contract_domain_invalid"), ("Ventes", "contract_domain_taken")]
)
def test_creation_refusee(tmp_path: Path, label: str, code: str) -> None:
    resolve_create_domain(tmp_path, "Ventes")
    with pytest.raises(ContractError) as exc:
        resolve_create_domain(tmp_path, label)
    assert exc.value.code == code


def test_liens_du_fichier_de_domaine(tmp_path: Path) -> None:
    """Liens rangés sous `liens` ; un lien mal formé à la main est ignoré à la lecture,
    les autres restent ; un domaine utilisé par un contrat sans fichier en reçoit un."""
    from ossie_studio.contrats.domains import read_domain, save_domain_links

    resolve_create_domain(tmp_path, "Ventes")
    save_domain_links(tmp_path, "ventes", [("Portail", "https://dev.example.com")])
    text = (tmp_path / "contrats/ventes.yaml").read_text(encoding="utf-8")
    assert "liens:" in text and "https://dev.example.com" in text
    (tmp_path / "contrats/ventes.yaml").write_text(
        "libelle: Ventes\nliens:\n- libelle: Bon\n  url: https://ok.example.com\n"
        "- libelle: Mauvais\n  url: javascript:alert(1)\n- 12\n",
        encoding="utf-8",
    )
    assert [lk.url for lk in read_domain(tmp_path, "ventes").links] == ["https://ok.example.com"]
    _contract(tmp_path, "CTR-B", "catalogue")
    saved = save_domain_links(tmp_path, "catalogue", [("", "https://catalogue.example.com")])
    assert (saved.label, saved.links[0].label) == ("catalogue", "https://catalogue.example.com")
    assert (tmp_path / "contrats/catalogue.yaml").is_file()
    # La liste vide retire les liens (ticket 799adf87, critère 3).
    assert save_domain_links(tmp_path, "catalogue", []).links == ()


@pytest.mark.parametrize(
    "slug",
    [
        "ventes.api.contrat",
        "ventes.api.v1.version",
        "Ventes",
        "",
        "---",
        "a" * 65,
        "ventés",
        "ventes\n",
    ],
)
def test_liens_d_un_slug_qui_n_est_pas_un_domaine_refuses_rien_ecrit(
    tmp_path: Path, slug: str
) -> None:
    """Ticket 799adf87 : le slug d'un domaine n'a pas de point ; sinon il nommerait le
    manifeste ou la version d'un contrat, que l'écriture des liens écraserait."""
    from ossie_studio.contrats.domains import save_domain_links

    _contract(tmp_path, "API", "ventes")
    (tmp_path / "contrats/ventes.api.v1.version.yaml").write_text("openapi: 3.1.0\n")
    # Le fichier que viserait chaque slug existe : seule la validation du slug l'écarte.
    for name in {f"{slug}.yaml", "Ventes.yaml", f"{'a' * 65}.yaml"}:
        if "/" not in name and "\n" not in name:
            (tmp_path / "contrats" / name).write_text("libelle: x\n")
    before = {f.name: f.read_bytes() for f in (tmp_path / "contrats").iterdir()}
    with pytest.raises(ContractError) as caught:
        save_domain_links(tmp_path, slug, [("Portail", "https://dev.example.com")])
    assert caught.value.code == "contract_domain_not_found"
    assert {f.name: f.read_bytes() for f in (tmp_path / "contrats").iterdir()} == before


# --- suppression d'un domaine vide (Gael, 15/12/2026) --------------------------------------


def test_domaine_vide_supprime_avec_ses_liens(tmp_path: Path) -> None:
    from ossie_studio.contrats.domains import delete_empty_domain, save_domain_links

    resolve_create_domain(tmp_path, "Librairie")
    resolve_create_domain(tmp_path, "Paiement client")
    save_domain_links(tmp_path, "librairie", [("Portail", "https://dev.example.com")])
    delete_empty_domain(tmp_path, "librairie")
    assert not (tmp_path / "contrats/librairie.yaml").exists()
    assert [d.slug for d in list_domains(tmp_path, [])] == ["paiement-client"]


def test_domaine_qui_range_un_contrat_refuse_rien_supprime(tmp_path: Path) -> None:
    """Le fichier du domaine reste tant qu'un contrat y est rangé, même un contrat dont
    le manifeste est illisible : il compte comme rangé."""
    from ossie_studio.contrats.domains import delete_empty_domain

    resolve_create_domain(tmp_path, "Librairie")
    _contract(tmp_path, "CTR-LIVRES", "librairie")
    (tmp_path / "contrats/catalogue.api.contrat.yaml").write_text("cle: [", encoding="utf-8")
    (tmp_path / "contrats/catalogue.yaml").write_text("libelle: Catalogue\n", encoding="utf-8")
    before = {f.name: f.read_bytes() for f in (tmp_path / "contrats").iterdir()}
    for slug in ("librairie", "catalogue"):
        with pytest.raises(ContractError) as caught:
            delete_empty_domain(tmp_path, slug)
        assert (caught.value.code, caught.value.detail) == ("contract_domain_not_empty", slug)
    assert {f.name: f.read_bytes() for f in (tmp_path / "contrats").iterdir()} == before


@pytest.mark.parametrize(
    "slug", ["inconnu", "librairie.ctr-livres.contrat", "Librairie", "", "../librairie"]
)
def test_slug_inconnu_ou_invalide_refuse_rien_supprime(tmp_path: Path, slug: str) -> None:
    """Un slug qui nommerait le manifeste d'un contrat (avec des points) ou un domaine
    sans fichier est refusé : aucun fichier ne disparaît."""
    from ossie_studio.contrats.domains import delete_empty_domain

    resolve_create_domain(tmp_path, "Librairie")
    _contract(tmp_path, "CTR-LIVRES", "librairie")
    (tmp_path / "contrats/librairie.yaml").unlink()
    resolve_create_domain(tmp_path, "Papeterie")
    before = {f.name: f.read_bytes() for f in (tmp_path / "contrats").iterdir()}
    with pytest.raises(ContractError) as caught:
        delete_empty_domain(tmp_path, slug)
    assert caught.value.code == "contract_domain_not_found"
    assert {f.name: f.read_bytes() for f in (tmp_path / "contrats").iterdir()} == before
