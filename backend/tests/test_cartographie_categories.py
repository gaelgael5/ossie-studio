"""Catégories des propriétés d'un type de cartographie (ticket fc3d76ee).

Gael (28/11) : « Dans l'éditeur de propriété on puisse associer une catégorie. Ça
se stocke dans le fichier d'extension. » Le fichier `<slug>.extend.yaml` est partagé
avec les liens vers les référentiels (ticket 43478978) : aucun des deux n'efface
l'autre, et le JSON Schema du type n'est jamais touché."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.categories import Category, TypeCategories
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoType
from ossie_studio.cartographie.referentiel_links import ReferentielLink
from ossie_studio.cartographie.space import (
    delete_type,
    read_cartographie,
    save_links,
    save_type,
)
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

APP_TYPE = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    "properties:\n  criticite:\n    type: string\n  referent:\n    type: string\n"
    "  editeur:\n    type: string\n  cout:\n    type: integer\n"
)
PAYS_MODEL = (
    "title: Pays\ntype: object\nx-key: [code]\nrequired: [code]\n"
    "properties:\n  code:\n    type: string\n"
)
TYPE_FILE = "cartographie/types/application.schema.yaml"
EXTEND_FILE = "cartographie/types/application.extend.yaml"
CLASSEMENT = Category("classification", "Classification")
RESPONSABLES = Category("responsables", "Responsables")


def _files() -> dict[str, str | None]:
    return {
        TYPE_FILE: APP_TYPE,
        "cartographie/types/processus.schema.yaml": (
            "title: Processus\nx-archimate: BusinessProcess\ntype: object\n"
        ),
        "referentiels/pays/modele.schema.yaml": PAYS_MODEL,
        "referentiels/pays/valeurs.json": '[{"code": "FR"}]',
    }


def _root(tmp_path: Path, **extra: str) -> Path:
    for rel, text in {**_files(), **extra}.items():
        assert text is not None
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return tmp_path


def _type(root: Path) -> CartoType:
    return read_cartographie(root).types["application"]


def _save(root: Path, cats: TypeCategories, ctype: CartoType | None = None) -> None:
    save_type(root, ctype or _type(root), create=False, categories=cats)


def test_premiere_categorie_cree_le_fichier_sans_toucher_au_schema(tmp_path: Path) -> None:
    root = _root(tmp_path)
    before = (root / TYPE_FILE).read_bytes()
    _save(root, TypeCategories([CLASSEMENT], {"criticite": "classification"}))
    assert (root / TYPE_FILE).read_bytes() == before  # critère 1
    assert (root / EXTEND_FILE).read_text(encoding="utf-8") == (
        "categories:\n"
        "- slug: classification\n"
        "  libelle: Classification\n"
        "proprietes:\n"
        "  criticite:\n"
        "    categorie: classification\n"
    )
    space = read_cartographie(root)
    assert space.categories["application"].assigned == {"criticite": "classification"}
    assert not space.problems


def test_renommer_reordonner_et_rejouer(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _save(
        root,
        TypeCategories(
            [CLASSEMENT, RESPONSABLES], {"criticite": "classification", "referent": "responsables"}
        ),
    )
    # Critère 2 : le libellé change, le slug et les associations restent.
    renamed = Category("classification", "Classement")
    _save(
        root,
        TypeCategories(
            [renamed, RESPONSABLES], {"criticite": "classification", "referent": "responsables"}
        ),
    )
    cats = read_cartographie(root).categories["application"]
    assert cats.categories[0] == renamed
    assert cats.assigned["criticite"] == "classification"
    # Critère 3 : l'ordre des catégories est celui du fichier.
    swapped = TypeCategories(
        [RESPONSABLES, renamed], {"criticite": "classification", "referent": "responsables"}
    )
    _save(root, swapped)
    text = (root / EXTEND_FILE).read_text(encoding="utf-8")
    assert text.index("responsables") < text.index("classification")
    assert [c.slug for c in read_cartographie(root).categories["application"].categories] == [
        "responsables",
        "classification",
    ]
    # Critère 10 : deux enregistrements identiques, mêmes octets.
    first = (root / EXTEND_FILE).read_bytes()
    _save(root, swapped)
    assert (root / EXTEND_FILE).read_bytes() == first


def test_supprimer_une_categorie_utilisee(tmp_path: Path) -> None:
    root = _root(tmp_path)
    used = {"criticite": "classification", "editeur": "classification", "cout": "classification"}
    _save(root, TypeCategories([CLASSEMENT, RESPONSABLES], {**used, "referent": "responsables"}))
    # Critère 4 : l'écran retire la catégorie et ses 3 entrées.
    _save(root, TypeCategories([RESPONSABLES], {"referent": "responsables"}))
    text = (root / EXTEND_FILE).read_text(encoding="utf-8")
    assert "classification" not in text and "criticite" not in text
    _save(root, TypeCategories([], {}))
    assert not (root / EXTEND_FILE).exists()  # plus rien : le fichier disparaît


def test_propriete_retiree_ou_renommee(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _save(
        root,
        TypeCategories([CLASSEMENT], {"criticite": "classification", "cout": "classification"}),
    )
    current = _type(root)
    # Renommage (859579bb) : la catégorie suit, même si l'écran envoie l'ancien nom.
    props = {("niveau" if k == "criticite" else k): v for k, v in current.properties.items()}
    cats = TypeCategories([CLASSEMENT], {"criticite": "classification", "cout": "classification"})
    _save(root, cats, CartoType("application", current.title, current.archimate, props))
    assert read_cartographie(root).categories["application"].assigned == {
        "niveau": "classification",
        "cout": "classification",
    }
    # Critère 5 : la propriété retirée perd son entrée.
    props.pop("cout")
    save_type(root, CartoType("application", current.title, current.archimate, props), create=False)
    assert read_cartographie(root).categories["application"].assigned == {
        "niveau": "classification"
    }


def test_fichier_qui_cite_l_inexistant(tmp_path: Path) -> None:
    root = _root(
        tmp_path,
        **{
            EXTEND_FILE: (
                "categories:\n- slug: classification\n  libelle: Classification\n"
                "proprietes:\n  criticite:\n    categorie: classification\n"
                "  fantome:\n    categorie: classification\n"
                "  editeur:\n    categorie: disparue\n"
            )
        },
    )
    space = read_cartographie(root)
    found = {(p.code, p.field) for p in space.problems}
    # Critère 6 : signalé à la lecture, propriété en cause nommée…
    assert found == {("category_property_unknown", "fantome"), ("category_unknown", "editeur")}
    assert all(p.path == EXTEND_FILE for p in space.problems)
    # … nettoyé au prochain enregistrement du type, même sans catégories envoyées.
    save_type(root, _type(root), create=False)
    assert read_cartographie(root).categories["application"].assigned == {
        "criticite": "classification"
    }
    assert not read_cartographie(root).problems


def test_refus_et_proprietes_de_base(tmp_path: Path) -> None:
    root = _root(tmp_path)
    for cats in (
        TypeCategories([CLASSEMENT, Category("classification", "Autre")], {}),
        TypeCategories([Category("Pas Un Slug", "X")], {}),
        TypeCategories([Category("vide", " ")], {}),
        TypeCategories([CLASSEMENT], {"criticite": "inconnue"}),
    ):
        with pytest.raises(CartographieError) as caught:
            _save(root, cats)
        assert caught.value.code == "type_categories_invalid"
    assert not (root / EXTEND_FILE).exists()
    # Critère 7 : une propriété de base ArchiMate n'est jamais rangée.
    _save(root, TypeCategories([CLASSEMENT], {"nom": "classification", "cle": "classification"}))
    assert read_cartographie(root).categories["application"].assigned == {}


def test_liens_et_categories_cohabitent(tmp_path: Path) -> None:
    root = _root(tmp_path)
    save_links(root, "application", [ReferentielLink("pays", {"editeur": "code"})])
    _save(root, TypeCategories([CLASSEMENT], {"criticite": "classification"}))
    space = read_cartographie(root)
    assert space.links["application"][0].properties == {"editeur": "code"}
    save_links(root, "application", [])
    space = read_cartographie(root)
    assert space.links.get("application", []) == []
    assert space.categories["application"].assigned == {"criticite": "classification"}
    _save(root, TypeCategories([], {}))
    assert not (root / EXTEND_FILE).exists()


def test_type_supprime_emporte_son_extension(tmp_path: Path) -> None:
    root = _root(tmp_path)
    ctype = read_cartographie(root).types["processus"]
    save_type(
        root,
        CartoType("processus", ctype.title, ctype.archimate, {"etape": {"type": "string"}}),
        create=False,
        categories=TypeCategories([CLASSEMENT], {"etape": "classification"}),
    )
    extend = root / "cartographie/types/processus.extend.yaml"
    assert extend.exists()
    delete_type(root, "processus")  # critère 8
    assert not extend.exists()


# --- Écran (API) ----------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, _files())
    return api_space


async def test_api_lit_et_enregistre_les_categories(space: ApiSpace) -> None:
    url = f"{space.base}/cartographie/types/application"
    detail = (await space.client.get(url)).json()
    assert detail["categories"] == {"categories": [], "properties": {}}
    assert detail["extend_path"] == EXTEND_FILE
    body = {
        "schema": detail["document"],
        "categories": {
            "categories": [{"slug": "classification", "label": " Classification "}],
            "properties": {"criticite": "classification"},
        },
    }
    saved = await space.client.put(url, json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["categories"] == {
        "categories": [{"slug": "classification", "label": "Classification"}],
        "properties": {"criticite": "classification"},
    }
    refused = await space.client.put(
        url,
        json={**body, "categories": {"categories": [], "properties": {"criticite": "x"}}},
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "carto_type_categories_invalid"
    assert refused.json()["error_args"]["problems"][0]["field"] == "criticite"
    # Sans `categories` (agent, ancien écran) : celles du fichier restent.
    kept = await space.client.put(url, json={"schema": detail["document"]})
    assert kept.json()["categories"]["properties"] == {"criticite": "classification"}


async def test_fiche_d_un_objet_porte_les_categories_de_son_type(space: ApiSpace) -> None:
    """Ticket 83c2cf15 : la fiche range les propriétés en sections = catégories."""
    forge_edit(
        space,
        {
            EXTEND_FILE: (
                "categories:\n- slug: classification\n  libelle: Classification\n"
                "proprietes:\n  criticite:\n    categorie: classification\n"
                "  fantome:\n    categorie: classification\n"
            ),
            "cartographie/objets/application/app-01.yaml": (
                "cle: APP-01\ntype: application\nnom: Caisse\nproprietes:\n  criticite: haute\n"
            ),
        },
    )
    fiche = (await space.client.get(f"{space.base}/cartographie/objets/application/APP-01")).json()
    assert fiche["categories"] == {
        "categories": [{"slug": "classification", "label": "Classification"}],
        "properties": {"criticite": "classification"},
    }
