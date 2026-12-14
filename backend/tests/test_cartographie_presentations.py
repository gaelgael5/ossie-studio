"""Présentation des objets reliés en chevrons dans la fiche d'un objet (ticket docflow
2db5c355) : réglée dans le fichier d'extension du type, rendue avec la fiche."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.presentation_tree import (
    build_tree,
    color_scales,
    node_color_scale,
)
from ossie_studio.cartographie.presentations import (
    Column,
    Presentation,
    Size,
    TreeLabel,
    parse_presentations,
)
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
    return f"source: chaine/VEL\ncible: etape/{target}\nproprietes:\n  ordre: {order}\n"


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
        _object("chaine", "VEL", "Vente en ligne"),
        _object("etape", "E1", "Catalogue"),
        _object("etape", "E2", "Caisse"),
        _object(
            "compose",
            "C2",
            "Caisse",
            "source: chaine/VEL\ncible: etape/E2\nproprietes:\n  ordre: 2\n",
        ),
        _object(
            "compose",
            "C1",
            "Catalogue",
            "source: chaine/VEL\ncible: etape/E1\nproprietes:\n  ordre: 1\n",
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
    detail = (await api_space.client.get(f"{base}/objets/chaine/VEL")).json()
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
    detail = (await api_space.client.get(f"{base}/objets/chaine/VEL")).json()
    assert detail["presentations"][0]["column_titles"] == ["Ordre", "sortValue"]
    # Un arbre (ticket 1b8195c5) arrive avec la fiche, construit par le serveur.
    tree = await api_space.client.put(
        f"{base}/types/chaine/presentations",
        json={"presentations": [{"format": "arbre", "relation": "compose", "profondeur": 2}]},
    )
    assert tree.json()["presentations"][0]["profondeur"] == 2
    detail = (await api_space.client.get(f"{base}/objets/chaine/VEL")).json()
    # Sans ordre réglé : par nom (Caisse, Catalogue).
    assert [n["key"] for n in detail["presentations"][0]["arbre"]["noeuds"]] == ["E2", "E1"]
    # Étiquettes (ticket 1fb8fac3) : le titre de leur relation arrive avec la fiche.
    labelled = {
        "format": "arbre",
        "relation": "compose",
        "etiquettes": [{"relation": "compose", "sens": "entrantes"}],
    }
    saved_labels = await api_space.client.put(
        f"{base}/types/chaine/presentations", json={"presentations": [labelled]}
    )
    assert saved_labels.status_code == 200, saved_labels.text
    detail = (await api_space.client.get(f"{base}/objets/chaine/VEL")).json()
    assert detail["presentations"][0]["tree_label_titles"] == ["Compose"]
    # Le titre du bloc (ticket 99ea4fc6), sans les espaces autour, arrive avec la fiche.
    titled = await api_space.client.put(
        f"{base}/types/chaine/presentations",
        json={
            "presentations": [{"format": "chevrons", "relation": "compose", "titre": "  Étapes  "}]
        },
    )
    assert titled.json()["presentations"][0]["titre"] == "Étapes"
    detail = (await api_space.client.get(f"{base}/objets/chaine/VEL")).json()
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


# --- Arbre (ticket 1b8195c5) -----------------------------------------------------------------


def _compose(key: str, source: str, target: str, order: int | None = None) -> tuple[str, str]:
    extra = f"source: {source}\ncible: {target}\n"
    if order is not None:
        extra += f"proprietes:\n  ordre: {order}\n"
    return _object("compose", key, key, extra)


# La chaîne VEL se compose de E1 et E2 ; E1 de trois sous-étapes (rangées par `ordre`),
# E2 d'une sous-étape S4, qui compose à son tour E2 (boucle) ; X est une chaîne, pas une
# étape (filtre `objets`).
TREE_FILES: dict[str, str] = {
    **FILES,
    **dict(
        [
            _object("etape", "S1", "Mise en rayon"),
            _object("etape", "S2", "Assortiment"),
            _object("etape", "S3", "Photos"),
            _object("etape", "S4", "Remboursement"),
            _object("chaine", "X", "Autre chaîne"),
            _compose("C11", "etape/E1", "etape/S1", 3),
            _compose("C12", "etape/E1", "etape/S2", 1),
            _compose("C13", "etape/E1", "etape/S3", 2),
            _compose("C21", "etape/E2", "etape/S4"),
            _compose("C22", "etape/S4", "etape/E2"),
            _compose("C23", "etape/E2", "chaine/X"),
            # Étiquettes (ticket 1fb8fac3) : des applications supportent l'assortiment (S2).
            _type("application", "title: Application\nx-archimate: ApplicationComponent\n"),
            _type("supporte", "title: Supporte\nx-archimate: Serving\n"),
            *[_object("application", f"A{i}", f"Appli {chr(72 - i)}") for i in range(1, 8)],
            *[
                _object(
                    "supporte", f"P{i}", f"P{i}", f"source: application/A{i}\ncible: etape/S2\n"
                )
                for i in range(1, 8)
            ],
        ]
    ),
}


@pytest.fixture
def tree_space(tmp_path: Path) -> Any:
    for path, text in TREE_FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    space = read_cartographie(tmp_path)
    return space


def _names(nodes: list[dict[str, Any]]) -> list[str]:
    return [n["name"] for n in nodes]


def test_arbre_niveaux_ordre_et_boucle(tree_space: Any) -> None:
    """Critères 1, 4 et 5 : la même relation suivie de niveau en niveau, rangée par
    `ordre` à chaque niveau ; un objet déjà présent plus haut est marqué, sans enfants."""
    tree = build_tree(tree_space, "chaine/VEL", Presentation("arbre", "compose", order="ordre"))
    assert tree["tronque"] is False
    level1 = tree["noeuds"]
    assert _names(level1) == ["Catalogue", "Caisse"]
    assert _names(level1[0]["enfants"]) == ["Assortiment", "Photos", "Mise en rayon"]
    first = level1[0]["enfants"][0]
    assert (first["ref"], first["type_title"], first["deja_present"]) == (
        "etape/S2",
        "Étape",
        False,
    )
    # Sans valeur d'ordre : par nom.
    autre, remboursement = level1[1]["enfants"]
    assert (autre["name"], remboursement["name"]) == ("Autre chaîne", "Remboursement")
    # S4 compose E2, déjà présent plus haut : marqué, pas déplié (pas de boucle).
    [back] = remboursement["enfants"]
    assert (back["ref"], back["deja_present"], back["enfants"]) == ("etape/E2", True, [])


def test_arbre_profondeur_filtre_et_troncature(tree_space: Any) -> None:
    """Critères 3 et 5, troncature : profondeur 1, filtre à chaque niveau, 500 au plus."""
    flat = build_tree(tree_space, "chaine/VEL", Presentation("arbre", "compose", depth=1))
    assert all(n["enfants"] == [] for n in flat["noeuds"])
    only_steps = build_tree(
        tree_space, "chaine/VEL", Presentation("arbre", "compose", objects=("etape",))
    )
    # Par nom : Caisse (E2) d'abord ; « Autre chaîne » (une chaîne) est filtrée.
    assert _names(only_steps["noeuds"][0]["enfants"]) == ["Remboursement"]
    cut = build_tree(tree_space, "chaine/VEL", Presentation("arbre", "compose"), max_nodes=3)
    assert cut["tronque"] is True
    assert len(cut["noeuds"]) + sum(len(n["enfants"]) for n in cut["noeuds"]) == 3


def test_arbre_reglage(root: Path) -> None:
    """Critère 7 : profondeur de 1 à 5 (3 si absente), écrite pour un arbre seulement."""
    item = Presentation("arbre", "compose", depth=4)
    save_presentations(root, "chaine", [item])
    assert read_cartographie(root).presentations["chaine"] == [item]
    assert item.payload()["profondeur"] == 4
    assert Presentation("arbre", "compose").tree_depth == 3
    assert "profondeur" not in Presentation("chevrons", "compose", depth=4).payload()
    for bad in (0, 6):
        with pytest.raises(CartographieError) as exc:
            save_presentations(root, "chaine", [Presentation("arbre", "compose", depth=bad)])
        assert exc.value.code == "presentation_depth_invalid"
        assert exc.value.detail == {"rank": 1, "min": 1, "max": 5}
    with pytest.raises(CartographieError):
        parse_presentations(
            {"presentations": [{"format": "arbre", "relation": "compose", "profondeur": "3"}]}
        )


def test_arbre_etiquettes(tree_space: Any) -> None:
    """Ticket 1fb8fac3, critères 1 et 3 : chaque nœud porte les objets reliés par la
    relation d'étiquettes (ici les applications qui le supportent), rangés par nom."""
    supports = TreeLabel("supporte", "entrantes", ("application",))
    tree = build_tree(
        tree_space, "chaine/VEL", Presentation("arbre", "compose", tree_labels=(supports,))
    )
    catalogue = tree["noeuds"][1]
    assortiment = next(n for n in catalogue["enfants"] if n["key"] == "S2")
    [apps] = assortiment["etiquettes"]
    assert [a["name"] for a in apps] == [f"Appli {c}" for c in "ABCDEFG"]
    assert (apps[0]["ref"], apps[0]["type_title"]) == ("application/A7", "Application")
    assert catalogue["etiquettes"] == [[]]
    # Sans étiquettes réglées : pas de clé (comportement de 1b8195c5).
    plain = build_tree(tree_space, "chaine/VEL", Presentation("arbre", "compose"))
    assert "etiquettes" not in plain["noeuds"][0]


def test_arbre_etiquettes_reglage(root: Path) -> None:
    """Critère 6 et contrôles : au plus deux relations, connues, sens et types connus ;
    écrites pour un arbre seulement."""
    labels = (TreeLabel("compose", "entrantes"), TreeLabel("compose", objects=("etape",)))
    item = Presentation("arbre", "compose", tree_labels=labels)
    save_presentations(root, "chaine", [item])
    assert read_cartographie(root).presentations["chaine"] == [item]
    assert item.payload()["etiquettes"] == [
        {"relation": "compose", "sens": "entrantes"},
        {"relation": "compose", "sens": "sortantes", "objets": ["etape"]},
    ]
    assert "etiquettes" not in Presentation("chevrons", "compose", tree_labels=labels).payload()
    refused = [
        ((TreeLabel("compose"),) * 3, "presentation_tree_labels_too_many"),
        ((TreeLabel("inconnue"),), "presentation_relation_unknown"),
        ((TreeLabel("compose", "partout"),), "presentation_direction_unknown"),
        ((TreeLabel("compose", objects=("inconnu",)),), "presentation_object_type_unknown"),
    ]
    for bad, code in refused:
        with pytest.raises(CartographieError) as exc:
            save_presentations(root, "chaine", [Presentation("arbre", "compose", tree_labels=bad)])
        assert exc.value.code == code
        assert exc.value.detail["rank"] == 1
    with pytest.raises(CartographieError):
        parse_presentations(
            {"presentations": [{"format": "arbre", "relation": "compose", "etiquettes": "x"}]}
        )


# --- Carte de capacités (ticket 92014f4f) ------------------------------------------------------


def test_capacites_deux_niveaux_et_etiquettes(tree_space: Any) -> None:
    """Critère 1 : colonnes (niveau 1) et cartes (niveau 2) par la même construction que
    l'arbre, toujours deux niveaux, avec les étiquettes réglées."""
    supports = TreeLabel("supporte", "entrantes", ("application",))
    item = Presentation("capacites", "compose", order="ordre", tree_labels=(supports,))
    assert item.tree_depth == 2
    tree = build_tree(tree_space, "chaine/VEL", item)
    # Rangées par `ordre` : Catalogue (1), puis Caisse (2).
    catalogue = tree["noeuds"][0]
    assert [c["name"] for c in catalogue["enfants"]] == ["Assortiment", "Photos", "Mise en rayon"]
    assert all(c["enfants"] == [] for c in catalogue["enfants"])
    assortiment = catalogue["enfants"][0]
    assert len(assortiment["etiquettes"][0]) == 7
    assert catalogue["enfants"][1]["etiquettes"] == [[]]


def test_capacites_reglage(root: Path) -> None:
    """Critère 3 et contrôle : le texte d'une carte sans étiquette, 80 caractères au plus,
    écrit pour une carte de capacités seulement ; `etiquettes` admises, pas `profondeur`."""
    labels = (TreeLabel("compose", "entrantes"),)
    item = Presentation("capacites", "compose", tree_labels=labels, empty_text="À couvrir")
    save_presentations(root, "chaine", [item])
    assert read_cartographie(root).presentations["chaine"] == [item]
    payload = item.payload()
    assert payload["texte_sans_etiquette"] == "À couvrir" and "profondeur" not in payload
    assert payload["etiquettes"] == [{"relation": "compose", "sens": "entrantes"}]
    assert "texte_sans_etiquette" not in Presentation("capacites", "compose").payload()
    assert "texte_sans_etiquette" not in Presentation("arbre", "compose", empty_text="x").payload()
    with pytest.raises(CartographieError) as exc:
        save_presentations(
            root, "chaine", [Presentation("capacites", "compose", empty_text="x" * 81)]
        )
    assert (exc.value.code, exc.value.detail) == (
        "presentation_empty_text_too_long",
        {"rank": 1, "max": 80},
    )


# --- Couleur des étiquettes selon une propriété (ticket 91a0bb9c) -----------------------------

# Les applications qui supportent l'assortiment (S2) ont une criticité (enum Gold, Silver,
# Bronze) et un éditeur (sans enum) ; Appli D n'a ni l'une ni l'autre, Appli E a une
# criticité hors de l'enum.
_CRITICITY = {"A": "Gold", "B": "Silver", "C": "Bronze", "E": "Platinum"}
_EDITOR = {"A": "zeta", "B": "Alpha", "C": "alpha"}
COLOR_FILES: dict[str, str] = {
    **TREE_FILES,
    **dict(
        [
            _type(
                "application",
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
                "properties:\n"
                "  criticite:\n    type: string\n    title: Criticité\n"
                "    enum: [Gold, Silver, Bronze]\n"
                "  editeur:\n    type: string\n",
            ),
            *[
                _object(
                    "application",
                    f"A{i}",
                    f"Appli {chr(72 - i)}",
                    "proprietes:\n"
                    + (
                        f"  criticite: {_CRITICITY[c]}\n"
                        if (c := chr(72 - i)) in _CRITICITY
                        else ""
                    )
                    + (f"  editeur: {_EDITOR[c]}\n" if c in _EDITOR else "")
                    + "  note: 1\n",
                )
                for i in range(1, 8)
            ],
        ]
    ),
}


@pytest.fixture
def color_space(tmp_path: Path) -> Any:
    for path, text in COLOR_FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return read_cartographie(tmp_path)


def test_capacites_couleur_par_propriete(color_space: Any) -> None:
    """Critères 1 et 2 : chaque étiquette porte la valeur de la propriété (None sans
    valeur) ; les valeurs dans l'ordre de l'enum, puis celles hors de l'enum."""
    supports = TreeLabel("supporte", "entrantes", ("application",), "criticite")
    item = Presentation("capacites", "compose", order="ordre", tree_labels=(supports,))
    tree = build_tree(color_space, "chaine/VEL", item)
    assortiment = tree["noeuds"][0]["enfants"][0]
    values = {t["name"]: t["valeur"] for t in assortiment["etiquettes"][0]}
    assert values["Appli A"] == "Gold" and values["Appli B"] == "Silver"
    assert values["Appli D"] is None and values["Appli E"] == "Platinum"
    assert color_scales(color_space, item, tree) == [
        {
            "propriete": "criticite",
            "titre": "Criticité",
            "valeurs": ["Gold", "Silver", "Bronze", "Platinum"],
            "ordinal": 3,
        }
    ]
    # Sans enum : les valeurs présentes, par ordre alphabétique (sans casse) ; sans titre,
    # le nom de la propriété.
    editor = TreeLabel("supporte", "entrantes", ("application",), "editeur")
    by_editor = Presentation("capacites", "compose", tree_labels=(editor,))
    [scale] = color_scales(color_space, by_editor, build_tree(color_space, "chaine/VEL", by_editor))
    assert scale == {
        "propriete": "editeur",
        "titre": "editeur",
        "valeurs": ["Alpha", "alpha", "zeta"],
    }
    # Critère 3 : sans couleur réglée, ni valeur ni couleurs.
    plain = Presentation(
        "capacites", "compose", order="ordre", tree_labels=(TreeLabel("supporte", "entrantes"),)
    )
    plain_tree = build_tree(color_space, "chaine/VEL", plain)
    assert "valeur" not in plain_tree["noeuds"][0]["enfants"][0]["etiquettes"][0][0]
    assert color_scales(color_space, plain, plain_tree) == [None]


def test_capacites_couleur_reglage(root: Path) -> None:
    """Critère 4 : `couleur_par` écrite et relue ; une propriété qu'aucun type étiqueté ne
    porte (ceux du filtre, sinon tous) est refusée, avec le rang."""
    labels = (TreeLabel("compose", "entrantes", color_by="sortValue"),)
    item = Presentation("capacites", "compose", tree_labels=labels)
    save_presentations(root, "chaine", [item])
    assert read_cartographie(root).presentations["chaine"] == [item]
    assert item.payload()["etiquettes"] == [
        {"relation": "compose", "sens": "entrantes", "couleur_par": "sortValue"}
    ]
    refused = [
        TreeLabel("compose", color_by="inconnue"),
        # `sortValue` est une propriété des étapes, pas des chaînes.
        TreeLabel("compose", objects=("chaine",), color_by="sortValue"),
    ]
    for bad in refused:
        with pytest.raises(CartographieError) as exc:
            save_presentations(
                root, "chaine", [Presentation("capacites", "compose", tree_labels=(bad,))]
            )
        assert (exc.value.code, exc.value.detail) == (
            "presentation_color_by_unknown",
            {"rank": 1, "property": bad.color_by},
        )
    with pytest.raises(CartographieError):
        parse_presentations(
            {
                "presentations": [
                    {
                        "format": "capacites",
                        "relation": "compose",
                        "etiquettes": [{"relation": "compose", "couleur_par": 3}],
                    }
                ]
            }
        )


async def test_capacites_couleur_par_l_api(api_space: ApiSpace) -> None:
    """La couleur des étiquettes se règle par l'API ; la fiche reçoit les couleurs et la
    valeur de chaque étiquette ; une propriété inconnue est refusée."""
    base = f"{api_space.base}/cartographie"
    colored = {
        "format": "capacites",
        "relation": "compose",
        "etiquettes": [{"relation": "compose", "sens": "entrantes", "couleur_par": "sortValue"}],
    }
    saved = await api_space.client.put(
        f"{base}/types/chaine/presentations", json={"presentations": [colored]}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["presentations"][0]["etiquettes"][0]["couleur_par"] == "sortValue"
    detail = (await api_space.client.get(f"{base}/objets/chaine/VEL")).json()
    [presentation] = detail["presentations"]
    assert presentation["tree_label_colors"] == [
        {"propriete": "sortValue", "titre": "sortValue", "valeurs": []}
    ]
    # Les étapes sont composées par la chaîne, qui n'a pas de `sortValue`.
    [[tag]] = presentation["arbre"]["noeuds"][0]["etiquettes"]
    assert (tag["ref"], tag["valeur"]) == ("chaine/VEL", None)
    colored["etiquettes"][0]["couleur_par"] = "inconnue"
    refused = await api_space.client.put(
        f"{base}/types/chaine/presentations", json={"presentations": [colored]}
    )
    assert (refused.status_code, refused.json()["error"]) == (
        400,
        "carto_presentation_color_by_unknown",
    )


# --- Treemap (ticket faf9d73f) ---------------------------------------------------------------

# Mêmes objets que l'arbre ; les sous-étapes portent un `sortValue` (12, « 3.5 », -4) pour
# la taille selon une propriété ; l'assortiment (S2) est supportée par 7 applications.
SIZE_FILES: dict[str, str] = {
    **TREE_FILES,
    **dict(
        [
            _object("etape", "S1", "Mise en rayon", "proprietes:\n  sortValue: 12\n"),
            _object("etape", "S2", "Assortiment", "proprietes:\n  sortValue: '3.5'\n"),
            _object("etape", "S3", "Photos", "proprietes:\n  sortValue: -4\n"),
        ]
    ),
}


@pytest.fixture
def size_space(tmp_path: Path) -> Any:
    for path, text in SIZE_FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return read_cartographie(tmp_path)


def _sizes(node: dict[str, Any]) -> dict[str, Any]:
    return {child["key"]: child.get("taille", "absente") for child in node["enfants"]}


def test_treemap_taille_selon_le_nombre_d_objets_relies(size_space: Any) -> None:
    """Critère 1 : deux niveaux ; la taille d'un bloc du deuxième niveau est le nombre
    d'objets qui lui sont reliés par la relation réglée ; le premier niveau n'en porte
    pas (l'écran fait la somme)."""
    size = Size("nombre", "supporte", "entrantes", ("application",))
    item = Presentation("treemap", "compose", order="ordre", size=size)
    assert item.tree_depth == 2
    tree = build_tree(size_space, "chaine/VEL", item)
    catalogue = tree["noeuds"][0]
    assert "taille" not in catalogue
    assert _sizes(catalogue) == {"S2": 7.0, "S3": 0.0, "S1": 0.0}
    assert all(c["enfants"] == [] for c in catalogue["enfants"])


def test_treemap_taille_selon_une_propriete(size_space: Any) -> None:
    """Critère 2 et valeurs invalides : la valeur numérique de la propriété (un texte qui
    est un nombre compte) ; négative, absente ou non numérique : sans valeur (None)."""
    item = Presentation(
        "treemap", "compose", order="ordre", size=Size("propriete", property="sortValue")
    )
    tree = build_tree(size_space, "chaine/VEL", item)
    assert _sizes(tree["noeuds"][0]) == {"S2": 3.5, "S3": None, "S1": 12.0}
    assert _sizes(tree["noeuds"][1]) == {"X": None, "S4": None}
    # Critère 3 : sans critère de taille, aucune taille (blocs égaux à l'écran).
    plain = build_tree(size_space, "chaine/VEL", Presentation("treemap", "compose"))
    assert set(_sizes(plain["noeuds"][0]).values()) == {"absente"}


def test_treemap_reglage(root: Path) -> None:
    """Réglage et contrôles (critère 6) : taille écrite et relue, texte d'un bloc sans
    valeur ; critère inconnu, relation, sens, type inconnus ; propriété absente des types
    montrés ou non numérique dans leur schéma."""
    count = Presentation(
        "treemap",
        "compose",
        size=Size("nombre", "compose", "entrantes", ("chaine",)),
        empty_text="À outiller",
    )
    save_presentations(root, "chaine", [count])
    assert read_cartographie(root).presentations["chaine"] == [count]
    assert count.payload()["taille"] == {
        "selon": "nombre",
        "relation": "compose",
        "sens": "entrantes",
        "objets": ["chaine"],
    }
    assert count.payload()["texte_sans_valeur"] == "À outiller"
    assert "profondeur" not in count.payload() and "texte_sans_etiquette" not in count.payload()
    by_property = Presentation("treemap", "compose", size=Size("propriete", property="sortValue"))
    save_presentations(root, "chaine", [by_property])
    assert read_cartographie(root).presentations["chaine"] == [by_property]
    assert by_property.payload()["taille"] == {"selon": "propriete", "propriete": "sortValue"}
    assert "taille" not in Presentation("chevrons", "compose", size=count.size).payload()
    # Une propriété texte des étapes, pour le refus « non numérique ».
    (root / "cartographie/types/etape.schema.yaml").write_text(
        "title: Étape\nx-archimate: ValueStream\ntype: object\n"
        "properties:\n  sortValue:\n    type: integer\n  libelle:\n    type: string\n",
        encoding="utf-8",
    )
    refused = [
        (Size("poids"), "presentation_size_unknown"),
        (Size("nombre", "inconnue"), "presentation_relation_unknown"),
        (Size("nombre", "compose", "partout"), "presentation_direction_unknown"),
        (Size("nombre", "compose", objects=("inconnu",)), "presentation_object_type_unknown"),
        (Size("propriete", property="inconnue"), "presentation_size_property_unknown"),
        (Size("propriete", property="libelle"), "presentation_size_property_not_numeric"),
    ]
    for bad, code in refused:
        with pytest.raises(CartographieError) as exc:
            save_presentations(root, "chaine", [Presentation("treemap", "compose", size=bad)])
        assert exc.value.code == code
        assert exc.value.detail["rank"] == 1
    with pytest.raises(CartographieError) as exc:
        save_presentations(
            root, "chaine", [Presentation("treemap", "compose", empty_text="x" * 81)]
        )
    assert exc.value.code == "presentation_empty_text_too_long"
    with pytest.raises(CartographieError):
        parse_presentations(
            {"presentations": [{"format": "treemap", "relation": "compose", "taille": "nombre"}]}
        )


async def test_treemap_par_l_api(api_space: ApiSpace) -> None:
    """La taille se règle par l'API ; la fiche reçoit l'arbre avec les tailles et le
    critère en clair."""
    base = f"{api_space.base}/cartographie"
    treemap = {
        "format": "treemap",
        "relation": "compose",
        "taille": {"selon": "nombre", "relation": "compose", "sens": "entrantes"},
        "texte_sans_valeur": "  À outiller ",
    }
    saved = await api_space.client.put(
        f"{base}/types/chaine/presentations", json={"presentations": [treemap]}
    )
    assert saved.status_code == 200, saved.text
    [stored] = saved.json()["presentations"]
    assert stored["taille"] == {"selon": "nombre", "relation": "compose", "sens": "entrantes"}
    assert stored["texte_sans_valeur"] == "À outiller"
    detail = (await api_space.client.get(f"{base}/objets/chaine/VEL")).json()
    [presentation] = detail["presentations"]
    assert presentation["size_title"] == "Compose"
    # Les étapes n'ont pas de sous-étapes ici : pas de deuxième niveau.
    assert [n["key"] for n in presentation["arbre"]["noeuds"]] == ["E2", "E1"]
    treemap["taille"] = {"selon": "propriete", "propriete": "inconnue"}
    refused = await api_space.client.put(
        f"{base}/types/chaine/presentations", json={"presentations": [treemap]}
    )
    assert (refused.status_code, refused.json()["error"]) == (
        400,
        "carto_presentation_size_property_unknown",
    )


# --- Treemap : couleur des blocs (ticket 9c0553e1) -------------------------------------------


def test_treemap_couleur_des_blocs(size_space: Any, tmp_path: Path) -> None:
    """Critère 1 : chaque bloc du deuxième niveau porte la valeur de la propriété ; les
    couleurs suivent la même règle que les étiquettes (ordre de l'enum, puis hors enum).
    Le premier niveau reste neutre (pas de valeur)."""
    (tmp_path / "cartographie/types/etape.schema.yaml").write_text(
        "title: Étape\nx-archimate: ValueStream\ntype: object\nproperties:\n"
        "  sortValue:\n    type: integer\n"
        "  criticite:\n    type: string\n    title: Criticité\n    enum: [Gold, Silver, Bronze]\n",
        encoding="utf-8",
    )
    for key, name, value in (
        ("S1", "Mise en rayon", "Bronze"),
        ("S2", "Assortiment", "Gold"),
        ("S4", "Remboursement", "Platine"),
    ):
        path, text = _object("etape", key, name, f"proprietes:\n  criticite: {value}\n")
        (tmp_path / path).write_text(text, encoding="utf-8")
    space = read_cartographie(tmp_path)
    item = Presentation("treemap", "compose", order="ordre", color_by="criticite")
    tree = build_tree(space, "chaine/VEL", item)
    catalogue = tree["noeuds"][0]
    assert "valeur" not in catalogue
    assert {c["key"]: c["valeur"] for c in catalogue["enfants"]} == {
        "S2": "Gold",
        "S3": None,
        "S1": "Bronze",
    }
    assert node_color_scale(space, item, tree) == {
        "propriete": "criticite",
        "titre": "Criticité",
        "valeurs": ["Gold", "Silver", "Bronze", "Platine"],
        "ordinal": 3,
    }
    # Critère 2 : sans couleur réglée, pas de valeur.
    plain = build_tree(space, "chaine/VEL", Presentation("treemap", "compose"))
    assert "valeur" not in plain["noeuds"][0]["enfants"][0]


def test_treemap_couleur_reglage(root: Path) -> None:
    """`couleur_par` écrite pour un treemap seulement ; propriété absente des types
    montrés : refus nommé avec le rang."""
    item = Presentation("treemap", "compose", color_by="sortValue")
    save_presentations(root, "chaine", [item])
    assert read_cartographie(root).presentations["chaine"] == [item]
    assert item.payload()["couleur_par"] == "sortValue"
    assert "couleur_par" not in Presentation("chevrons", "compose", color_by="x").payload()
    for bad in (
        Presentation("treemap", "compose", color_by="inconnue"),
        Presentation("treemap", "compose", objects=("chaine",), color_by="sortValue"),
    ):
        with pytest.raises(CartographieError) as exc:
            save_presentations(root, "chaine", [bad])
        assert (exc.value.code, exc.value.detail) == (
            "presentation_color_by_unknown",
            {"rank": 1, "property": bad.color_by},
        )
