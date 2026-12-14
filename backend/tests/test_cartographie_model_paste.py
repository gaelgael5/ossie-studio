"""Délégué de collage d'un modèle ArchiMate (ticket 5c7290d2, epic « Modèles ArchiMate —
tout sélectionner, copier et coller entre vues ») : en un appel, les objets copiés que la
vue cible admet, avec ce que rend la pose, et les refusés avec leur raison. Coller ne crée
ni ne modifie rien dans la cartographie.

Jeu du ticket : un modèle à deux vues ; `Vue 1` porte `A` (application), `B` (document
métier) et la relation `A → B` (accès) ; `Vue 2` est vide. Le point de vue « Coopération
applicative » admet les applications et les accès, pas les documents métier.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

PASSWORD = "motdepasse-solide"
MODEL = """\
id: MOD-BOUTIQUE
nom: Boutique
regles: cartographie/regles/standard.rules.yaml
graphique: cartographie/modeles/boutique.graphique.yaml
documents:
- cartographie/objets/application/app-a.yaml
- cartographie/objets/document-metier/obj-b.yaml
- cartographie/objets/acces/rel-a-b.yaml
elements: [APP-A, OBJ-B]
relationships: [REL-A-B]
vues:
- id: VUE-1
  nom: Vue 1
  noeuds:
  - {id: N1, element: APP-A}
  - {id: N2, element: OBJ-B}
  connexions:
  - {id: C1, relationship: REL-A-B, de: N1, vers: N2}
- id: VUE-2
  nom: Vue 2
"""
GRAPHIC = """\
vues:
  VUE-1:
    noeuds:
      N1: {x: 40, y: 60, l: 200, h: 80}
      N2: {x: 340, y: 60, l: 200, h: 80}
"""
COOPERATION = "application-cooperation"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
            ),
            "cartographie/types/document-metier.schema.yaml": (
                "title: Document métier\nx-archimate: BusinessObject\ntype: object\n"
            ),
            "cartographie/types/acces.schema.yaml": (
                "title: Accès\nx-archimate: Access\ntype: object\n"
            ),
            "cartographie/objets/application/app-a.yaml": (
                "cle: APP-A\ntype: application\nnom: Élément A\n"
            ),
            "cartographie/objets/application/app-c.yaml": (
                "cle: APP-C\ntype: application\nnom: Élément C\n"
            ),
            "cartographie/objets/document-metier/obj-b.yaml": (
                "cle: OBJ-B\ntype: document-metier\nnom: Élément B\n"
            ),
            "cartographie/objets/acces/rel-a-b.yaml": (
                "cle: REL-A-B\ntype: acces\nsource: APP-A\ncible: OBJ-B\nnom: A vers B\n"
            ),
            # Un bloc propre aux applications : il vient avec le collage, une seule fois.
            "cartographie/regles/standard.rules.yaml": (
                "lang: fr\nelements:\n- type: application\n  name: $.nom\n"
            ),
            "cartographie/modeles/boutique.modele.yaml": MODEL,
            "cartographie/modeles/boutique.graphique.yaml": GRAPHIC,
            # Un autre modèle, vide : on y colle aussi (décision de Gael, 10/12/2026).
            "cartographie/modeles/autre.modele.yaml": (
                "id: MOD-AUTRE\nnom: Autre\nregles: cartographie/regles/standard.rules.yaml\n"
                "graphique: cartographie/modeles/autre.graphique.yaml\ndocuments: []\n"
                "elements: []\nrelationships: []\nvues:\n- id: VUE-A\n  nom: Seule vue\n"
            ),
            "cartographie/modeles/autre.graphique.yaml": "vues: {}\n",
        },
    )
    return space


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie/modeles{rest}"


async def _paste(
    space: ApiSpace, objets: list[str], point_de_vue: str = "", slug: str = "boutique"
) -> dict[str, Any]:
    answer = await space.client.post(
        _url(space, f"/{slug}/coller"), json={"point_de_vue": point_de_vue, "objets": objets}
    )
    assert answer.status_code == 200, answer.text
    data: dict[str, Any] = answer.json()
    return data


async def _draft_paths(space: ApiSpace) -> set[str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"] for o in draft["objects"]}


async def test_critere_1_tout_coller_rend_les_objets_comme_la_pose(space: ApiSpace) -> None:
    pasted = await _paste(space, ["application/APP-A", "OBJ-B", "acces/REL-A-B"])
    assert [(o["ref"], o["chemin"]) for o in pasted["objects"]] == [
        ("application/APP-A", "cartographie/objets/application/app-a.yaml"),
        ("OBJ-B", "cartographie/objets/document-metier/obj-b.yaml"),
        ("acces/REL-A-B", "cartographie/objets/acces/rel-a-b.yaml"),
    ]
    # Les données de la pose : le même document que `pose/…`.
    for ref, obj in zip(
        ("application/APP-A", "OBJ-B", "acces/REL-A-B"), pasted["objects"], strict=True
    ):
        dropped = (await space.client.get(_url(space, f"/boutique/pose/{ref}"))).json()
        assert obj["data"] == dropped["objet"]["data"]
    assert pasted["objects"][2]["data"]["source"] == "APP-A"
    assert sorted(s["chemin"] for s in pasted["schemas"]) == [
        "cartographie/types/acces.schema.yaml",
        "cartographie/types/application.schema.yaml",
        "cartographie/types/document-metier.schema.yaml",
    ]
    assert pasted["rules"] == {
        "elements": [{"type": "application", "name": "$.nom"}],
        "relationships": [],
    }
    assert pasted["refused"] == []
    # Une lecture : rien n'est écrit dans le brouillon.
    assert await _draft_paths(space) == set()


async def test_critere_1_enregistrer_n_ecrit_que_le_modele(space: ApiSpace) -> None:
    """Ce que rendrait `save()` du composant après le collage dans `Vue 2` : le modèle et
    son graphique changent, aucun objet ni relation de la cartographie."""
    await _paste(space, ["APP-A", "OBJ-B", "REL-A-B"])
    hydrated = (await space.client.get(_url(space, "/boutique/hydrate"))).json()
    modele = {
        k: v for k, v in hydrated.items() if k not in ("types", "regles", "graphique", "documents")
    }
    modele["regles"] = hydrated["regles"]["chemin"]
    modele["graphique"] = hydrated["graphique"]["chemin"]
    modele["documents"] = [d["chemin"] for d in hydrated["documents"]]
    [_first, second] = modele["vues"]
    second["noeuds"] = [{"id": "N3", "element": "APP-A"}, {"id": "N4", "element": "OBJ-B"}]
    second["connexions"] = [{"id": "C2", "relationship": "REL-A-B", "de": "N3", "vers": "N4"}]
    graphique = hydrated["graphique"]["data"]
    graphique["vues"]["VUE-2"] = {
        "noeuds": {
            "N3": {"x": 40, "y": 60, "l": 200, "h": 80},
            "N4": {"x": 340, "y": 60, "l": 200, "h": 80},
        }
    }
    answer = await space.client.put(
        _url(space, "/boutique"),
        json={"modele": modele, "graphique": graphique, "nouvellesRelations": []},
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["created_relations"] == []
    changed = await _draft_paths(space)
    assert not any(p.startswith("cartographie/objets/") for p in changed), changed
    assert "cartographie/modeles/boutique.graphique.yaml" in changed
    hydrated = (await space.client.get(_url(space, "/boutique/hydrate"))).json()
    assert set(hydrated["graphique"]["data"]["vues"]["VUE-2"]["noeuds"]) == {"N3", "N4"}


async def test_critere_2_type_interdit_par_le_point_de_vue(space: ApiSpace) -> None:
    pasted = await _paste(space, ["APP-A", "OBJ-B", "REL-A-B"], COOPERATION)
    assert [o["ref"] for o in pasted["objects"]] == ["APP-A", "REL-A-B"]
    assert pasted["refused"] == [
        {"ref": "OBJ-B", "code": "viewpoint_forbidden", "point_de_vue": COOPERATION}
    ]
    # La même règle que la boîte à outils de cette vue : pas de document métier.
    tools = await space.client.get(
        _url(space, "/boutique/outils"), params={"point_de_vue": COOPERATION}
    )
    assert "document-metier" not in [g["id"] for g in tools.json()["groupes"]]


async def test_critere_3_objet_supprime_entre_la_copie_et_le_collage(space: ApiSpace) -> None:
    forge_edit(space, {"cartographie/objets/application/app-c.yaml": None})
    pasted = await _paste(space, ["APP-A", "application/APP-C", "APP-INCONNUE"])
    assert [o["ref"] for o in pasted["objects"]] == ["APP-A"]
    assert pasted["refused"] == [
        {"ref": "application/APP-C", "code": "object_not_found"},
        {"ref": "APP-INCONNUE", "code": "object_not_found"},
    ]


async def test_critere_4_cinquante_objets_en_un_appel(space: ApiSpace) -> None:
    objects = {
        f"cartographie/objets/application/app-n{n:02d}.yaml": (
            f"cle: APP-N{n:02d}\ntype: application\nnom: N{n:02d}\n"
        )
        for n in range(50)
    }
    forge_edit(space, objects)
    pasted = await _paste(space, [f"application/APP-N{n:02d}" for n in range(50)])
    assert len(pasted["objects"]) == 50
    # Un seul schéma et un seul bloc de règles pour le type commun.
    assert len(pasted["schemas"]) == 1
    assert len(pasted["rules"]["elements"]) == 1


async def test_critere_5_coller_dans_un_autre_modele(space: ApiSpace) -> None:
    pasted = await _paste(space, ["APP-A", "OBJ-B", "REL-A-B"], slug="autre")
    assert [o["ref"] for o in pasted["objects"]] == ["APP-A", "OBJ-B", "REL-A-B"]
    missing = await space.client.post(_url(space, "/inexistant/coller"), json={"objets": ["APP-A"]})
    assert missing.status_code == 404


async def test_doublons_demandes_une_fois(space: ApiSpace) -> None:
    pasted = await _paste(space, ["APP-A", "APP-A"])
    assert [o["ref"] for o in pasted["objects"]] == ["APP-A"]


async def test_droits_une_lecture_comme_la_pose(app: FastAPI, space: ApiSpace) -> None:
    await create_plain_user(app, "ana@example.org", PASSWORD)
    await create_plain_user(app, "bob@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur-carto', '{spaces:read,cartographie:read}') RETURNING id"
        )
        blind = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('sans-carto', '{spaces:read}') RETURNING id"
        )
        await conn.execute(
            "UPDATE users SET profile_id = $1 WHERE email = 'ana@example.org'", reader
        )
        await conn.execute(
            "UPDATE users SET profile_id = $1 WHERE email = 'bob@example.org'", blind
        )
    body = {"objets": ["APP-A"]}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ana:
        await login(ana, "ana@example.org", PASSWORD)
        answer = await ana.post(_url(space, "/boutique/coller"), json=body)
        assert answer.status_code == 200, answer.text
        drop = await ana.get(_url(space, "/boutique/pose/APP-A"))
        assert drop.status_code == 200
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bob:
        await login(bob, "bob@example.org", PASSWORD)
        assert (await bob.post(_url(space, "/boutique/coller"), json=body)).status_code == 403
        assert (await bob.get(_url(space, "/boutique/pose/APP-A"))).status_code == 403
