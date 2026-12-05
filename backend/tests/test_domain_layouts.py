"""Fichiers de mise en page des diagrammes d'un domaine (ticket docflow 05744921) :
`<domaine>.class.yaml` pour le diagramme du domaine entier, `<domaine>.<nom>.class.yaml`
pour le diagramme consultable depuis un dataset. Gael, 05/12/2026 : « le nommage du
fichier est <domaine>.<nom>.class.yaml le nom du diagram porte le meme nom que le
fichier dataset ».

Un `.class.yaml` ne garde que la position de chaque boîte, par le nom de son dataset.
Les critères d'acceptation de la fiche, à la porte d'écriture des domaines
(`domains/documents.py`) ; le numéro du critère est dans le nom de chaque test. Les
droits, le brouillon et la publication sont dans `tests/test_domain_layouts_api.py`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from ossie_studio.doc_index.extract import index_file
from ossie_studio.domains.derive import remove_dataset
from ossie_studio.domains.documents import (
    CLASS_SCHEMA,
    Domain,
    DomainError,
    Layout,
    delete_domain,
    layout_file,
    list_domain_names,
    read_domain,
    read_layout,
    write_domain,
    write_layout,
)
from ossie_studio.domains.manual import DatasetInput, FieldInput, save_manual_dataset
from tests.test_domain_files import _bytes, _complet, _doc, _git, _names, _put, _ventes

DOMAIN = {"Client web": {"x": 40, "y": 60}, "Commande": {"x": 320.5, "y": 60}}
DATASET = {"Client web": {"x": 0, "y": 0}, "Commande": {"x": 280, "y": -12.25}}


def _written(root: Path, domain: Domain | None = None) -> Domain:
    domain = domain or _ventes()
    write_domain(root, domain)
    return domain


def _layouts(root: Path) -> list[str]:
    return [name for name in _names(root) if name.endswith(".class.yaml")]


def test_noms_des_fichiers_de_mise_en_page() -> None:
    assert layout_file("ventes") == "ventes.class.yaml"
    assert layout_file("ventes", "Client web") == "ventes.client-web.class.yaml"
    Draft202012Validator.check_schema(CLASS_SCHEMA)


def test_critere_1_positions_du_diagramme_du_domaine(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "domaines")
    _git(tmp_path, "commit", "-q", "-m", "domaine")
    before = _bytes(tmp_path)

    written = write_layout(tmp_path, domain, DOMAIN)
    assert written == Layout(positions=DOMAIN, ignored=[])
    assert _layouts(tmp_path) == ["ventes.class.yaml"]
    # Le fichier ne garde que les positions, par nom de dataset.
    assert _doc(tmp_path, "ventes.class.yaml") == {"version": 1, "positions": DOMAIN}
    errors = list(
        Draft202012Validator(CLASS_SCHEMA).iter_errors(_doc(tmp_path, "ventes.class.yaml"))
    )
    assert errors == []
    # La relecture rend les mêmes positions.
    assert read_layout(tmp_path, domain) == Layout(positions=DOMAIN, ignored=[])
    # `git` ne voit que ce fichier : aucun autre fichier du domaine n'a changé d'un octet.
    assert _git(tmp_path, "status", "--porcelain", "--untracked-files=all").split() == [
        "??",
        "domaines/ventes.class.yaml",
    ]
    assert _git(tmp_path, "diff", "--name-only") == ""
    after = _bytes(tmp_path)
    assert {name: after[name] for name in before} == before


def test_critere_2_positions_du_diagramme_d_un_dataset(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    write_layout(tmp_path, domain, DOMAIN)
    before = _bytes(tmp_path)
    write_layout(tmp_path, domain, DATASET, "Client web")
    assert _layouts(tmp_path) == ["ventes.class.yaml", "ventes.client-web.class.yaml"]
    assert _doc(tmp_path, "ventes.client-web.class.yaml") == {"version": 1, "positions": DATASET}
    # Les deux mises en page sont indépendantes : celle du domaine n'est pas touchée.
    after = _bytes(tmp_path)
    assert {name: after[name] for name in before} == before
    assert read_layout(tmp_path, domain).positions == DOMAIN
    assert read_layout(tmp_path, domain, "Client web").positions == DATASET
    assert read_layout(tmp_path, domain, "Commande") == Layout()


def test_critere_3_aucune_position_aucun_fichier(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    assert write_layout(tmp_path, domain, {}) == Layout()
    assert write_layout(tmp_path, domain, {}, "Commande") == Layout()
    assert _layouts(tmp_path) == []
    write_layout(tmp_path, domain, {"Commande": {"x": 1, "y": 2}})
    write_layout(tmp_path, domain, {"Commande": {"x": 1, "y": 2}}, "Commande")
    assert _layouts(tmp_path) == ["ventes.class.yaml", "ventes.commande.class.yaml"]
    # Retirer la dernière position supprime le fichier.
    write_layout(tmp_path, domain, {})
    assert _layouts(tmp_path) == ["ventes.commande.class.yaml"]
    write_layout(tmp_path, domain, {}, "Commande")
    assert _layouts(tmp_path) == []


def test_critere_4_fichier_absent_aucune_position(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    assert read_layout(tmp_path, domain) == Layout(positions={}, ignored=[])
    assert read_layout(tmp_path, domain, "Client web") == Layout(positions={}, ignored=[])
    # Un domaine sans dataset non plus.
    empty = _written(tmp_path, Domain(name="vide"))
    assert read_layout(tmp_path, empty) == Layout()


def test_critere_5_retirer_un_dataset(tmp_path: Path) -> None:
    domain = _written(tmp_path, _complet())
    write_layout(tmp_path, domain, {**DOMAIN, "Panier": {"x": 9, "y": 9}})
    write_layout(tmp_path, domain, DATASET, "Client web")
    write_layout(tmp_path, domain, DATASET, "Commande")
    write_layout(tmp_path, domain, {"Client web": {"x": 5, "y": 5}}, "Panier")
    assert remove_dataset(domain, "Client web")
    write_domain(tmp_path, domain)
    # Son propre fichier est supprimé ; sa position disparaît des autres ; le fichier
    # qui n'avait que sa position disparaît aussi (critère 3).
    assert _layouts(tmp_path) == ["ventes.class.yaml", "ventes.commande.class.yaml"]
    kept = {"Commande": DOMAIN["Commande"], "Panier": {"x": 9, "y": 9}}
    assert _doc(tmp_path, "ventes.class.yaml") == {"version": 1, "positions": kept}
    assert _doc(tmp_path, "ventes.commande.class.yaml") == {
        "version": 1,
        "positions": {"Commande": DATASET["Commande"]},
    }
    assert read_layout(tmp_path, domain).positions == kept
    assert read_layout(tmp_path, domain, "Panier") == Layout()


def test_critere_6_renommer_un_dataset(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    write_layout(tmp_path, domain, DOMAIN)
    write_layout(tmp_path, domain, DATASET, "Client web")
    write_layout(tmp_path, domain, DATASET, "Commande")
    data = DatasetInput("Client", source="crm.client", fields=[FieldInput("id", "id")])
    save_manual_dataset(domain, data, "Client web")
    write_domain(tmp_path, domain)
    # Son fichier est renommé, aucun ancien ne reste.
    assert _layouts(tmp_path) == [
        "ventes.class.yaml",
        "ventes.client.class.yaml",
        "ventes.commande.class.yaml",
    ]
    # Ses positions suivent, dans les trois mises en page.
    renamed_domain = {"Client": DOMAIN["Client web"], "Commande": DOMAIN["Commande"]}
    renamed_dataset = {"Client": DATASET["Client web"], "Commande": DATASET["Commande"]}
    assert _doc(tmp_path, "ventes.class.yaml")["positions"] == renamed_domain
    assert _doc(tmp_path, "ventes.client.class.yaml")["positions"] == renamed_dataset
    assert _doc(tmp_path, "ventes.commande.class.yaml")["positions"] == renamed_dataset
    reread = read_domain(tmp_path, "ventes")
    assert reread is not None
    assert read_layout(tmp_path, reread, "Client") == Layout(positions=renamed_dataset)
    # Le renommage est consommé par l'écriture : une seconde écriture ne déplace rien.
    assert domain.renames == {}
    before = _bytes(tmp_path)
    write_domain(tmp_path, domain)
    assert _bytes(tmp_path) == before


def test_critere_6_renommer_sans_changer_de_slug(tmp_path: Path) -> None:
    """« Client web » → « Client Web » : même nom de fichier, les positions suivent."""
    domain = _written(tmp_path)
    write_layout(tmp_path, domain, DOMAIN)
    write_layout(tmp_path, domain, DATASET, "Client web")
    data = DatasetInput("Client Web", source="crm.client", fields=[FieldInput("id", "id")])
    save_manual_dataset(domain, data, "Client web")
    write_domain(tmp_path, domain)
    assert _layouts(tmp_path) == ["ventes.class.yaml", "ventes.client-web.class.yaml"]
    assert sorted(_doc(tmp_path, "ventes.class.yaml")["positions"]) == ["Client Web", "Commande"]
    assert sorted(_doc(tmp_path, "ventes.client-web.class.yaml")["positions"]) == [
        "Client Web",
        "Commande",
    ]


def _renamed(domain: Domain, current: str, name: str) -> None:
    data = DatasetInput(name, source="crm.client", fields=[FieldInput("id", "id")])
    save_manual_dataset(domain, data, current)


def test_critere_6_deux_renommages_avant_d_ecrire(tmp_path: Path) -> None:
    """Deux renommages à la suite n'en font qu'un ; revenir au nom d'origine n'en fait
    aucun."""
    domain = _written(tmp_path)
    write_layout(tmp_path, domain, DATASET, "Client web")
    _renamed(domain, "Client web", "Client")
    _renamed(domain, "Client", "Acheteur")
    assert domain.renames == {"Client web": "Acheteur"}
    write_domain(tmp_path, domain)
    assert _layouts(tmp_path) == ["ventes.acheteur.class.yaml"]
    assert _doc(tmp_path, "ventes.acheteur.class.yaml")["positions"] == {
        "Acheteur": DATASET["Client web"],
        "Commande": DATASET["Commande"],
    }
    before = _bytes(tmp_path)
    _renamed(domain, "Acheteur", "Client")
    _renamed(domain, "Client", "Acheteur")
    assert domain.renames == {}
    write_domain(tmp_path, domain)
    assert _bytes(tmp_path) == before


def test_critere_6_un_fichier_invalide_suit_son_dataset(tmp_path: Path) -> None:
    """Un fichier de mise en page invalide n'est pas réécrit par l'écriture du domaine,
    mais il suit son dataset : renommé avec lui, supprimé avec lui."""
    domain = _written(tmp_path)
    bad = {"version": 1, "positions": {"Commande": "ici"}}
    _put(tmp_path, "ventes.client-web.class.yaml", bad)
    _put(tmp_path, "ventes.commande.class.yaml", bad)
    raw = _bytes(tmp_path)["ventes.client-web.class.yaml"]
    _renamed(domain, "Client web", "Client")
    write_domain(tmp_path, domain)
    assert _layouts(tmp_path) == ["ventes.client.class.yaml", "ventes.commande.class.yaml"]
    assert _bytes(tmp_path)["ventes.client.class.yaml"] == raw
    assert _bytes(tmp_path)["ventes.commande.class.yaml"] == raw
    assert remove_dataset(domain, "Commande")
    write_domain(tmp_path, domain)
    assert _layouts(tmp_path) == ["ventes.client.class.yaml"]


def test_critere_6_le_fichier_renomme_remplace_un_orphelin(tmp_path: Path) -> None:
    """Un fichier écrit à la main portait déjà le nouveau nom, pour un dataset qui
    n'existait pas : la mise en page du dataset renommé l'emporte."""
    domain = _written(tmp_path)
    write_layout(tmp_path, domain, DATASET, "Client web")
    orphan = {"version": 1, "positions": {"Commande": {"x": 99, "y": 99}}}
    _put(tmp_path, "ventes.client.class.yaml", orphan)
    _renamed(domain, "Client web", "Client")
    write_domain(tmp_path, domain)
    assert _layouts(tmp_path) == ["ventes.client.class.yaml"]
    assert _doc(tmp_path, "ventes.client.class.yaml")["positions"] == {
        "Client": DATASET["Client web"],
        "Commande": DATASET["Commande"],
    }


def test_critere_6_deux_datasets_echangent_leurs_noms(tmp_path: Path) -> None:
    """Dans la même écriture, « Client web » devient « Tiers » et « Commande » prend le
    nom « Client web » : chaque mise en page suit son dataset."""
    domain = _written(tmp_path)
    write_layout(tmp_path, domain, {"Client web": {"x": 1, "y": 1}}, "Client web")
    write_layout(tmp_path, domain, {"Commande": {"x": 2, "y": 2}}, "Commande")
    _renamed(domain, "Client web", "Tiers")
    orders = [FieldInput("id", "id"), FieldInput("client_id", "client_id")]
    save_manual_dataset(
        domain, DatasetInput("Client web", source="crm.commande", fields=orders), "Commande"
    )
    assert domain.renames == {"Client web": "Tiers", "Commande": "Client web"}
    write_domain(tmp_path, domain)
    assert _layouts(tmp_path) == ["ventes.client-web.class.yaml", "ventes.tiers.class.yaml"]
    assert _doc(tmp_path, "ventes.tiers.class.yaml")["positions"] == {"Tiers": {"x": 1, "y": 1}}
    assert _doc(tmp_path, "ventes.client-web.class.yaml")["positions"] == {
        "Client web": {"x": 2, "y": 2}
    }


def test_critere_7_supprimer_le_domaine(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    write_layout(tmp_path, domain, DOMAIN)
    write_layout(tmp_path, domain, DATASET, "Client web")
    voisin = _ventes()
    voisin.name = "ventes-b2b"
    write_domain(tmp_path, voisin)
    write_layout(tmp_path, voisin, DOMAIN)
    write_layout(tmp_path, voisin, DATASET, "Commande")
    kept = {name: data for name, data in _bytes(tmp_path).items() if name.startswith("ventes-b2b.")}
    assert delete_domain(tmp_path, "ventes")
    assert _layouts(tmp_path) == ["ventes-b2b.class.yaml", "ventes-b2b.commande.class.yaml"]
    assert _bytes(tmp_path) == kept


def test_critere_8_position_d_un_dataset_inconnu(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    hand = {"version": 1, "positions": {**DOMAIN, "Fantôme": {"x": 1, "y": 1}}}
    _put(tmp_path, "ventes.class.yaml", hand)
    _put(tmp_path, "ventes.commande.class.yaml", hand)
    # Ignorée et signalée à la lecture.
    assert read_layout(tmp_path, domain) == Layout(positions=DOMAIN, ignored=["Fantôme"])
    assert read_layout(tmp_path, domain, "Commande").ignored == ["Fantôme"]
    # Retirée à l'écriture suivante de la mise en page…
    moved = {"Client web": {"x": 7, "y": 7}, "Commande": DOMAIN["Commande"]}
    assert write_layout(tmp_path, domain, moved) == Layout(positions=moved)
    assert _doc(tmp_path, "ventes.class.yaml") == {"version": 1, "positions": moved}
    # … comme à l'écriture suivante du domaine.
    assert "Fantôme" in _doc(tmp_path, "ventes.commande.class.yaml")["positions"]
    domain.description = "Autre description."
    write_domain(tmp_path, domain)
    assert _doc(tmp_path, "ventes.commande.class.yaml") == {"version": 1, "positions": DOMAIN}
    # Une position envoyée pour un dataset inconnu n'est pas gardée, et c'est dit.
    sent = write_layout(tmp_path, domain, {**moved, "Fantôme": {"x": 1, "y": 1}})
    assert sent == Layout(positions=moved, ignored=["Fantôme"])
    assert _doc(tmp_path, "ventes.class.yaml") == {"version": 1, "positions": moved}
    # Le fichier d'un dataset qui n'existe pas (écrit à la main) part à l'écriture du domaine.
    _put(tmp_path, "ventes.fantome.class.yaml", hand)
    write_domain(tmp_path, domain)
    assert _layouts(tmp_path) == ["ventes.class.yaml", "ventes.commande.class.yaml"]


@pytest.mark.parametrize(
    "value",
    [
        {"x": "12", "y": 3},  # texte à la place d'un nombre
        {"x": float("inf"), "y": 3},  # nombres non finis
        {"x": 1, "y": float("nan")},
        {"x": True, "y": 3},
        {"x": 1},
        "ici",
        None,
        [1, 2],
    ],
)
def test_critere_9_valeur_invalide_refusee_rien_ecrit(tmp_path: Path, value: Any) -> None:
    domain = _written(tmp_path)
    write_layout(tmp_path, domain, DOMAIN)
    before = _bytes(tmp_path)
    for dataset in (None, "Commande"):
        with pytest.raises(DomainError) as refused:
            write_layout(tmp_path, domain, {**DOMAIN, "Commande": value}, dataset)
        assert (refused.value.code, refused.value.detail) == (
            "diagram_position_invalid",
            "Commande",
        )
    assert _bytes(tmp_path) == before


@pytest.mark.parametrize(
    ("document", "where"),
    [
        ({"version": 1, "positions": {"Commande": {"x": "12", "y": 3}}}, "positions/Commande/x"),
        ({"version": 2, "positions": {}}, "version"),
        ({"version": 1, "positions": DOMAIN, "mermaid": "erDiagram"}, "(racine)"),
        ({"version": 1}, "(racine)"),
    ],
)
def test_critere_9_fichier_ecrit_a_la_main_invalide(
    tmp_path: Path, document: Any, where: str
) -> None:
    """À la lecture, la règle en cause et le fichier sont nommés ; rien d'autre que des
    positions n'est accepté dans le fichier (ni texte du diagramme, ni contenu)."""
    domain = _written(tmp_path)
    _put(tmp_path, "ventes.class.yaml", document)
    with pytest.raises(DomainError) as refused:
        read_layout(tmp_path, domain)
    assert refused.value.code == "class_document_invalid"
    assert refused.value.detail.startswith(f"ventes.class.yaml : {where} : ")
    # Le domaine, lui, se lit et s'écrit : un fichier de mise en page invalide n'est
    # pas réécrit, et ne bloque rien.
    assert read_domain(tmp_path, "ventes") is not None
    before = _bytes(tmp_path)
    domain.description = "Autre description."
    write_domain(tmp_path, domain)
    assert _bytes(tmp_path)["ventes.class.yaml"] == before["ventes.class.yaml"]
    # Une nouvelle mise en page le remplace.
    write_layout(tmp_path, domain, DOMAIN)
    assert read_layout(tmp_path, domain) == Layout(positions=DOMAIN)


def test_critere_9_nombre_non_fini_ecrit_a_la_main(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    (tmp_path / "domaines" / "ventes.class.yaml").write_text(
        "version: 1\npositions:\n  Commande:\n    x: .inf\n    y: 3\n", encoding="utf-8"
    )
    with pytest.raises(DomainError) as refused:
        read_layout(tmp_path, domain)
    assert (refused.value.code, refused.value.detail) == (
        "class_document_invalid",
        "ventes.class.yaml : positions/Commande : nombre non fini",
    )
    (tmp_path / "domaines" / "ventes.class.yaml").write_text("version: [1\n", encoding="utf-8")
    with pytest.raises(DomainError) as unreadable:
        read_layout(tmp_path, domain)
    assert unreadable.value.code == "document_unreadable"


def test_critere_10_diagramme_d_un_dataset_inexistant(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    for call in (
        lambda: read_layout(tmp_path, domain, "Fantôme"),
        lambda: write_layout(tmp_path, domain, DOMAIN, "Fantôme"),
    ):
        with pytest.raises(DomainError) as refused:
            call()
        assert (refused.value.code, refused.value.detail) == ("dataset_not_found", "Fantôme")
    assert _layouts(tmp_path) == []


def test_critere_13_ecriture_deterministe(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    write_layout(tmp_path, domain, DOMAIN)
    write_layout(tmp_path, domain, DATASET, "Client web")
    first = _bytes(tmp_path)
    # La même mise en page, dans un autre ordre et avec des entiers écrits en décimaux.
    other = tmp_path / "ailleurs"
    again = _written(other)
    write_layout(
        other,
        again,
        {"Commande": {"y": 60.0, "x": 320.5}, "Client web": {"y": 60, "x": 40.0}},
    )
    write_layout(other, again, dict(reversed(DATASET.items())), "Client web")
    assert _bytes(other) == first
    write_layout(tmp_path, domain, DOMAIN)
    write_layout(tmp_path, domain, DATASET, "Client web")
    assert _bytes(tmp_path) == first
    assert first["ventes.class.yaml"].decode("utf-8") == (
        "positions:\n  Client web:\n    x: 40\n    y: 60\n  Commande:\n    x: 320.5\n    y: 60\n"
        "version: 1\n"
    )


def test_critere_14_ni_domaine_ni_dataset_pour_l_index(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    write_layout(tmp_path, domain, DOMAIN)
    write_layout(tmp_path, domain, DATASET, "Client web")
    # Le domaine, relu avec ses mises en page à côté : les mêmes datasets, sans avertissement.
    assert list_domain_names(tmp_path) == ["ventes"]
    reread = read_domain(tmp_path, "ventes")
    assert reread is not None
    assert [d.name for d in reread.datasets] == ["Client web", "Commande"]
    assert reread.warnings == []
    # L'index des documents n'en tire ni document, ni référence, ni fait : seul le
    # chemin du fichier y est.
    for name in ("ventes.class.yaml", "ventes.client-web.class.yaml"):
        path = f"domaines/{name}"
        found = index_file(path, (tmp_path / "domaines" / name).read_bytes())
        assert (found.documents, found.keys, found.refs) == ([], [f"path:{path}"], []), name
        assert found.facts is None, name
