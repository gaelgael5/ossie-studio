"""Présentation des objets reliés en chevrons dans la fiche d'un objet (ticket docflow
2db5c355) : réglée dans le fichier d'extension du type, rendue avec la fiche."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.presentations import Column, Presentation, parse_presentations
from ossie_studio.cartographie.space import read_cartographie, save_presentations
from tests.space_fixture import ApiSpace, forge_edit, make_api_space


def _type(slug: str, text: str) -> tuple[str, str]:
    return f"cartographie/types/{slug}.schema.yaml", text


def _object(type_slug: str, key: str, name: str, extra: str = "") -> tuple[str, str]:
    return (
        f"cartographie/objets/{type_slug}/{key.lower()}.yaml",
        f"cle: {key}\ntype: {type_slug}\nnom: {name}\n{extra}",
    )


def _link(target: str, order: int) -> str:
    return f"source: chaine/OOH\ncible: etape/{target}\nproprietes:\n  ordre: {order}\n"


# Une chaîne de valeur « se compose de » ses étapes, rangées par `ordre`.
FILES: dict[str, str] = dict(
    [
        _type("chaine", "title: Chaîne de valeur\nx-archimate: ValueStream\ntype: object\n"),
        _type(
            "etape",
            "title: Étape\nx-archimate: ValueStream\ntype: object\n"
            "properties:\n  sortValue:\n    type: integer\n",
        ),
        _type(
            "compose",
            "title: Compose\nx-archimate: Composition\ntype: object\n"
            "properties:\n  ordre:\n    type: integer\n    title: Ordre\n",
        ),
        _object("chaine", "OOH", "Hors domicile"),
        _object("etape", "E1", "Conception"),
        _object("etape", "E2", "Collecte"),
        _object(
            "compose",
            "C2",
            "Collecte",
            "source: chaine/OOH\ncible: etape/E2\nproprietes:\n  ordre: 2\n",
        ),
        _object(
            "compose",
            "C1",
            "Conception",
            "source: chaine/OOH\ncible: etape/E1\nproprietes:\n  ordre: 1\n",
        ),
    ]
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for path, text in FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return tmp_path


def test_reglage_ecrit_et_relu(root: Path) -> None:
    items = [Presentation("chevrons", "compose", "sortantes", "ordre")]
    save_presentations(root, "chaine", items)
    assert read_cartographie(root).presentations["chaine"] == items
    text = (root / "cartographie/types/chaine.extend.yaml").read_text(encoding="utf-8")
    assert "presentations" in text and "ordre: ordre" in text
    save_presentations(root, "chaine", [])
    assert "chaine" not in read_cartographie(root).presentations


@pytest.mark.parametrize(
    ("slug", "item", "code"),
    [
        ("compose", Presentation("chevrons", "compose"), "presentation_on_relation"),
        ("chaine", Presentation("carte", "compose"), "presentation_format_unknown"),
        ("chaine", Presentation("chevrons", "etape"), "presentation_relation_unknown"),
        (
            "chaine",
            Presentation("chevrons", "compose", "partout"),
            "presentation_direction_unknown",
        ),
        (
            "chaine",
            Presentation("chevrons", "compose", "sortantes", "rang"),
            "presentation_order_unknown",
        ),
    ],
)
def test_refus_nommes(root: Path, slug: str, item: Presentation, code: str) -> None:
    with pytest.raises(CartographieError) as exc:
        save_presentations(root, slug, [item])
    assert exc.value.code == code


def test_filtre_par_type_d_objet_et_ordre_sur_l_objet(root: Path) -> None:
    """Ticket f827943f : `objets` filtre les types d'objet reliés ; l'ordre peut venir
    d'une propriété de l'objet relié (`ordre_sur: objet`)."""
    item = Presentation("chevrons", "compose", "sortantes", "sortValue", ("etape",), "objet")
    save_presentations(root, "chaine", [item])
    assert read_cartographie(root).presentations["chaine"] == [item]
    assert item.payload()["ordre_sur"] == "objet" and item.payload()["objets"] == ["etape"]
    unknown_type = Presentation("chevrons", "compose", objects=("inconnu",))
    unknown_order = Presentation("chevrons", "compose", "sortantes", "rang", (), "objet")
    unknown_source = Presentation("chevrons", "compose", "sortantes", "x", (), "ailleurs")
    refused = [
        (unknown_type, "presentation_object_type_unknown"),
        (unknown_order, "presentation_order_unknown"),
        (unknown_source, "presentation_order_source_unknown"),
    ]
    for bad, code in refused:
        with pytest.raises(CartographieError) as exc:
            save_presentations(root, "chaine", [bad])
        assert exc.value.code == code


def test_titre_du_bloc(root: Path) -> None:
    """Ticket 99ea4fc6 : un titre facultatif, écrit seulement s'il est réglé ; au plus
    80 caractères, sinon refus nommé avec le rang."""
    item = Presentation("chevrons", "compose", title="Étapes de la chaîne")
    save_presentations(root, "chaine", [item])
    assert read_cartographie(root).presentations["chaine"] == [item]
    assert item.payload()["titre"] == "Étapes de la chaîne"
    assert "titre" not in Presentation("chevrons", "compose").payload()
    with pytest.raises(CartographieError) as exc:
        save_presentations(
            root, "chaine", [item, Presentation("chevrons", "compose", title="x" * 81)]
        )
    assert exc.value.code == "presentation_title_too_long"
    assert exc.value.detail == {"rank": 2, "max": 80}
    save_presentations(root, "chaine", [Presentation("chevrons", "compose", title="x" * 80)])
    with pytest.raises(CartographieError):
        parse_presentations(
            {"presentations": [{"format": "chevrons", "relation": "compose", "titre": 3}]}
        )


def test_tableau_colonnes_ecrites_et_relues(root: Path) -> None:
    """Ticket af5d4f3e : `format: tableau` et ses `colonnes` ordonnées ; sur une
    présentation `chevrons`, les colonnes sont ignorées à la lecture et jamais écrites."""
    columns = (Column("relation", "ordre"), Column("objet", "sortValue"))
    item = Presentation("tableau", "compose", "sortantes", "ordre", columns=columns)
    save_presentations(root, "chaine", [item])
    assert read_cartographie(root).presentations["chaine"] == [item]
    text = (root / "cartographie/types/chaine.extend.yaml").read_text(encoding="utf-8")
    assert "format: tableau" in text and "colonnes" in text
    assert item.payload()["colonnes"] == [
        {"sur": "relation", "propriete": "ordre"},
        {"sur": "objet", "propriete": "sortValue"},
    ]
    # Sans colonne : rien n'est écrit ; sur des chevrons : ni écrites, ni relues.
    assert "colonnes" not in Presentation("tableau", "compose").payload()
    assert "colonnes" not in Presentation("chevrons", "compose", columns=columns).payload()
    entry = {
        "format": "chevrons",
        "relation": "compose",
        "colonnes": [c.payload() for c in columns],
    }
    assert parse_presentations({"presentations": [entry]})[0].columns == ()
    with pytest.raises(CartographieError):
        parse_presentations({"presentations": [{**entry, "colonnes": "ordre"}]})


@pytest.mark.parametrize(
    ("item", "code"),
    [
        (
            Presentation("tableau", "compose", columns=(Column("relation", "rang"),)),
            "presentation_column_unknown",
        ),
        (
            Presentation("tableau", "compose", columns=(Column("objet", "inconnue"),)),
            "presentation_column_unknown",
        ),
        (
            # Filtre sur les chaînes : `sortValue` (propriété des étapes) n'est pas montrée.
            Presentation(
                "tableau", "compose", objects=("chaine",), columns=(Column("objet", "sortValue"),)
            ),
            "presentation_column_unknown",
        ),
        (
            Presentation("tableau", "compose", columns=(Column("ailleurs", "ordre"),)),
            "presentation_column_source_unknown",
        ),
        (
            Presentation("tableau", "compose", columns=(Column("relation", "ordre"),) * 11),
            "presentation_columns_too_many",
        ),
    ],
)
def test_tableau_refus_nommes(root: Path, item: Presentation, code: str) -> None:
    with pytest.raises(CartographieError) as exc:
        save_presentations(root, "chaine", [Presentation("chevrons", "compose"), item])
    assert exc.value.code == code
    assert exc.value.detail["rank"] == 2


def test_trop_de_presentations_et_section_illisible(root: Path) -> None:
    with pytest.raises(CartographieError) as exc:
        save_presentations(root, "chaine", [Presentation("chevrons", "compose")] * 6)
    assert exc.value.code == "presentation_too_many"
    with pytest.raises(CartographieError):
        parse_presentations({"presentations": [{"format": "chevrons"}]})


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    return space


async def test_par_l_api(api_space: ApiSpace) -> None:
    """Le réglage se relit dans le type et arrive avec la fiche d'un objet, avec les
    relations qui portent l'ordre."""
    base = f"{api_space.base}/cartographie"
    saved = await api_space.client.put(
        f"{base}/types/chaine/presentations",
        json={"presentations": [{"format": "chevrons", "relation": "compose", "ordre": "ordre"}]},
    )
    assert saved.status_code == 200, saved.text
    expected = [
        {"format": "chevrons", "relation": "compose", "sens": "sortantes", "ordre": "ordre"}
    ]
    assert saved.json()["presentations"] == expected
    assert (await api_space.client.get(f"{base}/types/chaine")).json()["presentations"] == expected
    detail = (await api_space.client.get(f"{base}/objets/chaine/OOH")).json()
    assert detail["presentations"] == [{**expected[0], "relation_title": "Compose"}]
    orders = {s["other"]["key"]: s["properties"]["ordre"] for s in detail["relations"]["outgoing"]}
    assert orders == {"E1": 1, "E2": 2}
    # L'objet relié vient avec son type et ses propriétés (filtre, ordre sur l'objet).
    assert {s["other"]["type"] for s in detail["relations"]["outgoing"]} == {"etape"}
    # Un tableau (ticket af5d4f3e) : colonnes relues, en-têtes donnés avec la fiche
    # (titre de la propriété, à défaut son nom).
    columns = [
        {"sur": "relation", "propriete": "ordre"},
        {"sur": "objet", "propriete": "sortValue"},
    ]
    table = await api_space.client.put(
        f"{base}/types/chaine/presentations",
        json={"presentations": [{"format": "tableau", "relation": "compose", "colonnes": columns}]},
    )
    assert table.status_code == 200, table.text
    assert table.json()["presentations"][0]["colonnes"] == columns
    detail = (await api_space.client.get(f"{base}/objets/chaine/OOH")).json()
    assert detail["presentations"][0]["column_titles"] == ["Ordre", "sortValue"]
    # Le titre du bloc (ticket 99ea4fc6), sans les espaces autour, arrive avec la fiche.
    titled = await api_space.client.put(
        f"{base}/types/chaine/presentations",
        json={
            "presentations": [{"format": "chevrons", "relation": "compose", "titre": "  Étapes  "}]
        },
    )
    assert titled.json()["presentations"][0]["titre"] == "Étapes"
    detail = (await api_space.client.get(f"{base}/objets/chaine/OOH")).json()
    assert detail["presentations"][0]["titre"] == "Étapes"
    assert detail["presentations"][0]["relation_title"] == "Compose"
    refused = await api_space.client.put(
        f"{base}/types/chaine/presentations",
        json={"presentations": [{"format": "chevrons", "relation": "compose", "ordre": "rang"}]},
    )
    assert (refused.status_code, refused.json()["error"]) == (
        400,
        "carto_presentation_order_unknown",
    )
