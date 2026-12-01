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
    "cartographie/objets/chaine/ooh.yaml": "cle: OOH\ntype: chaine\nnom: Hors domicile\n",
    "cartographie/objets/etape/e1.yaml": "cle: E1\ntype: etape\nnom: Conception\n",
    "cartographie/objets/compose/c1.yaml": (
        "cle: C1\ntype: compose\nnom: C1\nsource: chaine/OOH\ncible: etape/E1\n"
    ),
}

# Un format pas encore livré : lu, ignoré dans la fiche, conservé à l'écriture.
SANKEY = {"format": "sankey", "titre": "Flux", "niveaux": [{"relation": "compose"}]}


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
    assert object_views(space, "chaine/OOH", "chaine") == []


def test_format_inconnu_ignore_dans_la_fiche_et_conserve(root: Path) -> None:
    """Critère 2 : une vue d'un format inconnu se lit sans erreur, n'est pas envoyée avec
    la fiche, et se conserve à l'enregistrement si elle revient telle quelle ; une
    nouvelle entrée d'un format inconnu est refusée."""
    _write(root, {"cartographie/types/chaine.extend.yaml": yaml.safe_dump({"vues": [SANKEY]})})
    space = read_cartographie(root)
    assert space.views["chaine"] == [view_from_entry(SANKEY)]
    assert object_views(space, "chaine/OOH", "chaine") == []
    save_views(root, "chaine", [view_from_entry(SANKEY)])
    assert _extend(root)["vues"] == [SANKEY]
    with pytest.raises(CartographieError) as exc:
        save_views(root, "chaine", [view_from_entry({**SANKEY, "niveaux": []})])
    assert (exc.value.code, exc.value.detail) == (
        "view_format_unknown",
        {"rank": 1, "format": "sankey"},
    )


def test_controles_communs(root: Path) -> None:
    """Critère 3 et contrôles : 5 vues au plus, titre de 80 caractères au plus, pas sur un
    type de relation ; liste vide : section retirée."""
    _write(root, {"cartographie/types/chaine.extend.yaml": yaml.safe_dump({"vues": [SANKEY]})})
    with pytest.raises(CartographieError) as exc:
        save_views(root, "chaine", [view_from_entry(SANKEY)] * 6)
    assert (exc.value.code, exc.value.detail) == ("view_too_many", {"max": 5})
    with pytest.raises(CartographieError) as exc:
        save_views(root, "chaine", [View("sankey", "x" * 81, SANKEY)])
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
                {**_extend(root), "vues": [SANKEY]}
            )
        },
    )
    save_views(root, "chaine", [view_from_entry(SANKEY)])
    save_presentations(root, "chaine", [presentation])
    space = read_cartographie(root)
    assert space.presentations["chaine"] == [presentation]
    assert space.views["chaine"] == [view_from_entry(SANKEY)]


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
    assert object_views(space, "chaine/OOH", "chaine") == [
        {"format": "essai", "titre": "Essai", "relation": "compose", "objet": "chaine/OOH"}
    ]
    with pytest.raises(CartographieError) as exc:
        save_views(root, "chaine", [good, view_from_entry({"format": "essai", "relation": "x"})])
    assert (exc.value.code, exc.value.detail) == ("view_relation_unknown", {"rank": 2})


@pytest.fixture
async def api_space(app: Any, client: Any, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {**FILES, "cartographie/types/chaine.extend.yaml": yaml.safe_dump({"vues": [SANKEY]})},
    )
    return space


async def test_par_l_api(api_space: ApiSpace) -> None:
    """Le type rend ses vues (formats inconnus compris) ; la fiche n'envoie que les
    formats livrés ; l'enregistrement conserve une entrée inchangée et refuse un format
    inconnu nouveau."""
    base = f"{api_space.base}/cartographie"
    typ = (await api_space.client.get(f"{base}/types/chaine")).json()
    assert typ["vues"] == [SANKEY]
    detail = (await api_space.client.get(f"{base}/objets/chaine/OOH")).json()
    assert detail["vues"] == []
    saved = await api_space.client.put(f"{base}/types/chaine/vues", json={"vues": [SANKEY]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["vues"] == [SANKEY]
    refused = await api_space.client.put(
        f"{base}/types/chaine/vues", json={"vues": [{"format": "radar"}]}
    )
    assert (refused.status_code, refused.json()["error"]) == (400, "carto_view_format_unknown")
