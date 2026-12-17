"""Éléments génériques (maquette) et liens dessinés seulement d'un modèle ArchiMate (ticket
4a43e2d2) : un élément d'un type, rattaché à aucun objet de la cartographie, rattachable plus
tard ; un lien entre un générique et un autre élément, sans relation derrière lui. Ni l'un ni
l'autre ne crée d'objet ou de relation dans la cartographie.

Jeu : `application` et `application-externe` reposent tous deux sur ApplicationComponent ;
`document-metier` sur BusinessObject ; `processus-metier` (BusinessProcess) n'a aucun objet.
Le modèle « maquette » porte un générique `G1` (application, « Futur CRM »), un lien dessiné
`L1` de `G1` vers l'objet `APP-A` (flux) et une note.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.diagram import dump_diagram, parse_diagram
from ossie_studio.mcp_surface.caller import McpCaller
from tests.conftest import create_plain_user
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

GENERIC = {"type": "application", "archimate": "ApplicationComponent", "nom": "Futur CRM"}
LINK = {"type": "flux", "archimate": "Flow", "nom": "alimente"}
MOCKUP = """\
id: MOD-MAQUETTE
nom: Maquette
regles: cartographie/regles/standard.rules.yaml
graphique: cartographie/modeles/maquette.graphique.yaml
documents:
- cartographie/objets/application/app-a.yaml
elements: [APP-A]
vues:
- id: VUE-1
  nom: Vue 1
  noeuds:
  - {id: N1, element: APP-A}
  - id: G1
    generique: {type: application, archimate: ApplicationComponent, nom: Futur CRM}
  - {id: NOTE, note: À valider}
  connexions:
  - id: L1
    generique: {type: flux, archimate: Flow, nom: alimente}
    de: G1
    vers: N1
"""
GRAPHIC = """\
vues:
  VUE-1:
    noeuds:
      N1: {x: 40, y: 60, l: 200, h: 80}
      G1: {x: 340, y: 60, l: 200, h: 80}
      NOTE: {x: 40, y: 200, l: 160, h: 60}
"""
PLAIN_MODEL = """\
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
"""
PLAIN_GRAPHIC = """\
vues:
  VUE-1:
    noeuds:
      N1: {x: 40, y: 60, l: 200, h: 80}
      N2: {x: 340, y: 60, l: 200, h: 80}
"""
AGENT = "agent-lecteur"


def _type(title: str, archimate: str) -> str:
    return f"title: {title}\nx-archimate: {archimate}\ntype: object\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/application.schema.yaml": _type(
                "Application", "ApplicationComponent"
            ),
            "cartographie/types/application-externe.schema.yaml": _type(
                "Application externe", "ApplicationComponent"
            ),
            "cartographie/types/document-metier.schema.yaml": _type(
                "Document métier", "BusinessObject"
            ),
            "cartographie/types/processus-metier.schema.yaml": _type(
                "Processus métier", "BusinessProcess"
            ),
            "cartographie/types/acces.schema.yaml": _type("Accès", "Access"),
            "cartographie/types/flux.schema.yaml": _type("Flux", "Flow"),
            "cartographie/objets/application/app-a.yaml": (
                "cle: APP-A\ntype: application\nnom: Élément A\n"
            ),
            "cartographie/objets/application/app-c.yaml": (
                "cle: APP-C\ntype: application\nnom: CRM\n"
            ),
            "cartographie/objets/application-externe/app-x.yaml": (
                "cle: APP-X\ntype: application-externe\nnom: Partenaire\n"
            ),
            "cartographie/objets/document-metier/obj-b.yaml": (
                "cle: OBJ-B\ntype: document-metier\nnom: Élément B\n"
            ),
            "cartographie/objets/acces/rel-a-b.yaml": (
                "cle: REL-A-B\ntype: acces\nsource: APP-A\ncible: OBJ-B\nnom: A vers B\n"
            ),
            "cartographie/regles/standard.rules.yaml": "lang: fr\n",
            "cartographie/modeles/maquette.modele.yaml": MOCKUP,
            "cartographie/modeles/maquette.graphique.yaml": GRAPHIC,
            "cartographie/modeles/boutique.modele.yaml": PLAIN_MODEL,
            "cartographie/modeles/boutique.graphique.yaml": PLAIN_GRAPHIC,
        },
    )
    return space


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie/modeles{rest}"


async def _get(space: ApiSpace, rest: str, **params: Any) -> Any:
    answer = await space.client.get(_url(space, rest), params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def _draft_paths(space: ApiSpace) -> set[str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"] for o in draft["objects"]}


async def _written(space: ApiSpace) -> set[str]:
    """Les modèles et objets écrits dans le brouillon (la première écriture y ajoute aussi la
    migration du format, sans rapport avec le ticket)."""
    folders = ("cartographie/modeles/", "cartographie/objets/")
    return {p for p in await _draft_paths(space) if p.startswith(folders)}


def _model_of(hydrated: dict[str, Any]) -> dict[str, Any]:
    """Ce que rendrait `save()` du composant pour le modèle hydraté, tel quel."""
    modele = {
        k: v for k, v in hydrated.items() if k not in ("types", "regles", "graphique", "documents")
    }
    modele["regles"] = hydrated["regles"]["chemin"]
    modele["graphique"] = hydrated["graphique"]["chemin"]
    modele["documents"] = [d["chemin"] for d in hydrated["documents"]]
    return modele


async def _save(
    space: ApiSpace,
    slug: str,
    modele: dict[str, Any],
    graphique: dict[str, Any],
    nouvelles: list[dict[str, Any]] | None = None,
) -> Any:
    return await space.client.put(
        _url(space, f"/{slug}"),
        json={"modele": modele, "graphique": graphique, "nouvellesRelations": nouvelles or []},
    )


async def test_critere_1_un_generique_par_type_de_la_boite_a_outils(space: ApiSpace) -> None:
    groups = (await _get(space, "/boutique/outils"))["groupes"]
    firsts = {g["id"]: g["outils"][0] for g in groups}
    # Chaque type d'élément, même sans objet (processus métier), a son générique en tête.
    assert set(firsts) == {
        "application",
        "application-externe",
        "document-metier",
        "processus-metier",
    }
    assert firsts["processus-metier"] == {
        "cle": "generique:processus-metier",
        "libelle": "Processus métier",
        "icone": firsts["processus-metier"]["icone"],
        "generique": {"type": "processus-metier", "archimate": "BusinessProcess"},
    }
    assert [g["outils"][0]["generique"]["type"] for g in groups] == list(firsts)
    # Le point de vue filtre les génériques comme les objets.
    cooperation = await _get(space, "/boutique/outils", point_de_vue="application-cooperation")
    assert [g["id"] for g in cooperation["groupes"]] == ["application", "application-externe"]


async def test_critere_1_pose_renomme_enregistre_recharge(space: ApiSpace) -> None:
    hydrated = await _get(space, "/boutique/hydrate")
    modele = _model_of(hydrated)
    [view] = modele["vues"]
    view["noeuds"].append({"id": "G2", "generique": {**GENERIC, "nom": "Futur ERP"}})
    graphique = hydrated["graphique"]["data"]
    graphique["vues"]["VUE-1"]["noeuds"]["G2"] = {"x": 640, "y": 60, "l": 200, "h": 80}
    answer = await _save(space, "boutique", modele, graphique)
    assert answer.status_code == 200, answer.text
    # Aucun objet de la cartographie : seuls le modèle et son graphique changent.
    assert await _written(space) == {
        "cartographie/modeles/boutique.modele.yaml",
        "cartographie/modeles/boutique.graphique.yaml",
    }
    again = await _get(space, "/boutique/hydrate")
    assert again["vues"][0]["noeuds"][-1] == {
        "id": "G2",
        "generique": {**GENERIC, "nom": "Futur ERP"},
    }
    assert again["elements"] == ["APP-A", "OBJ-B"]
    assert set(again["graphique"]["data"]["vues"]["VUE-1"]["noeuds"]) == {"N1", "N2", "G2"}
    summary = await _get(space, "/boutique")
    assert summary["generics"] == {"elements": 1, "links": 0}
    assert summary["errors"] == 0
    # L'aperçu de la vignette le montre comme tel.
    [*_, box] = summary["preview"]["boxes"]
    assert (box["kind"], box["label"]) == ("generique", "Futur ERP")


async def test_critere_2_liens_dessines_permis_par_les_types(space: ApiSpace) -> None:
    to_document = await _get(
        space, "/maquette/liens-dessines", source="application", cible="document-metier"
    )
    assert [(t["type"], t["archimate"], t["libelle"]) for t in to_document["types"]] == [
        ("acces", "Access", "Accès")
    ]
    assert to_document["types"][0]["schema"]["x-archimate"] == "Access"
    between_apps = await _get(
        space, "/maquette/liens-dessines", source="application", cible="application-externe"
    )
    assert "flux" in [t["type"] for t in between_apps["types"]]
    assert "acces" not in [t["type"] for t in between_apps["types"]]
    unknown = await _get(space, "/maquette/liens-dessines", source="inconnu", cible="application")
    assert unknown["types"] == []
    missing = await space.client.get(
        _url(space, "/absent/liens-dessines"), params={"source": "application"}
    )
    assert missing.status_code == 404


async def test_critere_2_un_lien_dessine_ne_cree_aucune_relation(space: ApiSpace) -> None:
    hydrated = await _get(space, "/maquette/hydrate")
    assert hydrated["vues"][0]["connexions"] == [
        {"id": "L1", "generique": LINK, "de": "G1", "vers": "N1"}
    ]
    modele = _model_of(hydrated)
    modele["vues"][0]["connexions"][0]["generique"]["nom"] = "alimente chaque nuit"
    answer = await _save(space, "maquette", modele, hydrated["graphique"]["data"])
    assert answer.status_code == 200, answer.text
    assert answer.json()["created_relations"] == []
    changed = await _draft_paths(space)
    assert not any(p.startswith("cartographie/objets/") for p in changed), changed


async def test_critere_3_objets_rattachables_par_type_archimate(space: ApiSpace) -> None:
    choices = await _get(
        space, "/maquette/rattachables", archimate="ApplicationComponent", type="application"
    )
    # Le type du générique en tête, puis les autres types du même type ArchiMate.
    assert choices["types"] == [
        {"slug": "application", "title": "Application", "archimate": "ApplicationComponent"},
        {
            "slug": "application-externe",
            "title": "Application externe",
            "archimate": "ApplicationComponent",
        },
    ]
    assert choices["objets"] == [
        {"cle": "APP-C", "nom": "CRM", "type": "application"},
        {"cle": "APP-A", "nom": "Élément A", "type": "application"},
        {"cle": "APP-X", "nom": "Partenaire", "type": "application-externe"},
    ]
    assert choices["archimate"][0]["name"] == "ApplicationComponent"
    business = await _get(space, "/maquette/rattachables", archimate="BusinessObject")
    assert [o["cle"] for o in business["objets"]] == ["OBJ-B"]
    for archimate in ("Access", "Inconnu"):
        none = await _get(space, "/maquette/rattachables", archimate=archimate)
        assert none == {"objets": [], "archimate": [], "types": []}


async def test_critere_3_l_objet_rattache_remplace_le_generique(space: ApiSpace) -> None:
    """Ce que rend le composant après « Rattacher à un objet » : le nœud G1 place l'objet
    choisi (rendu par la pose), le modèle le retient, le lien dessiné reste."""
    dropped = await _get(space, "/maquette/pose/application/APP-C")
    hydrated = await _get(space, "/maquette/hydrate")
    modele = _model_of(hydrated)
    modele["documents"].append(dropped["objet"]["chemin"])
    modele["elements"].append("APP-C")
    view = modele["vues"][0]
    view["noeuds"][1] = {"id": "G1", "element": "APP-C"}
    answer = await _save(space, "maquette", modele, hydrated["graphique"]["data"])
    assert answer.status_code == 200, answer.text
    again = await _get(space, "/maquette/hydrate")
    assert again["elements"] == ["APP-A", "APP-C"]
    assert again["vues"][0]["noeuds"][1] == {"id": "G1", "element": "APP-C"}
    assert again["vues"][0]["connexions"][0]["generique"] == LINK
    assert not any(p.startswith("cartographie/objets/") for p in await _draft_paths(space))
    summary = await _get(space, "/maquette")
    assert summary["generics"] == {"elements": 0, "links": 1}


async def test_critere_4_associer_le_lien_a_une_relation(space: ApiSpace) -> None:
    """Le lien dessiné entre deux éléments devenus réels : la fenêtre « Relier » propose
    les relations comme pour un tracé ordinaire ; la nouvelle relation prend sa place."""
    connect = await _get(
        space, "/maquette/relier", source="application/APP-C", cible="application/APP-A"
    )
    assert "flux" in [t["slug"] for t in connect["permises"]["types"]]
    hydrated = await _get(space, "/maquette/hydrate")
    modele = _model_of(hydrated)
    modele["documents"].append("cartographie/objets/application/app-c.yaml")
    modele["elements"].append("APP-C")
    view = modele["vues"][0]
    view["noeuds"][1] = {"id": "G1", "element": "APP-C"}
    view["connexions"] = [{"id": "L1", "relationship": "REL-C-A", "de": "G1", "vers": "N1"}]
    modele["relationships"] = ["REL-C-A"]
    new = {"cle": "REL-C-A", "type": "flux", "nom": "alimente", "source": "APP-C", "cible": "APP-A"}
    answer = await _save(space, "maquette", modele, hydrated["graphique"]["data"], [new])
    assert answer.status_code == 200, answer.text
    assert answer.json()["created_relations"] == ["REL-C-A"]
    assert "cartographie/objets/flux/rel-c-a.yaml" in await _draft_paths(space)


async def test_critere_5_un_modele_sans_generique_reste_identique(space: ApiSpace) -> None:
    hydrated = await _get(space, "/boutique/hydrate")
    answer = await _save(space, "boutique", _model_of(hydrated), hydrated["graphique"]["data"])
    assert answer.status_code == 200, answer.text
    assert await _written(space) == set()
    # Le format lu puis réécrit ne gagne aucune clé `generique`.
    diagram = parse_diagram(PLAIN_MODEL)
    assert diagram.generics() == (0, 0)
    assert "generique" not in dump_diagram(diagram)
    assert parse_diagram(dump_diagram(diagram)) == diagram


def test_le_format_relit_les_generiques_a_l_identique() -> None:
    diagram = parse_diagram(MOCKUP)
    assert diagram.generics() == (1, 1)
    assert parse_diagram(dump_diagram(diagram)) == diagram
    view = diagram.document()["vues"][0]
    assert view["noeuds"][1] == {"id": "G1", "generique": GENERIC}
    # L'ordre des clés du contrat : id, generique, de, vers.
    assert list(view["connexions"][0]) == ["id", "generique", "de", "vers"]


async def test_controles_a_la_lecture(space: ApiSpace) -> None:
    hydrated = await _get(space, "/maquette/hydrate")
    graphique = hydrated["graphique"]["data"]
    # Une relation ne relie jamais un générique ; un lien dessiné ne part pas d'une note.
    bad = _model_of(hydrated)
    bad["documents"] += [
        "cartographie/objets/document-metier/obj-b.yaml",
        "cartographie/objets/acces/rel-a-b.yaml",
    ]
    bad["elements"].append("OBJ-B")
    bad["relationships"] = ["REL-A-B"]
    view = bad["vues"][0]
    view["noeuds"].append({"id": "N2", "element": "OBJ-B"})
    view["connexions"] = [
        {"id": "C1", "relationship": "REL-A-B", "de": "G1", "vers": "N2"},
        {"id": "L2", "generique": LINK, "de": "NOTE", "vers": "N1"},
    ]
    answer = await _save(space, "maquette", bad, graphique)
    assert answer.status_code == 400, answer.text
    problems = {(p["code"], p["field"]) for p in answer.json()["error_args"]["problems"]}
    assert problems == {
        ("model_relationship_on_generic", "vues[0].connexions[0].relationship"),
        ("model_link_end_not_element", "vues[0].connexions[1].generique"),
    }
    # Les génériques ne sont pas des clés inconnues : le modèle de la maquette est sain.
    assert (await _get(space, "/maquette"))["errors"] == 0


async def test_critere_6_exports_marques(space: ApiSpace) -> None:
    mermaid = await _get(space, "/maquette/export", format="mermaid")
    assert (mermaid["nodes"], mermaid["connections"], mermaid["generics"]) == (2, 1, 2)
    assert 'label: "Futur CRM<br/><small>Application · maquette</small>"' in mermaid["text"]
    assert '|"alimente<br/>«maquette»"|' in mermaid["text"]
    assert "classDef maquette stroke-dasharray:6 3" in mermaid["text"]
    assert mermaid["skipped"] == {"notes": 1}
    plantuml = await _get(space, "/maquette/export", format="plantuml")
    assert 'Application_Component(n_G1, "Futur CRM\\n«maquette»")' in plantuml["text"]
    assert 'Rel_Flow(n_G1, n_N1, "alimente\\n«maquette»")' in plantuml["text"]
    assert plantuml["generics"] == 2


async def test_lien_maquette_entre_deux_objets_de_la_fenetre_relier(space: ApiSpace) -> None:
    """Ticket ba4d7bd9 : « Maquette » de la fenêtre « Relier » trace un lien dessiné entre
    deux OBJETS (aucun générique au bout). Même format que les liens de 4a43e2d2 : rien
    n'est créé dans la cartographie, le modèle reste sain, les exports le marquent."""
    hydrated = await _get(space, "/boutique/hydrate")
    modele = _model_of(hydrated)
    lien = {"type": "acces", "archimate": "Access", "nom": "consulte"}
    connexion = {"id": "L9", "generique": lien, "de": "N1", "vers": "N2"}
    modele["vues"][0]["connexions"].append(connexion)
    answer = await _save(space, "boutique", modele, hydrated["graphique"]["data"])
    assert answer.status_code == 200, answer.text
    assert answer.json()["created_relations"] == []
    assert not any(p.startswith("cartographie/objets/") for p in await _draft_paths(space))
    assert (await _get(space, "/boutique"))["errors"] == 0
    mermaid = await _get(space, "/boutique/export", format="mermaid")
    assert (mermaid["connections"], mermaid["generics"]) == (2, 1)
    assert '|"consulte<br/>«maquette»"|' in mermaid["text"]
    plantuml = await _get(space, "/boutique/export", format="plantuml")
    assert 'Rel_Access(n_N1, n_N2, "consulte\\n«maquette»")' in plantuml["text"]


@pytest.fixture
async def agent(app: FastAPI, space: ApiSpace) -> ApiSpace:
    await create_plain_user(app, "lecteur@example.org", "mot-de-passe-solide")
    async with app.state.pool.acquire() as conn:
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'lecteur@example.org'")
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('carto', $1) RETURNING id",
            ["spaces:read", "cartographie:read"],
        )
        await conn.execute("UPDATE users SET profile_id = $1 WHERE id = $2", profile, user_id)
    caller = McpCaller(
        kind="oauth", ref="l", agent_profile_id=lecture, user_id=user_id, client_id="c"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)
    return space


async def _mcp(app: FastAPI, name: str, args: dict[str, Any]) -> Any:
    result = await call_tool(app, AGENT, name, args)
    body = result.structured_content
    if body is None:
        body = json.loads(result.content[0].text)
    assert not result.is_error, body
    return body


async def test_critere_6_lecture_mcp(app: FastAPI, agent: ApiSpace) -> None:
    space = agent.space_id
    listed = await _mcp(app, "list_documents", {"space": space, "document_type": "carto_modele"})
    by_slug = {d["identity"]["slug"]: d for d in listed["documents"]}
    assert by_slug["maquette"]["generics"] == {"elements": 1, "links": 1}
    assert by_slug["boutique"]["generics"] == {"elements": 0, "links": 0}
    read = await _mcp(
        app,
        "read_document",
        {"space": space, "document_type": "carto_modele", "identity": {"slug": "maquette"}},
    )
    view = read["content"]["vues"][0]
    assert view["noeuds"][1]["generique"] == GENERIC
    assert view["connexions"][0]["generique"] == LINK
    snap = await _mcp(app, "snapshot_model", {"space": space, "slug": "maquette"})
    assert snap["generics"] == 2
    assert "maquette" in snap["text"]
