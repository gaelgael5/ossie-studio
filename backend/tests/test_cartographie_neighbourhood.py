"""Le voisinage d'un objet en modèle passager (ticket 3109d5f0) : la fenêtre « Relations …
de <objet> » de la fiche s'exporte comme un modèle ArchiMate. Objet central étiré sur toute
la hauteur, flèches droites, seules les relations cochées ; route en lecture seule."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from ossie_studio.cartographie.diagram import View, ViewGraphic, contract_schema, hydrate
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.neighbourhood import CENTER, PARALLEL_GAP, neighbourhood
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_cartographie_models import space  # noqa: F401 — même espace que les modèles

SOURCES = [f"APP-AMONT-{i}" for i in range(1, 9)]
TARGETS = [f"APP-AVAL-{i}" for i in range(1, 6)]


def _files() -> dict[str, str]:
    files = {
        "cartographie/types/application.schema.yaml": (
            "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
        ),
        "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
        "cartographie/regles/standard.rules.yaml": "lang: fr\n",
        "cartographie/objets/application/app-caisse.yaml": (
            "cle: APP-CAISSE\ntype: application\nnom: Caisse\n"
        ),
    }
    for key in SOURCES + TARGETS:
        files[f"cartographie/objets/application/{key.lower()}.yaml"] = (
            f"cle: {key}\ntype: application\nnom: {key.title()}\n"
        )
    for key in SOURCES:
        files[f"cartographie/objets/flux/in-{key.lower()}.yaml"] = (
            f"cle: IN-{key}\ntype: flux\nsource: {key}\ncible: APP-CAISSE\nnom: Envoie {key}\n"
        )
    for key in TARGETS:
        files[f"cartographie/objets/flux/out-{key.lower()}.yaml"] = (
            f"cle: OUT-{key}\ntype: flux\nsource: APP-CAISSE\ncible: {key}\nnom: Reçoit {key}\n"
        )
    # Trois flux parallèles vers le même objet : trois flèches, une seule boîte.
    for i in range(1, 4):
        files[f"cartographie/objets/flux/out-bis-{i}.yaml"] = (
            f"cle: OUT-BIS-{i}\ntype: flux\nsource: APP-CAISSE\ncible: APP-AVAL-1\n"
            f"nom: Relance {i}\n"
        )
    # Un flux entre deux autres objets : pas une relation de la Caisse.
    files["cartographie/objets/flux/ailleurs.yaml"] = (
        "cle: AILLEURS\ntype: flux\nsource: APP-AMONT-1\ncible: APP-AVAL-1\nnom: Ailleurs\n"
    )
    return files


@pytest.fixture
def carto(tmp_path: Path) -> tuple[Path, Cartographie]:
    for path, text in _files().items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return tmp_path, read_cartographie(tmp_path)


def _all() -> list[str]:
    return [f"flux/IN-{k}" for k in SOURCES] + [f"flux/OUT-{k}" for k in TARGETS]


def _arrow_heights(view: View, drawn: ViewGraphic) -> list[tuple[str, float, float]]:
    """Pour chaque connexion, la hauteur absolue de ses deux bouts."""
    out = []
    for c in view.connections:
        geo = drawn.connections[c.id]
        source, target = drawn.nodes[c.source], drawn.nodes[c.target]
        y1 = source["y"] + geo["place_source"] * source["h"]
        y2 = target["y"] + geo["place_cible"] * target["h"]
        out.append((c.id, round(y1, 2), round(y2, 2)))
    return out


def test_huit_sources_cinq_cibles_fleches_droites(carto: tuple[Path, Cartographie]) -> None:
    root, carte = carto
    read, skipped = neighbourhood(root, carte, "application/APP-CAISSE", _all())
    assert skipped == 0
    assert read.diagram is not None
    view = read.diagram.views[0]
    drawn = read.graphic.views[view.id]
    assert len(view.connections) == 13
    # Chaque flèche part de la droite d'un bloc et arrive à gauche de l'autre, à la même
    # hauteur aux deux bouts : elle est droite.
    for geo in drawn.connections.values():
        assert (geo["ancre_source"], geo["ancre_cible"]) == ("droite", "gauche")
    heights = _arrow_heights(view, drawn)
    assert all(y1 == y2 for _id, y1, y2 in heights), heights
    # L'objet central couvre toute la hauteur des colonnes.
    center = drawn.nodes[CENTER]
    lowest = max(g["y"] + g["h"] for n, g in drawn.nodes.items() if n != CENTER)
    highest = min(g["y"] for n, g in drawn.nodes.items() if n != CENTER)
    assert center["y"] <= highest and center["y"] + center["h"] >= lowest
    # Le modèle hydraté suit le contrat du composant.
    hydrated = hydrate(read, carte)
    assert [e.message for e in Draft202012Validator(contract_schema()).iter_errors(hydrated)] == []


def test_seules_les_relations_cochees(carto: tuple[Path, Cartographie]) -> None:
    root, carte = carto
    read, skipped = neighbourhood(
        root,
        carte,
        "application/APP-CAISSE",
        ["flux/IN-APP-AMONT-1", "flux/AILLEURS", "flux/INCONNUE", "application/APP-AVAL-2"],
    )
    assert read.diagram is not None
    # Le flux qui ne touche pas la Caisse, l'inconnu et l'objet qui n'est pas une relation
    # sont écartés et comptés.
    assert skipped == 3
    assert read.diagram.relationships == ["IN-APP-AMONT-1"]
    assert read.diagram.elements == ["APP-CAISSE", "APP-AMONT-1"]


def test_une_source_aucune_cible_puis_aucune_relation(carto: tuple[Path, Cartographie]) -> None:
    root, carte = carto
    read, _ = neighbourhood(root, carte, "application/APP-CAISSE", ["flux/IN-APP-AMONT-3"])
    assert read.diagram is not None
    drawn = read.graphic.views[read.diagram.views[0].id]
    heights = _arrow_heights(read.diagram.views[0], drawn)
    assert len(heights) == 1 and heights[0][1] == heights[0][2]
    alone, _ = neighbourhood(root, carte, "application/APP-CAISSE", [])
    assert alone.diagram is not None
    assert alone.diagram.elements == ["APP-CAISSE"]
    assert [n.id for n in alone.diagram.views[0].nodes] == [CENTER]
    assert hydrate(alone, carte)["elements"] == ["APP-CAISSE"]


def test_fleches_paralleles_ecartees_d_une_hauteur_de_libelle(
    carto: tuple[Path, Cartographie],
) -> None:
    root, carte = carto
    refs = ["flux/OUT-APP-AVAL-1"] + [f"flux/OUT-BIS-{i}" for i in range(1, 4)]
    read, _ = neighbourhood(root, carte, "application/APP-CAISSE", refs)
    assert read.diagram is not None
    view = read.diagram.views[0]
    drawn = read.graphic.views[view.id]
    heights = sorted(y for _id, y, _ in _arrow_heights(view, drawn))
    assert len(heights) == 4
    assert all(b - a >= PARALLEL_GAP for a, b in itertools.pairwise(heights))
    # La boîte grandit pour porter les quatre flèches.
    box = next(g for n, g in drawn.nodes.items() if n != CENTER)
    assert box["y"] < heights[0] and heights[-1] < box["y"] + box["h"]


def test_objet_central_inconnu(carto: tuple[Path, Cartographie]) -> None:
    root, carte = carto
    with pytest.raises(CartographieError) as refused:
        neighbourhood(root, carte, "application/APP-ABSENTE", [])
    assert refused.value.code == "object_not_found"


# --- Les routes -------------------------------------------------------------------------


def _url(target: ApiSpace, rest: str) -> str:
    return f"{target.base}/cartographie/voisinage{rest}"


async def test_routes_hydrate_et_export(space: ApiSpace) -> None:  # noqa: F811
    forge_edit(
        space,
        {
            "cartographie/objets/document-metier/obj-avoir.yaml": (
                "cle: OBJ-AVOIR\ntype: document-metier\nnom: Avoir\n"
            ),
            "cartographie/objets/acces/rel-lit-avoir.yaml": (
                "cle: REL-LIT-AVOIR\ntype: acces\nsource: APP-BOUTIQUE\n"
                "cible: OBJ-AVOIR\nnom: Lit l'avoir\nproprietes:\n  acces: Read\n"
            ),
        },
    )
    body = {"objet": "application/APP-BOUTIQUE", "relations": ["acces/REL-ECRIT-COMMANDE"]}
    hydrated = await space.client.post(_url(space, "/hydrate"), json=body)
    assert hydrated.status_code == 200, hydrated.text
    assert hydrated.json()["relationships"] == ["REL-ECRIT-COMMANDE"]
    # L'export porte la relation cochée, avec son étiquette, pas celle qui ne l'est pas.
    exported = await space.client.post(_url(space, "/export"), json={**body, "format": "mermaid"})
    assert exported.status_code == 200, exported.text
    data = exported.json()
    assert "Commande" in data["text"] and "Avoir" not in data["text"]
    assert "Écrit la commande" in data["text"] and "Lit l" not in data["text"]
    assert data["filename"] == "app-boutique-relations.mmd"
    assert (data["nodes"], data["connections"]) == (2, 1)
    plantuml = await space.client.post(_url(space, "/export"), json={**body, "format": "plantuml"})
    assert plantuml.status_code == 200 and plantuml.json()["text"].startswith("@startuml")
    for payload, code, status in (
        ({**body, "format": "png"}, "export_format_unknown", 422),
        ({**body, "objet": "application/APP-ABSENTE"}, "carto_object_not_found", 404),
    ):
        refused = await space.client.post(_url(space, "/export"), json=payload)
        assert (refused.status_code, refused.json()["error"]) == (status, code), payload
