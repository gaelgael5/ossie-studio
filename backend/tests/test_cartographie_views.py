"""Vues des relations dans la fiche des objets d'un type (ticket docflow 9dcdab3d) :
section `vues` du fichier d'extension, à côté des présentations ; un format inconnu est
ignoré dans la fiche et conservé à l'écriture."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from ossie_studio.cartographie import view_data, views
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.presentations import Presentation
from ossie_studio.cartographie.space import read_cartographie, save_presentations, save_views
from ossie_studio.cartographie.view_data import object_views
from ossie_studio.cartographie.views import View, parse_views, view_from_entry
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

FILES: dict[str, str] = {
    "cartographie/types/chaine.schema.yaml": "title: Chaîne de valeur\nx-archimate: ValueStream\n",
    "cartographie/types/etape.schema.yaml": "title: Étape\nx-archimate: ValueStream\n",
    "cartographie/types/compose.schema.yaml": "title: Compose\nx-archimate: Composition\n",
    "cartographie/objets/chaine/vel.yaml": "cle: VEL\ntype: chaine\nnom: Vente en ligne\n",
    "cartographie/objets/etape/e1.yaml": "cle: E1\ntype: etape\nnom: Catalogue\n",
    "cartographie/objets/compose/c1.yaml": (
        "cle: C1\ntype: compose\nnom: C1\nsource: chaine/VEL\ncible: etape/E1\n"
    ),
}

# Un format inconnu (jamais livré) : lu, ignoré dans la fiche, conservé à l'écriture.
UNKNOWN = {"format": "radar", "titre": "Radar", "axes": [{"relation": "compose"}]}


def _write(root: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")


def _extend(root: Path) -> dict[str, Any]:
    path = root / "cartographie/types/chaine.extend.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _write(tmp_path, FILES)
    return tmp_path


def test_sans_vues_rien_ne_change(root: Path) -> None:
    """Critère 1 : sans section `vues`, aucune vue, ni dans le type ni dans la fiche."""
    space = read_cartographie(root)
    assert space.views == {}
    assert object_views(space, "chaine/VEL", "chaine") == []


def test_format_inconnu_ignore_dans_la_fiche_et_conserve(root: Path) -> None:
    """Critère 2 : une vue d'un format inconnu se lit sans erreur, n'est pas envoyée avec
    la fiche, et se conserve à l'enregistrement si elle revient telle quelle ; une
    nouvelle entrée d'un format inconnu est refusée."""
    _write(root, {"cartographie/types/chaine.extend.yaml": yaml.safe_dump({"vues": [UNKNOWN]})})
    space = read_cartographie(root)
    assert space.views["chaine"] == [view_from_entry(UNKNOWN)]
    assert object_views(space, "chaine/VEL", "chaine") == []
    save_views(root, "chaine", [view_from_entry(UNKNOWN)])
    assert _extend(root)["vues"] == [UNKNOWN]
    with pytest.raises(CartographieError) as exc:
        save_views(root, "chaine", [view_from_entry({**UNKNOWN, "axes": []})])
    assert (exc.value.code, exc.value.detail) == (
        "view_format_unknown",
        {"rank": 1, "format": "radar"},
    )


def test_controles_communs(root: Path) -> None:
    """Critère 3 et contrôles : 5 vues au plus, titre de 80 caractères au plus, pas sur un
    type de relation ; liste vide : section retirée."""
    _write(root, {"cartographie/types/chaine.extend.yaml": yaml.safe_dump({"vues": [UNKNOWN]})})
    with pytest.raises(CartographieError) as exc:
        save_views(root, "chaine", [view_from_entry(UNKNOWN)] * 6)
    assert (exc.value.code, exc.value.detail) == ("view_too_many", {"max": 5})
    with pytest.raises(CartographieError) as exc:
        save_views(root, "chaine", [View("radar", "x" * 81, UNKNOWN)])
    assert (exc.value.code, exc.value.detail) == ("view_title_too_long", {"rank": 1, "max": 80})
    with pytest.raises(CartographieError) as exc:
        save_views(root, "compose", [])
    assert exc.value.code == "view_on_relation"
    save_views(root, "chaine", [])
    assert "vues" not in _extend(root)


def test_vues_et_presentations_independantes(root: Path) -> None:
    """Critère 5 : enregistrer les vues ne touche pas aux présentations, et l'inverse."""
    presentation = Presentation("chevrons", "compose")
    save_presentations(root, "chaine", [presentation])
    _write(
        root,
        {
            "cartographie/types/chaine.extend.yaml": yaml.safe_dump(
                {**_extend(root), "vues": [UNKNOWN]}
            )
        },
    )
    save_views(root, "chaine", [view_from_entry(UNKNOWN)])
    save_presentations(root, "chaine", [presentation])
    space = read_cartographie(root)
    assert space.presentations["chaine"] == [presentation]
    assert space.views["chaine"] == [view_from_entry(UNKNOWN)]


def test_section_illisible() -> None:
    with pytest.raises(CartographieError):
        parse_views({"vues": "matrice"})
    with pytest.raises(CartographieError):
        parse_views({"vues": [{"titre": "sans format"}]})


def test_un_format_livre_controle_et_donnees(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Le registre des formats : un format livré a son contrôle, et ses données arrivent
    avec la fiche, dans l'ordre réglé, après l'entrée."""

    def check(view: View, rank: int, context: views.ViewContext) -> None:
        if view.entry.get("relation") not in context.relation_types:
            raise CartographieError("view_relation_unknown", status=400, rank=rank)

    monkeypatch.setitem(views.VIEW_CHECKS, "essai", check)
    monkeypatch.setitem(view_data.VIEW_BUILDERS, "essai", lambda space, ref, view: {"objet": ref})
    good = view_from_entry({"format": "essai", "titre": " Essai ", "relation": "compose"})
    save_views(root, "chaine", [good])
    assert _extend(root)["vues"] == [{"format": "essai", "titre": "Essai", "relation": "compose"}]
    space = read_cartographie(root)
    assert object_views(space, "chaine/VEL", "chaine") == [
        {"format": "essai", "titre": "Essai", "relation": "compose", "objet": "chaine/VEL"}
    ]
    with pytest.raises(CartographieError) as exc:
        save_views(root, "chaine", [good, view_from_entry({"format": "essai", "relation": "x"})])
    assert (exc.value.code, exc.value.detail) == ("view_relation_unknown", {"rank": 2})


@pytest.fixture
async def api_space(app: Any, client: Any, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {**FILES, "cartographie/types/chaine.extend.yaml": yaml.safe_dump({"vues": [UNKNOWN]})},
    )
    return space


async def test_par_l_api(api_space: ApiSpace) -> None:
    """Le type rend ses vues (formats inconnus compris) ; la fiche n'envoie que les
    formats livrés ; l'enregistrement conserve une entrée inchangée et refuse un format
    inconnu nouveau."""
    base = f"{api_space.base}/cartographie"
    typ = (await api_space.client.get(f"{base}/types/chaine")).json()
    assert typ["vues"] == [UNKNOWN]
    detail = (await api_space.client.get(f"{base}/objets/chaine/VEL")).json()
    assert detail["vues"] == []
    saved = await api_space.client.put(f"{base}/types/chaine/vues", json={"vues": [UNKNOWN]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["vues"] == [UNKNOWN]
    refused = await api_space.client.put(
        f"{base}/types/chaine/vues", json={"vues": [{"format": "boussole"}]}
    )
    assert (refused.status_code, refused.json()["error"]) == (400, "carto_view_format_unknown")


# --- Matrice, mode Couverture (ticket a6024b5f) ----------------------------------------------


def _obj(type_slug: str, key: str, name: str, extra: str = "") -> tuple[str, str]:
    return (
        f"cartographie/objets/{type_slug}/{key.lower()}.yaml",
        f"cle: {key}\ntype: {type_slug}\nnom: {name}\n{extra}",
    )


def _rel(type_slug: str, key: str, source: str, target: str, name: str = "") -> tuple[str, str]:
    return _obj(type_slug, key, name or key, f"source: {source}\ncible: {target}\n")


# La chaîne VEL se compose de deux étapes, qui se composent de sous-capacités ; des
# applications les supportent (Paie deux fois Mise en rayon) ; Archive ne supporte rien.
MATRIX_FILES: dict[str, str] = {
    **FILES,
    **dict(
        [
            (
                "cartographie/types/application.schema.yaml",
                "title: Application\nx-archimate: ApplicationComponent\n",
            ),
            ("cartographie/types/supporte.schema.yaml", "title: Supporte\nx-archimate: Serving\n"),
            _obj("etape", "E2", "Caisse"),
            _obj("etape", "S1", "Mise en rayon"),
            _obj("etape", "S2", "Assortiment"),
            _obj("etape", "S3", "Tickets"),
            _rel("compose", "C2", "chaine/VEL", "etape/E2"),
            _rel("compose", "C11", "etape/E1", "etape/S1"),
            _rel("compose", "C12", "etape/E1", "etape/S2"),
            _rel("compose", "C21", "etape/E2", "etape/S3"),
            _obj("application", "PAIE", "Paie"),
            _obj("application", "CRM", "CRM"),
            _obj("application", "ARCH", "Archive"),
            _rel("supporte", "P1", "application/PAIE", "etape/S1", "calcul"),
            _rel("supporte", "P2", "application/PAIE", "etape/S1", "contrôle"),
            _rel("supporte", "P3", "application/CRM", "etape/S2"),
            _rel("supporte", "P4", "application/CRM", "etape/S3"),
        ]
    ),
}

COVERAGE = {
    "format": "matrice",
    "titre": "Couverture applicative",
    "mode": "couverture",
    "lignes": {"relation": "compose", "sens": "sortantes", "profondeur": 2},
    "colonnes": {"relation": "supporte", "sens": "entrantes", "objets": ["application"]},
}


def test_matrice_couverture_lignes_groupees_et_cases(tmp_path: Path) -> None:
    """Critères 1 et 2 : sous-capacités groupées par étape en lignes (par nom), applications
    en colonnes (par nom, seulement celles qui ont une case), une case par couple avec les
    relations comptées."""
    _write(tmp_path, MATRIX_FILES)
    save_views(tmp_path, "chaine", [view_from_entry(COVERAGE)])
    space = read_cartographie(tmp_path)
    [view] = object_views(space, "chaine/VEL", "chaine")
    matrix = view["matrice"]
    assert [g["name"] for g in matrix["groupes"]] == ["Caisse", "Catalogue"]
    assert [(r["name"], r["groupe"]) for r in matrix["lignes"]] == [
        ("Tickets", 0),
        ("Assortiment", 1),
        ("Mise en rayon", 1),
    ]
    # Archive ne supporte aucune sous-capacité : pas de colonne.
    assert [c["name"] for c in matrix["colonnes"]] == ["CRM", "Paie"]
    cells = {(c["ligne"], c["colonne"]): c["relations"] for c in matrix["cases"]}
    assert set(cells) == {(0, 0), (1, 0), (2, 1)}
    assert [(r["ref"], r["label"]) for r in cells[(2, 1)]] == [
        ("supporte/P1", "calcul"),
        ("supporte/P2", "contrôle"),
    ]
    assert matrix["tronque"] is False
    # Profondeur 1 : les étapes en lignes, aucune application ne les supporte directement.
    flat = {**COVERAGE, "lignes": {**COVERAGE["lignes"], "profondeur": 1}}
    save_views(tmp_path, "chaine", [view_from_entry(flat)])
    [view] = object_views(read_cartographie(tmp_path), "chaine/VEL", "chaine")
    assert [(r["name"], r["groupe"]) for r in view["matrice"]["lignes"]] == [
        ("Caisse", None),
        ("Catalogue", None),
    ]
    assert view["matrice"]["colonnes"] == [] and view["matrice"]["cases"] == []


def test_matrice_tronquee_a_50(tmp_path: Path) -> None:
    """Critère 4 : 60 lignes → les 50 premières, et la mention."""
    many = dict(
        [_obj("etape", f"X{i:02d}", f"Étape {i:02d}") for i in range(60)]
        + [_rel("compose", f"CX{i:02d}", "chaine/VEL", f"etape/X{i:02d}") for i in range(60)]
    )
    _write(tmp_path, {**MATRIX_FILES, **many})
    flat = {**COVERAGE, "lignes": {"relation": "compose", "sens": "sortantes", "profondeur": 1}}
    save_views(tmp_path, "chaine", [view_from_entry(flat)])
    [view] = object_views(read_cartographie(tmp_path), "chaine/VEL", "chaine")
    assert len(view["matrice"]["lignes"]) == 50 and view["matrice"]["tronque"] is True


@pytest.mark.parametrize(
    ("patch", "code"),
    [
        ({"mode": "radar"}, "view_mode_unknown"),
        ({"lignes": "compose"}, "view_entry_invalid"),
        ({"lignes": {"relation": "inconnue"}}, "view_relation_unknown"),
        ({"colonnes": {"relation": "supporte", "sens": "partout"}}, "view_direction_unknown"),
        (
            {"colonnes": {"relation": "supporte", "sens": "entrantes", "objets": ["inconnu"]}},
            "view_object_type_unknown",
        ),
        ({"lignes": {"relation": "compose", "profondeur": 3}}, "view_depth_invalid"),
    ],
)
def test_matrice_refus_nommes(tmp_path: Path, patch: dict[str, Any], code: str) -> None:
    _write(tmp_path, MATRIX_FILES)
    with pytest.raises(CartographieError) as exc:
        save_views(tmp_path, "chaine", [view_from_entry({**COVERAGE, **patch})])
    assert exc.value.code == code
    assert exc.value.detail["rank"] == 1


# --- Matrice, mode Échanges (ticket 1581831e) ------------------------------------------------

# Le portail client communique avec le paiement (3 fois), qui lui répond (1) ; le CRM
# appelle le portail et la facturation ; le portail alimente la facturation.
EXCHANGE_FILES: dict[str, str] = {
    **FILES,
    **dict(
        [
            (
                "cartographie/types/application.schema.yaml",
                "title: Application\nx-archimate: ApplicationComponent\n",
            ),
            ("cartographie/types/communique.schema.yaml", "title: Communique\nx-archimate: Flow\n"),
            _obj("application", "PORT", "Portail client"),
            _obj("application", "PAY", "Paiement"),
            _obj("application", "CRM", "CRM"),
            _obj("application", "FACT", "Facturation"),
            _rel("communique", "F1", "application/PORT", "application/PAY", "autorisation"),
            _rel("communique", "F2", "application/PORT", "application/PAY", "capture"),
            _rel("communique", "F3", "application/PORT", "application/PAY", "remboursement"),
            _rel("communique", "F4", "application/PAY", "application/PORT", "statut"),
            _rel("communique", "F5", "application/CRM", "application/PORT"),
            _rel("communique", "F6", "application/PORT", "application/FACT"),
            _rel("communique", "F7", "application/CRM", "application/FACT"),
        ]
    ),
}

EXCHANGES = {
    "format": "matrice",
    "mode": "echanges",
    "voisins": {"relation": "communique"},
}


def _cells(view: dict[str, Any]) -> dict[tuple[int, int], int]:
    return {(c["ligne"], c["colonne"]): len(c["relations"]) for c in view["matrice"]["cases"]}


def test_matrice_echanges_objet_puis_voisins(tmp_path: Path) -> None:
    """Critères 1 et 2 : l'objet en premier puis ses voisins (les deux sens par défaut),
    par nom ; une case compte les relations de la source (ligne) vers la cible
    (colonne), entre voisins comprises ; pas de diagonale."""
    _write(tmp_path, EXCHANGE_FILES)
    save_views(tmp_path, "application", [view_from_entry(EXCHANGES)])
    [view] = object_views(read_cartographie(tmp_path), "application/PORT", "application")
    names = [r["name"] for r in view["matrice"]["lignes"]]
    assert names == ["Portail client", "CRM", "Facturation", "Paiement"]
    assert [c["name"] for c in view["matrice"]["colonnes"]] == names
    assert _cells(view) == {(0, 3): 3, (3, 0): 1, (1, 0): 1, (0, 2): 1, (1, 2): 1}
    [cell] = [c for c in view["matrice"]["cases"] if (c["ligne"], c["colonne"]) == (0, 3)]
    assert [r["label"] for r in cell["relations"]] == ["autorisation", "capture", "remboursement"]
    # Un seul sens : les voisins vers qui le portail communique.
    outgoing = {**EXCHANGES, "voisins": {"relation": "communique", "sens": "sortantes"}}
    save_views(tmp_path, "application", [view_from_entry(outgoing)])
    [view] = object_views(read_cartographie(tmp_path), "application/PORT", "application")
    assert [r["name"] for r in view["matrice"]["lignes"]] == [
        "Portail client",
        "Facturation",
        "Paiement",
    ]


def test_matrice_echanges_tronquee(tmp_path: Path) -> None:
    """Critère 4 : 70 voisins → 50 objets en tout, et la mention."""
    many = dict(
        [_obj("application", f"N{i:02d}", f"Voisin {i:02d}") for i in range(70)]
        + [
            _rel("communique", f"G{i:02d}", "application/PORT", f"application/N{i:02d}")
            for i in range(70)
        ]
    )
    _write(tmp_path, {**EXCHANGE_FILES, **many})
    save_views(tmp_path, "application", [view_from_entry(EXCHANGES)])
    [view] = object_views(read_cartographie(tmp_path), "application/PORT", "application")
    assert len(view["matrice"]["lignes"]) == 50 and view["matrice"]["tronque"] is True


def test_matrice_echanges_refus(tmp_path: Path) -> None:
    _write(tmp_path, EXCHANGE_FILES)
    for bad, code in (
        ({"format": "matrice", "mode": "echanges"}, "view_entry_invalid"),
        (
            {**EXCHANGES, "voisins": {"relation": "communique", "sens": "partout"}},
            "view_direction_unknown",
        ),
        ({**EXCHANGES, "voisins": {"relation": "inconnue"}}, "view_relation_unknown"),
    ):
        with pytest.raises(CartographieError) as exc:
            save_views(tmp_path, "application", [view_from_entry(bad)])
        assert exc.value.code == code


# --- Matrice, présence seule (ticket eebf3bda) -----------------------------------------------


def test_matrice_presence_seule(tmp_path: Path) -> None:
    """Un booléen, écrit tel quel, dans les deux modes ; les cases gardent leurs relations
    (l'écran montre une coche) ; une valeur non booléenne est refusée."""
    _write(tmp_path, EXCHANGE_FILES)
    entry = {**EXCHANGES, "presence_seule": True}
    save_views(tmp_path, "application", [view_from_entry(entry)])
    [view] = object_views(read_cartographie(tmp_path), "application/PORT", "application")
    assert view["presence_seule"] is True
    assert _cells(view)[(0, 3)] == 3
    with pytest.raises(CartographieError) as exc:
        save_views(tmp_path, "application", [view_from_entry({**entry, "presence_seule": "oui"})])
    assert (exc.value.code, exc.value.detail) == (
        "view_entry_invalid",
        {"rank": 1, "key": "presence_seule"},
    )
    _write(tmp_path, MATRIX_FILES)
    save_views(tmp_path, "chaine", [view_from_entry({**COVERAGE, "presence_seule": True})])


# --- Sankey (ticket f92a7f94) ----------------------------------------------------------------

# Les échanges du portail client, avec un volume sur certaines relations (F3 et F5 sans
# volume, F4 non numérique, F6 négatif).
SANKEY_FILES: dict[str, str] = {
    **EXCHANGE_FILES,
    "cartographie/types/communique.schema.yaml": (
        "title: Communique\nx-archimate: Flow\ntype: object\nproperties:\n"
        "  volume:\n    type: number\n    title: Volume quotidien\n"
        "  protocole:\n    type: string\n"
    ),
    **dict(
        [
            _obj(
                "communique",
                "F1",
                "autorisation",
                "source: application/PORT\ncible: application/PAY\nproprietes:\n  volume: 100\n",
            ),
            _obj(
                "communique",
                "F2",
                "capture",
                "source: application/PORT\ncible: application/PAY\nproprietes:\n  volume: 50\n",
            ),
            _obj(
                "communique",
                "F4",
                "statut",
                "source: application/PAY\ncible: application/PORT\n"
                "proprietes:\n  volume: beaucoup\n",
            ),
            _obj(
                "communique",
                "F6",
                "F6",
                "source: application/PORT\ncible: application/FACT\nproprietes:\n  volume: -5\n",
            ),
        ]
    ),
}

SANKEY_VIEW = {"format": "sankey", "relation": "communique"}


def _sides(view: dict[str, Any]) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    data = view["sankey"]
    return (
        [(n["name"], n["valeur"]) for n in data["entrants"]],
        [(n["name"], n["valeur"]) for n in data["sortants"]],
    )


def test_sankey_par_nombre(tmp_path: Path) -> None:
    """Critère 1 : entrants à gauche, sortants à droite, valeur = nombre de relations,
    voisins par valeur décroissante puis par nom ; un voisin peut être des deux côtés."""
    _write(tmp_path, SANKEY_FILES)
    save_views(tmp_path, "application", [view_from_entry(SANKEY_VIEW)])
    [view] = object_views(read_cartographie(tmp_path), "application/PORT", "application")
    incoming, outgoing = _sides(view)
    assert incoming == [("CRM", 1.0), ("Paiement", 1.0)]
    assert outgoing == [("Paiement", 3.0), ("Facturation", 1.0)]
    data = view["sankey"]
    assert data["centre"]["ref"] == "application/PORT"
    assert data["sans_valeur"] == 0 and data["critere"] is None
    assert data["relation_title"] == "Communique"
    assert [r["label"] for r in data["sortants"][0]["relations"]] == [
        "autorisation",
        "capture",
        "remboursement",
    ]


def test_sankey_par_propriete(tmp_path: Path) -> None:
    """Critère 2 : valeur = somme de la propriété ; une relation sans valeur, non
    numérique ou négative compte pour 0 et est comptée à part."""
    _write(tmp_path, SANKEY_FILES)
    entry = {**SANKEY_VIEW, "epaisseur": {"selon": "propriete", "propriete": "volume"}}
    save_views(tmp_path, "application", [view_from_entry(entry)])
    [view] = object_views(read_cartographie(tmp_path), "application/PORT", "application")
    incoming, outgoing = _sides(view)
    assert outgoing == [("Paiement", 150.0), ("Facturation", 0)]
    assert incoming == [("CRM", 0), ("Paiement", 0)]
    data = view["sankey"]
    assert data["sans_valeur"] == 4
    assert data["critere"] == "Volume quotidien"
    paiement = data["sortants"][0]
    assert [(r["label"], r["valeur"]) for r in paiement["relations"]] == [
        ("autorisation", 100.0),
        ("capture", 50.0),
        ("remboursement", None),
    ]


def test_sankey_sans_relation(tmp_path: Path) -> None:
    """Critère 4 : un objet sans relation du type : deux côtés vides, pas d'erreur."""
    _write(tmp_path, {**SANKEY_FILES, **dict([_obj("application", "SEUL", "Isolé")])})
    save_views(tmp_path, "application", [view_from_entry(SANKEY_VIEW)])
    [view] = object_views(read_cartographie(tmp_path), "application/SEUL", "application")
    assert _sides(view) == ([], [])


@pytest.mark.parametrize(
    ("patch", "code"),
    [
        ({"relation": "inconnue"}, "view_relation_unknown"),
        ({"objets": ["inconnu"]}, "view_object_type_unknown"),
        ({"epaisseur": "volume"}, "view_entry_invalid"),
        ({"epaisseur": {"selon": "poids"}}, "view_thickness_unknown"),
        (
            {"epaisseur": {"selon": "propriete", "propriete": "inconnue"}},
            "view_thickness_property_unknown",
        ),
        (
            {"epaisseur": {"selon": "propriete", "propriete": "protocole"}},
            "view_thickness_property_not_numeric",
        ),
    ],
)
def test_sankey_refus_nommes(tmp_path: Path, patch: dict[str, Any], code: str) -> None:
    """Critère 5 et contrôles : refus nommés avec le rang."""
    _write(tmp_path, SANKEY_FILES)
    with pytest.raises(CartographieError) as exc:
        save_views(tmp_path, "application", [view_from_entry({**SANKEY_VIEW, **patch})])
    assert exc.value.code == code
    assert exc.value.detail["rank"] == 1


# --- Voisinage (ticket f0ac44f6) -------------------------------------------------------------

# Autour du portail (échanges ci-dessus) : la banque derrière le paiement (niveau 2), la
# compensation derrière la banque (niveau 3) ; le portail supporte une étape, elle-même
# supportée par une autre application (atteinte seulement à travers l'étape).
NEIGHBOUR_FILES: dict[str, str] = {
    **EXCHANGE_FILES,
    **dict(
        [
            ("cartographie/types/supporte.schema.yaml", "title: Supporte\nx-archimate: Serving\n"),
            _obj("application", "BANK", "Banque"),
            _obj("application", "CLEAR", "Compensation"),
            _obj("application", "APP2", "Outil métier"),
            _rel("communique", "F8", "application/PAY", "application/BANK"),
            _rel("communique", "F9", "application/BANK", "application/CLEAR"),
            _rel("supporte", "S1", "application/PORT", "etape/E1", "sert"),
            _rel("supporte", "S2", "application/APP2", "etape/E1"),
        ]
    ),
}

NEIGHBOURS = {"format": "voisinage", "relations": ["communique", "supporte"]}


def _levels(view: dict[str, Any]) -> dict[str, int]:
    return {n["name"]: n["niveau"] for n in view["voisinage"]["noeuds"]}


def test_voisinage_niveaux_et_aretes(tmp_path: Path) -> None:
    """Critères 1 et 3 : parcours en largeur dans les deux sens, toujours jusqu'à 3
    niveaux ; un objet atteint par deux chemins n'apparaît qu'une fois, au plus proche ;
    chaque arête porte son type, sa source, sa cible et son libellé."""
    _write(tmp_path, NEIGHBOUR_FILES)
    save_views(tmp_path, "application", [view_from_entry(NEIGHBOURS)])
    [view] = object_views(read_cartographie(tmp_path), "application/PORT", "application")
    assert _levels(view) == {
        "Portail client": 0,
        "Catalogue": 1,
        "CRM": 1,
        "Facturation": 1,
        "Paiement": 1,
        "Banque": 2,
        "Outil métier": 2,
        "Compensation": 3,
    }
    edges = {e["ref"]: e for e in view["voisinage"]["aretes"]}
    assert edges["supporte/S1"]["relation"] == "supporte"
    assert (edges["supporte/S1"]["source"], edges["supporte/S1"]["cible"]) == (
        "application/PORT",
        "etape/E1",
    )
    assert edges["supporte/S1"]["label"] == "sert"
    # L'arête entre deux voisins (CRM → Facturation) est là aussi.
    assert "communique/F7" in edges
    assert view["voisinage"]["relations"] == [
        {"slug": "communique", "title": "Communique"},
        {"slug": "supporte", "title": "Supporte"},
    ]
    assert view["voisinage"]["tronque_niveau"] is None


def test_voisinage_filtre_ni_affiche_ni_traverse(tmp_path: Path) -> None:
    """Critère 6 : avec le filtre Application, l'étape n'est pas gardée, et l'outil
    métier, atteint seulement à travers elle, non plus."""
    _write(tmp_path, NEIGHBOUR_FILES)
    save_views(
        tmp_path, "application", [view_from_entry({**NEIGHBOURS, "objets": ["application"]})]
    )
    [view] = object_views(read_cartographie(tmp_path), "application/PORT", "application")
    levels = _levels(view)
    assert "Catalogue" not in levels and "Outil métier" not in levels
    assert levels["Banque"] == 2


def test_voisinage_tronque_a_60(tmp_path: Path) -> None:
    """Critère 4 : 80 voisins directs → 60 objets gardés (les plus proches, puis par nom),
    et le premier niveau amputé."""
    many = dict(
        [_obj("application", f"V{i:02d}", f"Voisin {i:02d}") for i in range(80)]
        + [
            _rel("communique", f"H{i:02d}", "application/PORT", f"application/V{i:02d}")
            for i in range(80)
        ]
    )
    _write(tmp_path, {**NEIGHBOUR_FILES, **many})
    save_views(tmp_path, "application", [view_from_entry(NEIGHBOURS)])
    [view] = object_views(read_cartographie(tmp_path), "application/PORT", "application")
    assert len(view["voisinage"]["noeuds"]) == 60
    assert view["voisinage"]["tronque_niveau"] == 1
    kept = {n["ref"] for n in view["voisinage"]["noeuds"]}
    assert all(e["source"] in kept and e["cible"] in kept for e in view["voisinage"]["aretes"])


@pytest.mark.parametrize(
    ("patch", "code"),
    [
        ({"relations": []}, "view_relations_invalid"),
        ({"relations": ["communique"] * 6}, "view_relations_invalid"),
        ({"relations": ["inconnue"]}, "view_relation_unknown"),
        ({"objets": ["inconnu"]}, "view_object_type_unknown"),
        ({"profondeur": 4}, "view_depth_invalid"),
    ],
)
def test_voisinage_refus_nommes(tmp_path: Path, patch: dict[str, Any], code: str) -> None:
    _write(tmp_path, NEIGHBOUR_FILES)
    with pytest.raises(CartographieError) as exc:
        save_views(tmp_path, "application", [view_from_entry({**NEIGHBOURS, **patch})])
    assert exc.value.code == code
    assert exc.value.detail["rank"] == 1


# --- Voisinage, propagation orientée (ticket 3c8cc298) ---------------------------------------


def test_voisinage_propagation_reglage(tmp_path: Path) -> None:
    """La propagation par relation s'écrit telle quelle ; valeur inconnue ou relation
    absente de `relations` : refus nommé avec le rang."""
    _write(tmp_path, NEIGHBOUR_FILES)
    entry = {**NEIGHBOURS, "propagation": {"communique": "vers_cibles"}}
    save_views(tmp_path, "application", [view_from_entry(entry)])
    [view] = object_views(read_cartographie(tmp_path), "application/PORT", "application")
    assert view["propagation"] == {"communique": "vers_cibles"}
    for bad, code in (
        ({"communique": "partout"}, "view_propagation_unknown"),
        ({"compose": "vers_cibles"}, "view_propagation_relation"),
        ("vers_cibles", "view_entry_invalid"),
    ):
        with pytest.raises(CartographieError) as exc:
            save_views(
                tmp_path, "application", [view_from_entry({**NEIGHBOURS, "propagation": bad})]
            )
        assert exc.value.code == code
        assert exc.value.detail["rank"] == 1
