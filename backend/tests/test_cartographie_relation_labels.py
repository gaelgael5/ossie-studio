"""Étiquettes des liens d'un type de relation dans les diagrammes ArchiMate (ticket
docflow 159bdc09) : réglées dans le fichier d'extension du type, envoyées au composant
urban-archimate 0.2.1 sous `x-etiquettes`, positions gardées dans le graphique."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.diagram import dump_graphic, parse_graphic
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.labels import TypeLabel, kept_labels, parse_labels
from ossie_studio.cartographie.model import parse_type, type_path
from ossie_studio.cartographie.space import read_cartographie, save_labels, save_type
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_cartographie_model_connect import FILES

INTERFACE = (
    "title: Interface\nx-archimate: Flow\ntype: object\n"
    "properties:\n  protocole:\n    type: string\n  frequence:\n    type: string\n"
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    files = {**FILES, type_path("interface"): INTERFACE}
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return tmp_path


def test_les_etiquettes_vont_au_composant_pas_dans_le_schema(root: Path) -> None:
    """Nom puis protocole en couleur, et un texte fixe : `x-etiquettes` dans le schéma
    envoyé au composant ; le schéma écrit du type n'est pas touché."""
    before = (root / type_path("interface")).read_text(encoding="utf-8")
    labels = [
        TypeLabel("$.nom"),
        TypeLabel("$.proprietes.protocole", "#0b6e6a"),
        TypeLabel("flux applicatif"),
    ]
    save_labels(root, "interface", labels)
    space = read_cartographie(root)
    assert space.labels["interface"] == labels
    assert space.component_type("interface")["x-etiquettes"] == [
        {"valeur": "$.nom"},
        {"valeur": "$.proprietes.protocole", "couleur": "#0b6e6a"},
        {"valeur": "flux applicatif"},
    ]
    assert (root / type_path("interface")).read_text(encoding="utf-8") == before
    assert "x-etiquettes" not in space.types["interface"].document()
    # Sans étiquette : rien n'est ajouté (le composant affiche le nom de la relation).
    assert "x-etiquettes" not in space.component_type("flux")
    # Liste vide : la section disparaît.
    save_labels(root, "interface", [])
    assert "interface" not in read_cartographie(root).labels


@pytest.mark.parametrize(
    ("slug", "labels", "code"),
    [
        ("application", [TypeLabel("$.nom")], "label_not_relation"),
        ("interface", [TypeLabel("$.proprietes.inconnue")], "label_property_unknown"),
        ("interface", [TypeLabel("$.source.nom")], "label_path_invalid"),
        ("interface", [TypeLabel("  ")], "label_value_empty"),
        ("interface", [TypeLabel("$.nom", "rouge")], "label_color_invalid"),
        ("interface", [TypeLabel("$.nom")] * 11, "label_too_many"),
        ("interface", [TypeLabel("$.nom", background="jaune")], "label_background_invalid"),
        ("interface", [TypeLabel("$.nom", margin_top=201)], "label_margin_invalid"),
        ("interface", [TypeLabel("$.nom", margin_bottom=-1)], "label_margin_invalid"),
        ("interface", [TypeLabel("$.nom", width=39)], "label_width_invalid"),
        ("interface", [TypeLabel("$.nom", width=601)], "label_width_invalid"),
    ],
)
def test_refus_nommes(root: Path, slug: str, labels: list[TypeLabel], code: str) -> None:
    with pytest.raises(CartographieError) as exc:
        save_labels(root, slug, labels)
    assert exc.value.code == code


def test_une_propriete_retiree_emporte_ses_etiquettes(root: Path) -> None:
    save_labels(root, "interface", [TypeLabel("$.proprietes.protocole"), TypeLabel("$.nom")])
    ctype = parse_type("interface", INTERFACE)
    ctype.properties.pop("protocole")
    save_type(root, ctype, create=False)
    assert read_cartographie(root).labels["interface"] == [TypeLabel("$.nom")]


def test_une_propriete_renommee_garde_ses_etiquettes() -> None:
    labels = [TypeLabel("$.proprietes.protocole", "#112233"), TypeLabel("$.cle")]
    assert kept_labels(labels, {"protocole": "canal"}, {"canal"}) == [
        TypeLabel("$.proprietes.canal", "#112233"),
        TypeLabel("$.cle"),
    ]
    with pytest.raises(CartographieError):
        parse_labels({"etiquettes": [{"couleur": "#000000"}]})


def test_fond_et_marges_vont_au_composant(root: Path) -> None:
    """Ticket bc74019b (Gael : « je veux pouvoir choisir une couleur de fond … mettre
    une marge en pixel soit sur le top soit sur le bas ») : `fond`, `marge_haute`,
    `marge_basse` sont rangés avec l'étiquette et transmis tels quels à urban-archimate
    0.2.3 ; une marge nulle n'est pas écrite. Ils suivent la propriété renommée."""
    labels = [
        TypeLabel("$.nom", "#112233", background="#ffee00", margin_top=4),
        TypeLabel("$.proprietes.protocole", margin_bottom=12),
        TypeLabel("$.cle", margin_top=0),
    ]
    save_labels(root, "interface", labels)
    space = read_cartographie(root)
    assert space.labels["interface"] == labels
    assert space.component_type("interface")["x-etiquettes"] == [
        {"valeur": "$.nom", "couleur": "#112233", "fond": "#ffee00", "marge_haute": 4},
        {"valeur": "$.proprietes.protocole", "marge_basse": 12},
        {"valeur": "$.cle"},
    ]
    assert kept_labels(labels[1:2], {"protocole": "canal"}, {"canal"}) == [
        TypeLabel("$.proprietes.canal", margin_bottom=12)
    ]
    with pytest.raises(CartographieError):
        parse_labels({"etiquettes": [{"valeur": "$.nom", "marge_haute": "beaucoup"}]})


def test_largeur_va_au_composant(root: Path) -> None:
    """Ticket 4500481f (Gael : « j'aimerais bien pouvoir allonger les étiquettes ») :
    `largeur` (40 à 600 px) rangée avec l'étiquette et transmise telle quelle à
    urban-archimate 0.2.4 ; absente, elle n'est pas écrite (90 px du composant)."""
    labels = [TypeLabel("$.nom", width=250), TypeLabel("$.cle")]
    save_labels(root, "interface", labels)
    space = read_cartographie(root)
    assert space.labels["interface"] == labels
    assert space.component_type("interface")["x-etiquettes"] == [
        {"valeur": "$.nom", "largeur": 250},
        {"valeur": "$.cle"},
    ]


def test_le_graphique_garde_la_position_des_etiquettes_suivantes() -> None:
    """Le schéma livré avec urban-archimate 0.2.1 oublie `libelles` (ticket
    urban-archimate 7cbe2459) : Ossie l'accepte et le réécrit, rangs dans l'ordre."""
    text = (
        "vues:\n  V1:\n    connexions:\n      c1:\n"
        "        libelle: {position: 0.5, dx: 0, dy: -12}\n"
        "        libelles:\n"
        "          '2': {dx: 4, dy: 30}\n"
        "          '1': {position: 0.3, dy: 14}\n"
    )
    geo = parse_graphic(text).views["V1"].connections["c1"]
    assert set(geo["libelles"]) == {"1", "2"}
    again = parse_graphic(dump_graphic(parse_graphic(text))).views["V1"].connections["c1"]
    assert list(again["libelles"]) == ["1", "2"]
    assert again["libelles"]["1"] == {"position": 0.3, "dy": 14}
    with pytest.raises(CartographieError):
        parse_graphic(text.replace("'2':", "'0':"))


def test_le_graphique_garde_la_largeur_posee_a_la_souris() -> None:
    """urban-archimate 0.2.4 range la largeur d'une étiquette élargie à la souris avec sa
    position (ticket 4500481f) : relue, réécrite, dans l'ordre du contrat."""
    text = (
        "vues:\n  V1:\n    connexions:\n      c1:\n"
        "        libelle: {largeur: 260, position: 0.5, dy: -12}\n"
        "        libelles:\n"
        "          '1': {largeur: 180}\n"
    )
    again = parse_graphic(dump_graphic(parse_graphic(text))).views["V1"].connections["c1"]
    assert again["libelle"] == {"position": 0.5, "dy": -12, "largeur": 260}
    assert list(again["libelle"]) == ["position", "dy", "largeur"]
    assert again["libelles"]["1"] == {"largeur": 180}


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    return space


async def test_par_l_api(api_space: ApiSpace) -> None:
    """Le réglage s'enregistre dans le brouillon, se relit dans le détail du type et
    arrive au composant (pose d'une relation dans un modèle)."""
    base = f"{api_space.base}/cartographie"
    saved = await api_space.client.put(
        f"{base}/types/flux/etiquettes",
        json={
            "labels": [
                {"valeur": "$.nom", "fond": "#FFEE00", "marge_basse": 6},
                {"valeur": "$.cle", "couleur": "#AA0000", "marge_haute": 3},
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    expected = [
        {"valeur": "$.nom", "fond": "#ffee00", "marge_basse": 6},
        {"valeur": "$.cle", "couleur": "#aa0000", "marge_haute": 3},
    ]
    assert saved.json()["labels"] == expected
    detail = await api_space.client.get(f"{base}/types/flux")
    assert detail.json()["labels"] == saved.json()["labels"]
    assert "x-etiquettes" not in detail.json()["document"]
    drop = await api_space.client.get(
        f"{base}/modeles/boutique-applicatif/pose/flux/REL-MAGASIN-CAISSE"
    )
    assert drop.status_code == 200, drop.text
    assert drop.json()["schemaType"]["data"]["x-etiquettes"] == saved.json()["labels"]
    refused = await api_space.client.put(
        f"{base}/types/application/etiquettes", json={"labels": [{"valeur": "$.nom"}]}
    )
    assert (refused.status_code, refused.json()["error"]) == (400, "carto_label_not_relation")
