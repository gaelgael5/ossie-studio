"""Le domaine d'une définition est un domaine de la cartographie (ticket docflow 16148981,
epic « Définitions d'entreprise » b4ec4298).

Le fichier range le slug du domaine ; une valeur écrite avant ce ticket (un libellé saisi à
la main) se lit avec souplesse ; une valeur inconnue est gardée, signalée par un
avertissement, et refusée si elle est nouvelle. Les exemples sont ceux d'une librairie.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.definitions.domain import DomainNames, domain_to_write, resolve_domain
from ossie_studio.definitions.format import Definition, DefinitionError, save_definition
from ossie_studio.definitions.rules import DefinitionRule
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space, set_credential
from tests.test_definitions import _as

LABELS = {"catalogue": "Catalogue", "librairies": "Librairies", "editions": "Éditions"}

DOMAINES: dict[str, str | None] = {
    "cartographie/domaines/catalogue.yaml": "libelle: Catalogue\n",
    "cartographie/domaines/librairies.yaml": "libelle: Librairies\n",
}

OUVRAGE = "definitions/ouvrage.yaml"


def _write(root: Path, files: dict[str, str | None]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text or "", encoding="utf-8")


# --- Résolution ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "slug"),
    [
        ("catalogue", "catalogue"),  # le slug
        ("Catalogue", "catalogue"),  # le libellé
        ("  EDITIONS ", "editions"),  # sans casse ni accents
        ("Rayons", None),  # inconnu
        ("", None),
        ("   ", None),
    ],
)
def test_resolution(value: str, slug: str | None) -> None:
    assert resolve_domain(value, LABELS) == slug


def test_libelle_partage_par_deux_domaines_ambigu() -> None:
    labels = {"ventes": "Ventes", "ventes-en-ligne": "VENTES"}
    assert resolve_domain("ventes", labels) == "ventes"  # le slug désigne toujours
    assert resolve_domain("Ventes", labels) is None  # le libellé seul ne suffit pas


def test_ce_qui_est_ecrit() -> None:
    assert domain_to_write("Catalogue", "", LABELS) == "catalogue"
    assert domain_to_write("", "catalogue", LABELS) == ""
    assert domain_to_write("Rayons", "", LABELS) is None  # inconnu et nouveau : refusé
    assert domain_to_write("Rayons", "Rayons", LABELS) == "Rayons"  # déjà là : gardé
    assert domain_to_write("Rayons", "Fonds", LABELS) is None


def test_libelles_caches_sans_lire_la_cartographie() -> None:
    shown, hidden = DomainNames(LABELS), DomainNames(LABELS, visible=False)
    assert shown.payload("Catalogue") == {
        "domain": "Catalogue",
        "domain_slug": "catalogue",
        "domain_label": "Catalogue",
    }
    assert hidden.payload("catalogue")["domain_label"] == "catalogue"
    assert shown.payload("Rayons") == {
        "domain": "Rayons",
        "domain_slug": None,
        "domain_label": "Rayons",
    }
    # Triés par libellé affiché, sans accents.
    assert [d["slug"] for d in shown.options()] == ["catalogue", "editions", "librairies"]
    assert hidden.options()[0] == {"slug": "catalogue", "label": "catalogue"}


# --- Écriture et validation ------------------------------------------------------------------


def test_ecrit_le_slug_et_refuse_un_domaine_inconnu(tmp_path: Path) -> None:
    _write(tmp_path, DOMAINES)
    save_definition(
        tmp_path, Definition("ouvrage", "Ouvrage", "x", domain="Catalogue"), create=True
    )
    assert "domaine: catalogue\n" in (tmp_path / OUVRAGE).read_text(encoding="utf-8")
    with pytest.raises(DefinitionError) as refused:
        save_definition(tmp_path, Definition("auteur", "Auteur", "x", domain="Rayons"), create=True)
    assert refused.value.code == "definition_domain_unknown"
    assert refused.value.args_dict == {"key": "auteur", "domain": "Rayons"}
    assert not (tmp_path / "definitions/auteur.yaml").exists()


def test_ancienne_valeur_gardee_puis_corrigee(tmp_path: Path) -> None:
    """Une valeur écrite à la main avant ce ticket : gardée si elle ne change pas ; un
    libellé connu devient le slug à la prochaine modification."""
    _write(tmp_path, DOMAINES | {OUVRAGE: "cle: ouvrage\nterme: Ouvrage\ndomaine: Rayons\n"})
    save_definition(tmp_path, Definition("ouvrage", "Ouvrage", "y", domain="Rayons"), create=False)
    assert "domaine: Rayons\n" in (tmp_path / OUVRAGE).read_text(encoding="utf-8")
    _write(tmp_path, {OUVRAGE: "cle: ouvrage\nterme: Ouvrage\ndomaine: LIBRAIRIES\n"})
    save_definition(
        tmp_path, Definition("ouvrage", "Ouvrage", "y", domain="LIBRAIRIES"), create=False
    )
    assert "domaine: librairies\n" in (tmp_path / OUVRAGE).read_text(encoding="utf-8")


def test_avertissement_a_la_validation(tmp_path: Path) -> None:
    _write(
        tmp_path,
        DOMAINES
        | {
            OUVRAGE: "cle: ouvrage\nterme: Ouvrage\ndefinition: x\ndomaine: Rayons\n",
            "definitions/auteur.yaml": "cle: auteur\nterme: Auteur\ndefinition: x\n"
            "domaine: catalogue\n",
            "definitions/vendeur.yaml": "cle: vendeur\nterme: Vendeur\ndefinition: x\n"
            "domaine: Librairies\n",
        },
    )
    found = [
        (f.path, f.level, f.message_code, f.args)
        for f in DefinitionRule().check(tmp_path)
        if f.message_code == "definition_domain_unknown"
    ]
    assert found == [
        (OUVRAGE, "warning", "definition_domain_unknown", {"key": "ouvrage", "domain": "Rayons"})
    ]


# --- API -------------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    made = await make_api_space(client, app, tmp_path)
    forge_edit(
        made,
        DOMAINES
        | {
            OUVRAGE: "cle: ouvrage\nterme: Ouvrage\ndefinition: Un livre publié.\ndomaine: Rayons\n"
        },
    )
    return made


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/definitions{rest}"


async def test_api_liste_filtre_et_valeurs_inconnues(space: ApiSpace) -> None:
    created = await space.client.post(
        _url(space),
        json={"key": "auteur", "term": "Auteur", "text": "x", "domain": "Catalogue"},
    )
    assert created.status_code == 201, created.text
    assert (created.json()["domain"], created.json()["domain_label"]) == ("catalogue", "Catalogue")
    listed = (await space.client.get(_url(space))).json()
    assert listed["domains"] == [
        {"slug": "catalogue", "label": "Catalogue"},
        {"slug": "librairies", "label": "Librairies"},
    ]
    assert listed["unknown_domains"] == ["Rayons"]
    rows = {d["key"]: (d["domain_slug"], d["domain_label"]) for d in listed["definitions"]}
    assert rows == {"auteur": ("catalogue", "Catalogue"), "ouvrage": (None, "Rayons")}
    by_slug = (await space.client.get(_url(space), params={"domain": "catalogue"})).json()
    assert [d["key"] for d in by_slug["definitions"]] == ["auteur"]
    by_unknown = (await space.client.get(_url(space), params={"domain": "rayons"})).json()
    assert [d["key"] for d in by_unknown["definitions"]] == ["ouvrage"]


async def test_api_refus_puis_ancienne_valeur_gardee(app: FastAPI, space: ApiSpace) -> None:
    refused = await space.client.post(
        _url(space), json={"key": "auteur", "term": "Auteur", "text": "x", "domain": "Fonds"}
    )
    assert refused.status_code == 422
    assert refused.json() == {
        "error": "definition_domain_unknown",
        "error_args": {"key": "auteur", "domain": "Fonds"},
    }
    kept = await space.client.put(
        _url(space, "/ouvrage"), json={"term": "Ouvrage", "text": "Autre texte", "domain": "Rayons"}
    )
    assert kept.status_code == 200, kept.text
    assert (kept.json()["domain"], kept.json()["domain_slug"]) == ("Rayons", None)
    changed = await space.client.put(
        _url(space, "/ouvrage"), json={"term": "Ouvrage", "text": "x", "domain": "Inventaire"}
    )
    assert (changed.status_code, changed.json()["error"]) == (422, "definition_domain_unknown")
    # L'avertissement ne bloque pas la publication.
    await set_credential(app, space)
    published = await space.client.post(f"{space.base}/draft/publish", json={"comment": "x"})
    assert published.status_code == 200, published.text
    assert "domaine: Rayons\n" in (forge_read(space, OUVRAGE) or "")


async def test_api_renommer_un_domaine_change_le_libelle(space: ApiSpace) -> None:
    await space.client.post(
        _url(space), json={"key": "auteur", "term": "Auteur", "text": "x", "domain": "catalogue"}
    )
    forge_edit(space, {"cartographie/domaines/catalogue.yaml": "libelle: Fonds du catalogue\n"})
    detail = (await space.client.get(_url(space, "/auteur"))).json()
    assert (detail["domain"], detail["domain_label"]) == ("catalogue", "Fonds du catalogue")


async def test_api_libelles_caches_sans_lire_la_cartographie(app: FastAPI, space: ApiSpace) -> None:
    # Écrit sur la branche : le brouillon d'une autre personne ne se voit pas.
    forge_edit(
        space, {"definitions/auteur.yaml": "cle: auteur\nterme: Auteur\ndomaine: catalogue\n"}
    )
    reader = await _as(app, "lecteur@example.org", ["spaces:read", "definitions:read"])
    try:
        listed = (await reader.get(_url(space))).json()
        assert listed["domains"] == [
            {"slug": "catalogue", "label": "catalogue"},
            {"slug": "librairies", "label": "librairies"},
        ]
        detail = (await reader.get(_url(space, "/auteur"))).json()
        assert (detail["domain_slug"], detail["domain_label"]) == ("catalogue", "catalogue")
    finally:
        await reader.aclose()
