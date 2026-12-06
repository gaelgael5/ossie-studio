"""Ouvrir et enregistrer une décision dans l'éditeur urban-dmn (ticket docflow 370d1409,
epic « Cartographie — décisions DMN ») : boîte à outils (« Liés à la décision » d'abord,
avec l'élément DMN à créer et la relation qui manque), contenu avec les noms à jour,
enregistrement contrôlé du XML du composant (DMN 1.6), droits."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.decision import new_decision_xml, parse_decision, with_detail
from ossie_studio.cartographie.decision_tools import (
    decision_attach_choices,
    decision_attach_types,
    decision_toolbox,
)
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.mcp_surface.doc_paths import Operation, apply_xml
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

PASSWORD = "motdepasse-solide"
# Ce que rend urban-dmn 0.1.0 après deux poses (une donnée d'entrée rattachée à
# OBJ-CLIENT, une source de connaissance rattachée à PRI-REGLE) : DMN 1.6, dessin DMNDI 1.5.
SAVED = (Path(__file__).parent / "fixtures" / "dmn" / "urban-dmn-enregistre.dmn").read_text(
    encoding="utf-8"
)


def _type(slug: str, title: str, archimate: str, extra: str = "") -> tuple[str, str]:
    return (
        f"cartographie/types/{slug}.schema.yaml",
        f"title: {title}\nx-archimate: {archimate}\n{extra}type: object\n",
    )


def _object(
    type_slug: str, key: str, name: str, source: str = "", target: str = ""
) -> tuple[str, str]:
    text = f"cle: {key}\ntype: {type_slug}\nnom: {name}\n"
    if source:
        text += f"source: {source}\ncible: {target}\n"
    return f"cartographie/objets/{type_slug}/{key.lower()}.yaml", text


# L'espace des critères : la décision « Remise accordée » accède à Client, influence la
# Règle tarifaire (seul sens qu'ArchiMate permet), le Plafond de remise lui est associé ;
# Panier, Grille tarifaire et Règle de fidélité ne lui sont pas reliés.
FILES: dict[str, str] = dict(
    [
        _type("decision", "Décision", "BusinessProcess", "x-details: dmn\n"),
        _type("document-metier", "Document métier", "BusinessObject"),
        _type("objet-donnees", "Objet de données", "DataObject"),
        _type("principe", "Principe", "Principle"),
        _type("contrainte", "Contrainte", "Constraint"),
        _type("acteur", "Acteur", "BusinessActor"),
        _type("acces", "Accès", "Access"),
        _type("influence", "Influence", "Influence"),
        _type("association", "Association", "Association"),
        _object("decision", "DEC-REMISE", "Remise accordée"),
        _object("document-metier", "OBJ-CLIENT", "Client"),
        _object("document-metier", "OBJ-PANIER", "Panier"),
        _object("objet-donnees", "DAT-TARIF", "Grille tarifaire"),
        _object("principe", "PRI-REGLE", "Règle tarifaire"),
        _object("principe", "PRI-FIDELITE", "Règle de fidélité"),
        _object("contrainte", "CTR-PLAFOND", "Plafond de remise"),
        _object("acteur", "ACT-VENDEUR", "Vendeur"),
        _object("acces", "REL-REMISE-CLIENT", "Lit", "DEC-REMISE", "OBJ-CLIENT"),
        _object("influence", "REL-REMISE-REGLE", "Applique", "DEC-REMISE", "PRI-REGLE"),
        _object("association", "REL-REMISE-PLAFOND", "Borne", "DEC-REMISE", "CTR-PLAFOND"),
    ]
)


# Tous les objets de l'espace qu'un élément peut désigner, par nom (ticket 43d5f5f4).
ALL_NAMES = [
    "Client",
    "Grille tarifaire",
    "Panier",
    "Plafond de remise",
    "Règle de fidélité",
    "Règle tarifaire",
    "Vendeur",
]


@pytest.fixture
def carto(tmp_path: Path) -> Cartographie:
    for path, text in FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    space = read_cartographie(tmp_path)
    assert not space.problems, space.problems
    return space


def _tools(group: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {tool["cle"]: tool for tool in group["outils"]}


# --- Boîte à outils ------------------------------------------------------------------------


def test_boite_a_outils_liee_a_la_decision_d_abord(carto: Cartographie) -> None:
    """Critère 1 : « Client » (accédé) dans « Liés à la décision », posé en Input Data et
    sans avertissement ; la Règle tarifaire (influence) et le Plafond (association) aussi,
    posés en Knowledge Source. Depuis le ticket 43d5f5f4, l'acteur aussi (tous les objets,
    après ceux de l'ancienne table) ; ni relation, ni l'objet détaillé lui-même."""
    linked, others = decision_toolbox(carto, "decision/DEC-REMISE")
    assert (linked["id"], others["id"]) == ("lies", "autres")
    assert list(_tools(linked)) == ["OBJ-CLIENT", "CTR-PLAFOND", "PRI-REGLE"]
    assert list(_tools(others)) == ["OBJ-PANIER", "DAT-TARIF", "PRI-FIDELITE", "ACT-VENDEUR"]
    client = _tools(linked)["OBJ-CLIENT"]
    assert client["element"] == "inputData" and "relation_manquante" not in client
    assert (client["nom"], client["type"], client["ref"]) == (
        "Client",
        "document-metier",
        "document-metier/OBJ-CLIENT",
    )
    assert client["description"] == "OBJ-CLIENT · Document métier"
    assert client["icone"].startswith("<svg")
    assert _tools(linked)["PRI-REGLE"]["element"] == "knowledgeSource"
    assert _tools(others)["DAT-TARIF"]["element"] == "inputData"
    assert _tools(others)["ACT-VENDEUR"]["element"] == "inputData"


def test_un_objet_non_relie_nomme_la_relation_qui_manque(carto: Cartographie) -> None:
    """Critère 2 : Accès (la décision accède à l'objet) pour une Input Data ; Association
    pour une Knowledge Source — ArchiMate ne permet pas d'Influence d'un principe vers un
    processus métier."""
    _linked, others = decision_toolbox(carto, "DEC-REMISE")
    assert _tools(others)["OBJ-PANIER"]["relation_manquante"] == {
        "relation": "Access",
        "source": "decision/DEC-REMISE",
        "source_name": "Remise accordée",
        "target": "document-metier/OBJ-PANIER",
        "target_name": "Panier",
    }
    fidelite = _tools(others)["PRI-FIDELITE"]["relation_manquante"]
    assert (fidelite["relation"], fidelite["source"], fidelite["target"]) == (
        "Association",
        "decision/DEC-REMISE",
        "principe/PRI-FIDELITE",
    )
    # Hors de l'ancienne table (ticket 43d5f5f4) : l'Association, qu'ArchiMate permet,
    # plutôt qu'un Accès d'un processus vers un acteur, qu'il refuserait.
    vendeur = _tools(others)["ACT-VENDEUR"]["relation_manquante"]
    assert (vendeur["relation"], vendeur["source"], vendeur["target"]) == (
        "Association",
        "decision/DEC-REMISE",
        "acteur/ACT-VENDEUR",
    )


def test_sans_objet_detaille_toute_la_boite_sans_avertissement(carto: Cartographie) -> None:
    """Décision non rattachée (« Continuer sans ») : tout l'espace, un seul groupe."""
    [group] = decision_toolbox(carto, None)
    assert group["id"] == "objets" and len(group["outils"]) == 8  # sans les 3 relations
    assert all("relation_manquante" not in tool for tool in group["outils"])
    assert decision_toolbox(carto, "decision/DEC-DISPARUE") == [group]


def _space(tmp_path: Path, files: dict[str, str]) -> Cartographie:
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    (tmp_path / "cartographie").mkdir(exist_ok=True)
    return read_cartographie(tmp_path)


def test_tous_les_objets_meme_hors_de_l_ancienne_table(tmp_path: Path) -> None:
    """Ticket 43d5f5f4, critère 1 (Gael : « par défaut tu mets tous les objets ») : une
    cartographie d'applications et de processus seulement propose ses objets, rangés par
    type, à poser en Input Data."""
    space = _space(
        tmp_path,
        dict(
            [
                _type("processus", "Processus", "BusinessProcess"),
                _type("application", "Application", "ApplicationComponent"),
                _object("processus", "PRC-VENTE", "Vente"),
                _object("application", "APP-CRM", "CRM"),
                _object("application", "APP-CAISSE", "Caisse"),
            ]
        ),
    )
    [group] = decision_toolbox(space, None)
    assert [t["cle"] for t in group["outils"]] == ["APP-CAISSE", "APP-CRM", "PRC-VENTE"]
    assert {t["element"] for t in group["outils"]} == {"inputData"}


def test_cartographie_vide_rien_a_poser(tmp_path: Path) -> None:
    """Ticket 43d5f5f4, critère 2 : sans objet, aucun groupe (l'écran dit « Aucun objet à
    poser »)."""
    space = _space(tmp_path, dict([_type("application", "Application", "ApplicationComponent")]))
    assert decision_toolbox(space, None) == []
    assert decision_attach_choices(space, None, "knowledgeSource") == []


# --- Rattacher après coup (ticket 1112c0c0) --------------------------------------------------


def test_rattachables_d_une_donnee_d_entree(carto: Cartographie) -> None:
    """Ticket 43d5f5f4 : tous les objets (pas les relations, pas l'objet détaillé), triés
    par nom ; chacun dit, s'il n'est pas relié à l'objet détaillé, la relation qui manque
    (Accès pour un objet métier)."""
    choices = decision_attach_choices(carto, "decision/DEC-REMISE", "inputData")
    assert [c["nom"] for c in choices] == ALL_NAMES
    by_key = {c["cle"]: c for c in choices}
    assert "relation_manquante" not in by_key["OBJ-CLIENT"]
    assert by_key["OBJ-PANIER"]["relation_manquante"]["relation"] == "Access"
    assert (by_key["DAT-TARIF"]["type"], by_key["DAT-TARIF"]["ref"]) == (
        "objet-donnees",
        "objet-donnees/DAT-TARIF",
    )


def test_rattachables_d_une_source_de_connaissance(carto: Cartographie) -> None:
    """Ticket 43d5f5f4, critère 5 : tous les objets aussi pour une Knowledge Source ;
    Association quand un principe n'est pas relié."""
    choices = decision_attach_choices(carto, "decision/DEC-REMISE", "knowledgeSource")
    assert [c["nom"] for c in choices] == ALL_NAMES
    by_key = {c["cle"]: c for c in choices}
    assert by_key["PRI-FIDELITE"]["relation_manquante"]["relation"] == "Association"
    assert "relation_manquante" not in by_key["PRI-REGLE"]


def test_rattachables_sans_objet_detaille_ni_element_connu(carto: Cartographie) -> None:
    """Décision non rattachée : les mêmes objets, sans avertissement. Élément inconnu
    (service de décision, annotation…) : rien à proposer."""
    choices = decision_attach_choices(carto, None, "inputData")
    assert len(choices) == 8 and all("relation_manquante" not in c for c in choices)
    assert decision_attach_choices(carto, "decision/DEC-REMISE", "decisionService") == []
    assert decision_attach_choices(carto, "decision/DEC-REMISE", "textAnnotation") == []


@pytest.mark.parametrize("element", ["decision", "bkm", "businessKnowledgeModel"])
def test_rattachables_d_une_decision_ou_d_un_bkm(carto: Cartographie, element: str) -> None:
    """Ticket 99d61588 : une décision ou un BKM se rattache comme une Input Data, à tous
    les objets (pas les relations, pas l'objet détaillé) ; `bkm` est le nom du composant."""
    choices = decision_attach_choices(carto, "decision/DEC-REMISE", element)
    assert [c["nom"] for c in choices] == ALL_NAMES
    admitted = decision_attach_types(carto, element)
    assert admitted["tous"] is True
    assert admitted["archimate"] == decision_attach_types(carto, "inputData")["archimate"]


def test_types_admis_d_une_donnee_d_entree(carto: Cartographie) -> None:
    """Ticket 3a4044cb : les types ArchiMate attendus et les types de l'espace bâtis
    dessus, pour que la fenêtre montre aussi les types vides."""
    admitted = decision_attach_types(carto, "inputData")
    # Ticket 43d5f5f4 : tous les types d'objet de l'espace, pas les relations.
    assert admitted["tous"] is True
    assert [a["name"] for a in admitted["archimate"]] == [
        "BusinessObject",
        "DataObject",
        "Constraint",
        "Principle",
        "BusinessActor",
        "BusinessProcess",
    ]
    assert "acces" not in [t["slug"] for t in admitted["types"]]
    assert "objet-donnees" in [t["slug"] for t in admitted["types"]]
    assert decision_attach_types(carto, "decisionService") == {"archimate": [], "types": []}


def test_le_xml_du_composant_est_du_dmn_1_6_lisible() -> None:
    """urban-dmn enregistre en DMN 1.6 (dessin DMNDI 1.5) : lu comme les autres
    versions, et les préfixes `dmn:` / `dmndi:` d'une modification XPath le désignent."""
    decision = parse_decision(SAVED)
    assert (decision.version, decision.has_diagram) == ("1.6", True)
    assert {(r.kind, r.key) for r in decision.references} == {
        ("definitions", "DEC-REMISE"),
        ("input_data", "OBJ-CLIENT"),
        ("knowledge_source", "PRI-REGLE"),
    }
    path = "/dmn:definitions/dmndi:DMNDI/dmndi:DMNDiagram/@name"
    patched = apply_xml(SAVED, [Operation("set", path, "Vue principale")])
    assert 'name="Vue principale"' in patched


# --- Par l'API -----------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    return space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/decisions{rest}"


async def _create(space: ApiSpace, key: str, detail: str | None) -> None:
    body = {"key": key, "name": "Remise accordée", "detail_of": detail}
    answer = await space.client.post(_url(space), json=body)
    assert answer.status_code == 201, answer.text


async def test_api_boite_a_outils(space: ApiSpace) -> None:
    await _create(space, "DMN-REMISE", "decision/DEC-REMISE")
    tools = (await space.client.get(_url(space, "/DMN-REMISE/outils"))).json()
    assert tools["detail_of"] == "DEC-REMISE"
    assert [g["id"] for g in tools["groupes"]] == ["lies", "autres"]
    assert tools["groupes"][0]["outils"][0]["cle"] == "OBJ-CLIENT"
    absent = await space.client.get(_url(space, "/DMN-ABSENTE/outils"))
    assert (absent.status_code, absent.json()["error"]) == (404, "carto_decision_not_found")


async def test_api_rattachables(space: ApiSpace) -> None:
    await _create(space, "DMN-REMISE", "decision/DEC-REMISE")
    answer = await space.client.get(_url(space, "/DMN-REMISE/rattachables?element=inputData"))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["element"] == "inputData"
    assert [o["nom"] for o in body["objets"]] == ALL_NAMES
    assert body["tous"] is True
    absent = await space.client.get(_url(space, "/DMN-ABSENTE/rattachables?element=inputData"))
    assert (absent.status_code, absent.json()["error"]) == (404, "carto_decision_not_found")
    # Ticket 99d61588 : décision et BKM aussi ; une nature inconnue reste une liste vide.
    for element in ("decision", "bkm"):
        answer = await space.client.get(_url(space, f"/DMN-REMISE/rattachables?element={element}"))
        assert [o["nom"] for o in answer.json()["objets"]] == ALL_NAMES, element
    other = await space.client.get(_url(space, "/DMN-REMISE/rattachables?element=decisionService"))
    assert other.json()["objets"] == []


async def test_api_enregistrer_le_xml_reel_du_composant(space: ApiSpace) -> None:
    """Critères 3 et 4 : le XML rendu par urban-dmn s'enregistre tel quel (commit local
    dans le brouillon) ; rouvert, il vient avec les noms à jour des objets rattachés."""
    await _create(space, "DMN-REMISE", "decision/DEC-REMISE")
    saved = await space.client.put(_url(space, "/DMN-REMISE"), json={"content": SAVED})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["version"], body["errors"], body["inputs"], body["sources"]) == ("1.6", 0, 1, 1)
    assert body["state"] == "created"
    content = (await space.client.get(_url(space, "/DMN-REMISE/contenu"))).json()
    assert content["content"] == SAVED
    # OBJ-CLIENT renommé : la décision rouverte reçoit le nouveau nom.
    forge_edit(space, dict([_object("document-metier", "OBJ-CLIENT", "Client final")]))
    reopened = (await space.client.get(_url(space, "/DMN-REMISE/contenu"))).json()
    names = {r["cle"]: r["nom"] for r in reopened["references"]}
    assert names == {
        "DEC-REMISE": "Remise accordée",
        "OBJ-CLIENT": "Client final",
        "PRI-REGLE": "Règle tarifaire",
    }


async def test_api_poser_une_application(space: ApiSpace) -> None:
    """Ticket 43d5f5f4, critère 3 : une application posée (Input Data) s'enregistre, et la
    relecture ne signale aucun problème."""
    forge_edit(
        space,
        dict(
            [
                _type("application", "Application", "ApplicationComponent"),
                _object("application", "APP-CRM", "CRM"),
            ]
        ),
    )
    await _create(space, "DMN-REMISE", "decision/DEC-REMISE")
    tools = (await space.client.get(_url(space, "/DMN-REMISE/outils"))).json()
    crm = next(t for g in tools["groupes"] for t in g["outils"] if t["cle"] == "APP-CRM")
    assert crm["element"] == "inputData"
    content = SAVED.replace(
        'cle="OBJ-CLIENT" type="document-metier"', 'cle="APP-CRM" type="application"'
    )
    saved = await space.client.put(_url(space, "/DMN-REMISE"), json={"content": content})
    assert saved.status_code == 200, saved.text
    assert saved.json()["errors"] == 0
    reopened = (await space.client.get(_url(space, "/DMN-REMISE"))).json()
    assert reopened["problems"] == []


async def test_api_enregistrer_refuse_et_n_ecrit_rien(space: ApiSpace) -> None:
    """Critère 4 : contrôlé comme tout fichier DMN ; refusé sinon, rien n'est écrit."""
    await _create(space, "DMN-REMISE", None)
    before = (await space.client.get(_url(space, "/DMN-REMISE/contenu"))).json()["content"]
    unknown = with_detail(new_decision_xml("DMN-REMISE", "Remise"), "DEC-ABSENTE", "decision")
    refused = await space.client.put(_url(space, "/DMN-REMISE"), json={"content": unknown})
    assert refused.json()["error"] == "carto_decision_invalid"
    assert {p["code"] for p in refused.json()["error_args"]["problems"]} == {
        "decision_reference_unknown"
    }
    unreadable = await space.client.put(_url(space, "/DMN-REMISE"), json={"content": "<pas du dmn"})
    assert unreadable.json()["error"] == "carto_decision_unreadable"
    after = (await space.client.get(_url(space, "/DMN-REMISE/contenu"))).json()["content"]
    assert after == before
    absent = await space.client.put(_url(space, "/DMN-ABSENTE"), json={"content": SAVED})
    assert absent.json()["error"] == "carto_decision_not_found"


async def test_api_droits(app: FastAPI, space: ApiSpace) -> None:
    """Critère 5 : sans « Cartographie : modifier », lecture (contenu, boîte à outils)
    mais pas d'enregistrement."""
    forge_edit(space, {"cartographie/decisions/dmn-lu.dmn": new_decision_xml("DMN-LU", "Lu")})
    await create_plain_user(app, "ana@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur-carto', '{spaces:read,cartographie:read}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, reader)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ana:
        await login(ana, "ana@example.org", PASSWORD)
        assert (await ana.get(_url(space, "/DMN-LU/contenu"))).status_code == 200
        assert (await ana.get(_url(space, "/DMN-LU/outils"))).status_code == 200
        refused = await ana.put(
            _url(space, "/DMN-LU"), json={"content": new_decision_xml("DMN-LU", "Lu")}
        )
        assert refused.status_code == 403


async def test_le_composant_est_servi_par_l_application(client: AsyncClient) -> None:
    """Le paquet urban-dmn est servi sous /api/dmn, jamais par un CDN."""
    script = await client.get("/api/dmn/urban-dmn.js")
    assert script.status_code == 200 and "urban-dmn" in script.text[:200_000]
    assert (await client.get("/api/dmn/urban-dmn.css")).status_code == 200
