"""Diagramme d'un modèle avec urban-archimate 0.2.0 (tickets docflow da6d73de et b7e31e48) :
la boîte à outils ne propose que les relations entre les éléments du modèle ; relier
deux objets ouvre la fenêtre « Relier » d'Ossie (délégué `connect`), qui propose les
relations existantes entre eux ou d'en créer une."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.diagram import connect_choices, read_diagram, toolbox
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_cartographie_models import GRAPHIC, MODEL


def _type(slug: str, title: str, archimate: str) -> tuple[str, str]:
    return (
        f"cartographie/types/{slug}.schema.yaml",
        f"title: {title}\nx-archimate: {archimate}\ntype: object\n",
    )


def _object(
    type_slug: str, key: str, name: str, source: str = "", target: str = ""
) -> tuple[str, str]:
    text = f"cle: {key}\ntype: {type_slug}\nnom: {name}\n"
    if source:
        text += f"source: {source}\ncible: {target}\n"
    return f"cartographie/objets/{type_slug}/{key.lower()}.yaml", text


# AMS PUDO et Parcel21 (les objets de l'exemple de Gael) communiquent deux fois ; Parcel21
# et le Transporteur une fois ; le Transporteur sert AMS PUDO.
FILES: dict[str, str] = dict(
    [
        _type("application", "Application", "ApplicationComponent"),
        _type("flux", "Flux", "Flow"),
        _type("service", "Service", "Serving"),
        _object("application", "APP-AMS-PUDO", "AMS PUDO"),
        _object("application", "APP-PARCEL21", "Parcel21"),
        _object("application", "APP-TRANSPORTEUR", "Transporteur"),
        _object("flux", "REL-PUDO-PARCEL", "Communique les colis", "APP-AMS-PUDO", "APP-PARCEL21"),
        _object("flux", "REL-PARCEL-PUDO", "Renvoie les statuts", "APP-PARCEL21", "APP-AMS-PUDO"),
        _object(
            "flux", "REL-PARCEL-TRANS", "Remet au transporteur", "APP-PARCEL21", "APP-TRANSPORTEUR"
        ),
        _object("service", "REL-TRANS-PUDO", "Sert", "APP-TRANSPORTEUR", "APP-AMS-PUDO"),
        (
            "cartographie/regles/standard.rules.yaml",
            "lang: fr\nrelationships:\n- type: flux\n  name: $.nom\n",
        ),
        ("cartographie/modeles/boutique-applicatif.modele.yaml", MODEL),
        ("cartographie/modeles/boutique-applicatif.graphique.yaml", GRAPHIC),
    ]
)


@pytest.fixture
def carto(tmp_path: Path) -> tuple[Path, Cartographie]:
    for path, text in FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return tmp_path, read_cartographie(tmp_path)


def _relations(groups: list[dict[str, Any]]) -> list[str]:
    found = next((g for g in groups if g["id"] == "relations"), None)
    return [t["cle"] for t in found["outils"]] if found else []


# --- da6d73de : la boîte à outils ne propose que les relations du diagramme ----------------


def test_seulement_les_relations_entre_les_elements_du_modele(
    carto: tuple[Path, Cartographie],
) -> None:
    """Critère 1 : AMS PUDO et Parcel21 posés : seules leurs deux relations."""
    _root, space = carto
    groups = toolbox(space, elements=["APP-AMS-PUDO", "APP-PARCEL21"])
    assert sorted(_relations(groups)) == ["flux/REL-PARCEL-PUDO", "flux/REL-PUDO-PARCEL"]
    # Les objets restent tous proposés (on pose ce qu'on veut).
    apps = next(g for g in groups if g["id"] == "application")
    # L'élément générique du type en tête (ticket 4a43e2d2), puis ses objets.
    assert apps["outils"][0]["cle"] == "generique:application"
    assert len(apps["outils"]) == 1 + 3


def test_un_troisieme_objet_ajoute_ses_relations_un_objet_retire_les_siennes(
    carto: tuple[Path, Cartographie],
) -> None:
    """Critères 2 et 3, avec des identifiants `type/CLÉ` comme des clés seules."""
    _root, space = carto
    three = toolbox(
        space, elements=["APP-AMS-PUDO", "application/APP-PARCEL21", "APP-TRANSPORTEUR"]
    )
    assert sorted(_relations(three)) == [
        "flux/REL-PARCEL-PUDO",
        "flux/REL-PARCEL-TRANS",
        "flux/REL-PUDO-PARCEL",
        "service/REL-TRANS-PUDO",
    ]
    two = toolbox(space, elements=["APP-PARCEL21", "APP-TRANSPORTEUR"])
    assert _relations(two) == ["flux/REL-PARCEL-TRANS"]


def test_les_relations_deja_posees_et_le_diagramme_vide(carto: tuple[Path, Cartographie]) -> None:
    """Une relation déjà posée dans la vue n'est plus proposée ; sans élément, pas de groupe."""
    _root, space = carto
    groups = toolbox(space, elements=["APP-AMS-PUDO", "APP-PARCEL21"], placed=["REL-PUDO-PARCEL"])
    assert _relations(groups) == ["flux/REL-PARCEL-PUDO"]
    assert all(g["id"] != "relations" for g in toolbox(space))


def test_moins_de_deux_objets_poses_aucune_relation(carto: tuple[Path, Cartographie]) -> None:
    """Gael (30/11) : « moins de deux objets la liste des relations est vide », même
    écrit de deux façons (`type/CLÉ` et clé seule) pour le même objet."""
    _root, space = carto
    for elements in (["APP-AMS-PUDO"], ["APP-AMS-PUDO", "application/APP-AMS-PUDO"]):
        assert all(g["id"] != "relations" for g in toolbox(space, elements=elements))


# --- b7e31e48 : la fenêtre « Relier » -----------------------------------------------------


def test_relier_propose_les_relations_existantes_dans_le_sens_tire(
    carto: tuple[Path, Cartographie],
) -> None:
    """Critère 1, revu par le bug b064d1cb : A et B ont une relation dans chaque sens ;
    tirer de A vers B ne propose que celle de A vers B (Gael : « la fenêtre affiche
    également des flux qui vont dans l'autre sens, c'est un bug »), avec son document
    tel que le reçoit le composant (extrémités en clé seule) ; rien n'est écrit."""
    root, space = carto
    read = read_diagram(root, "boutique-applicatif", space)
    choices = connect_choices(read, space, "APP-AMS-PUDO", "application/APP-PARCEL21")
    assert (choices["source"]["ref"], choices["cible"]["nom"]) == (
        "application/APP-AMS-PUDO",
        "Parcel21",
    )
    assert [(e["cle"], e["sens"]) for e in choices["existantes"]] == [("REL-PUDO-PARCEL", "direct")]
    # Tirée dans l'autre sens, seule l'autre relation est proposée.
    back = connect_choices(read, space, "APP-PARCEL21", "APP-AMS-PUDO")
    assert [e["cle"] for e in back["existantes"]] == ["REL-PARCEL-PUDO"]
    assert back["existantes"][0]["objet"] == {
        "chemin": "cartographie/objets/flux/rel-parcel-pudo.yaml",
        "data": {
            "cle": "REL-PARCEL-PUDO",
            "type": "flux",
            "nom": "Renvoie les statuts",
            "source": "APP-PARCEL21",
            "cible": "APP-AMS-PUDO",
        },
    }
    # Les types en jeu : schémas, règle propre du flux, clés prises (clé d'une nouvelle).
    assert {s["chemin"] for s in choices["schemasType"]} >= {"cartographie/types/flux.schema.yaml"}
    assert [b["type"] for b in choices["regles"]] == ["flux"]
    assert choices["cles"]["flux"] == ["REL-PARCEL-PUDO", "REL-PARCEL-TRANS", "REL-PUDO-PARCEL"]


def test_relier_deux_objets_sans_relation_et_un_objet_inconnu(
    carto: tuple[Path, Cartographie],
) -> None:
    root, space = carto
    read = read_diagram(root, "boutique-applicatif", space)
    choices = connect_choices(read, space, "APP-AMS-PUDO", "APP-AMS-PUDO")
    assert choices["existantes"] == []
    with pytest.raises(Exception) as refused:
        connect_choices(read, space, "APP-AMS-PUDO", "APP-ABSENT")
    assert getattr(refused.value, "code", "") == "object_not_found"


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    return space


async def test_par_l_api(api_space: ApiSpace) -> None:
    base = f"{api_space.base}/cartographie/modeles/boutique-applicatif"
    tools = await api_space.client.get(
        f"{base}/outils",
        params={"elements": ["APP-AMS-PUDO", "APP-PARCEL21"], "posees": ["REL-PUDO-PARCEL"]},
    )
    assert tools.status_code == 200, tools.text
    assert _relations(tools.json()["groupes"]) == ["flux/REL-PARCEL-PUDO"]
    empty = await api_space.client.get(f"{base}/outils")
    assert _relations(empty.json()["groupes"]) == []
    connect = await api_space.client.get(
        f"{base}/relier", params={"source": "APP-AMS-PUDO", "cible": "APP-PARCEL21"}
    )
    assert connect.status_code == 200, connect.text
    assert [e["cle"] for e in connect.json()["existantes"]] == ["REL-PUDO-PARCEL"]
    absent = await api_space.client.get(
        f"{base}/relier", params={"source": "APP-AMS-PUDO", "cible": "APP-ABSENT"}
    )
    assert (absent.status_code, absent.json()["error"]) == (404, "carto_object_not_found")


# --- 520e0dd8 : la fenêtre « Relier » en un appel, la cartographie gardée en mémoire -------


async def test_relier_rend_les_types_permis_et_ne_relit_pas_la_cartographie(
    api_space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Les types de relation permis viennent avec la réponse (la fenêtre ne fait plus
    l'appel `relations-permises`) ; deux ouvertures sans modification ne relisent la
    cartographie qu'une fois ; un objet créé entre-temps est vu (l'empreinte change)."""
    from ossie_studio.api import cartographie_models

    reads: list[Path] = []
    real = cartographie_models.read_cartographie

    def counting(root: Path, *args: Any, **kwargs: Any) -> Cartographie:
        reads.append(root)
        return real(root, *args, **kwargs)

    monkeypatch.setattr(cartographie_models, "read_cartographie", counting)
    base = f"{api_space.base}/cartographie/modeles/boutique-applicatif"
    params = {"source": "APP-AMS-PUDO", "cible": "APP-TRANSPORTEUR"}
    first = await api_space.client.get(f"{base}/relier", params=params)
    assert first.status_code == 200, first.text
    permises = first.json()["permises"]
    assert "Flow" in permises["archimate"]
    by_slug = {t["slug"]: t for t in permises["types"]}
    assert {"flux", "service"} <= set(by_slug)
    assert by_slug["flux"]["type_schema"]["title"] == "Flux"
    again = await api_space.client.get(f"{base}/relier", params=params)
    tools = await api_space.client.get(f"{base}/outils", params={"elements": ["APP-AMS-PUDO"]})
    assert (again.json(), tools.status_code) == (first.json(), 200)
    assert len(reads) == 1

    created = await api_space.client.post(
        f"{api_space.base}/cartographie/objets",
        json={"key": "APP-NOUVELLE", "type": "application", "name": "Nouvelle"},
    )
    assert created.status_code in (200, 201), created.text
    tools = await api_space.client.get(f"{base}/outils")
    apps = next(g for g in tools.json()["groupes"] if g["id"] == "application")
    assert "application/APP-NOUVELLE" in [t["cle"] for t in apps["outils"]]
    assert len(reads) == 2
