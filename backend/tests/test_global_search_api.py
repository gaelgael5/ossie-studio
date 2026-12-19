"""La recherche globale par l'API : la fenêtre que Ctrl+K (⌘K sur Mac) ouvre de n'importe
quel écran (écran « Recherche globale » des maquettes, décisions de Gael du 16/12/2026).

Elle cherche les noms de ce que l'index des documents connaît, dans la vue de la personne,
section par section, avec le droit de lecture de chaque type.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.decision import new_decision_xml
from ossie_studio.cartographie.process import new_process_xml
from ossie_studio.doc_index.extract import INDEXER_VERSION, index_file
from ossie_studio.global_search.catalog import forget_catalogs
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, draft_write, forge_edit, make_api_space
from tests.test_kind_rights_cartographie import READ, SRV, _profile, _team_member
from tests.test_kind_rights_cartographie import _as as _team_client

PASSWORD = "motdepasse-solide"


def _referentiel(title: str, internal: bool = False) -> str:
    model: dict[str, Any] = {
        "title": title,
        "type": "object",
        "x-key": ["code"],
        "required": ["code"],
        "properties": {"code": {"type": "string"}, "nom": {"type": "string"}},
    }
    if internal:
        model["x-interne"] = True
    return yaml.safe_dump(model, allow_unicode=True)


# Une boutique en ligne : des commandes, des clients, des pays.
FILES: dict[str, str | None] = {
    "cartographie/types/objet-metier.schema.yaml": "title: Objet métier\ntype: object\n",
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    ),
    "cartographie/objets/objet-metier/obj-commande.yaml": (
        "cle: OBJ-COMMANDE\ntype: objet-metier\nnom: Commande\n"
    ),
    "cartographie/objets/objet-metier/obj-commande-client.yaml": (
        "cle: OBJ-COMMANDE-CLIENT\ntype: objet-metier\nnom: Commande client\n"
    ),
    "cartographie/objets/objet-metier/obj-client.yaml": (
        "cle: OBJ-CLIENT\ntype: objet-metier\nnom: Client\n"
    ),
    "cartographie/objets/application/app-caisse.yaml": (
        "cle: APP-CAISSE\ntype: application\nnom: Caisse\n"
    ),
    # Des serveurs et des flux : ce qu'une personne peut ne pas avoir le droit de voir.
    "cartographie/types/serveur.schema.yaml": "title: Serveur\nx-archimate: Node\ntype: object\n",
    "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
    "cartographie/objets/serveur/srv-1.yaml": "cle: SRV-1\ntype: serveur\nnom: Stock principal\n",
    "cartographie/objets/serveur/srv-2.yaml": "cle: SRV-2\ntype: serveur\nnom: Stock de secours\n",
    "cartographie/objets/flux/flx-as.yaml": (
        "cle: FLX-AS\ntype: flux\nnom: Lecture du stock\n"
        "source: application/APP-CAISSE\ncible: serveur/SRV-1\n"
    ),
    "cartographie/objets/flux/flx-ss.yaml": (
        "cle: FLX-SS\ntype: flux\nnom: Copie du stock\n"
        "source: serveur/SRV-1\ncible: serveur/SRV-2\n"
    ),
    "cartographie/regles/standard.rules.yaml": "lang: fr\n",
    # Un contrat de flux, dont la caisse est propriétaire.
    "contrats/ventes.ctr-tickets.contrat.yaml": (
        "cle: CTR-TICKETS\nnom: Tickets de caisse\nformat: openapi\n"
        "proprietaire: application/APP-CAISSE\n"
    ),
    "cartographie/modeles/vue-commandes.graphique.yaml": "vues: {}\n",
    "cartographie/modeles/vue-commandes.modele.yaml": (
        "id: MOD-COMMANDES\nnom: Vue des commandes\n"
        "regles: cartographie/regles/standard.rules.yaml\n"
        "graphique: cartographie/modeles/vue-commandes.graphique.yaml\n"
        "documents: []\nelements: []\nrelationships: []\nvues: []\n"
    ),
    "cartographie/processus/prc-prise-commande.bpmn": new_process_xml(
        "PRC-PRISE-COMMANDE", "Prise de commande en ligne"
    ),
    "cartographie/decisions/dmn-remise.dmn": new_decision_xml("DMN-REMISE", "Remise client"),
    "documentation/guides/passer-commande.md": "# Passer une commande\n",
    "documentation/guides/retours.md": "# Retours et remboursements\n",
    "referentiels/pays/modele.schema.yaml": _referentiel("Pays"),
    "referentiels/pays/valeurs.json": json.dumps(
        [{"code": "FR", "nom": "France"}, {"code": "BE", "nom": "Belgique"}]
    ),
    "referentiels/icones/modele.schema.yaml": _referentiel("Icônes de commande", internal=True),
    "referentiels/icones/valeurs.json": json.dumps([{"code": "star", "nom": "Étoile"}]),
    # Le glossaire : le texte d'une définition parle de commandes, mais seuls ses noms
    # (terme, synonymes, mot dans une autre culture) sont cherchés.
    "definitions/client-fidele.yaml": (
        "cle: client-fidele\nterme: Client fidèle\n"
        "definition: Client qui passe au moins une commande par mois.\n"
        "synonymes:\n- habitué\n- terme: loyal customer\n  culture: en-GB\n"
        "cultures:\n- culture: de\n  terme: Stammkunde\n"
    ),
    "definitions/panier-moyen.yaml": (
        "cle: panier-moyen\nterme: Panier moyen\ndefinition: Montant moyen d'une commande.\n"
    ),
    "definitions/_modele/definition.schema.yaml": "type: object\nproperties: {}\n",
}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    forget_catalogs()
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, FILES)
    return api_space


async def _search(client: AsyncClient, space: ApiSpace, q: str, **params: Any) -> Any:
    response = await client.get(f"{space.base}/recherche", params={"q": q, **params})
    assert response.status_code == 200, response.text
    return response.json()


def _names(found: Any, section: str) -> list[str]:
    [listed] = [s for s in found["sections"] if s["key"] == section]
    return [r["name"] for r in listed["results"]]


def _totals(found: Any) -> dict[str, int]:
    return {s["key"]: s["total"] for s in found["sections"]}


async def _as(app: FastAPI, email: str, capabilities: list[str]) -> AsyncClient:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            email,
            capabilities,
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, profile)
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await login(client, email, PASSWORD)
    return client


async def test_cherche_les_noms_section_par_section(space: ApiSpace) -> None:
    """Chaque section dans l'ordre des puces, avec son total ; dans une section, le nom
    exact d'abord, puis celui qui commence par la recherche, puis celui dont un mot
    commence par elle. Le meilleur résultat est le premier de tous."""
    found = await _search(space.client, space, "commande")
    assert [s["key"] for s in found["sections"]] == [
        "cartographie",
        "contrats",
        "referentiels",
        "definitions",
        "documentation",
        "collecte",
        "gouvernance",
    ]
    assert _names(found, "cartographie") == [
        "Commande",
        "Commande client",
        "Vue des commandes",
        "Prise de commande en ligne",
    ]
    assert _names(found, "documentation") == ["Passer une commande"]
    assert _names(found, "referentiels") == ["Icônes de commande"]
    assert _totals(found) == {
        "cartographie": 4,
        "contrats": 0,
        "referentiels": 1,
        "definitions": 0,
        "documentation": 1,
        "collecte": 0,
        "gouvernance": 0,
    }
    assert found["total"] == 6
    assert found["best"] == {
        "section": "cartographie",
        "document_type": "carto_objet",
        "identity": {"type": "objet-metier", "key": "OBJ-COMMANDE"},
        "name": "Commande",
        "context": "Objet métier",
        "path": "cartographie/objets/objet-metier/obj-commande.yaml",
        "url": "/cartographie/objets/objet-metier/OBJ-COMMANDE",
        "match": "name",
    }


async def test_chaque_resultat_mene_a_sa_page(space: ApiSpace) -> None:
    """Le lien ouvre la page qui montre le document, le document ouvert dans l'espace
    Documentation."""
    found = await _search(space.client, space, "commande")
    urls = {r["name"]: r["url"] for s in found["sections"] for r in s["results"]}
    assert urls == {
        "Commande": "/cartographie/objets/objet-metier/OBJ-COMMANDE",
        "Commande client": "/cartographie/objets/objet-metier/OBJ-COMMANDE-CLIENT",
        "Vue des commandes": "/cartographie/modeles/vue-commandes",
        "Prise de commande en ligne": "/cartographie/processus/PRC-PRISE-COMMANDE",
        "Icônes de commande": "/referentiels/icones",
        "Passer une commande": "/documentation?doc=guides%2Fpasser-commande",
    }


async def test_sans_casse_ni_accents_et_tous_les_mots(space: ApiSpace) -> None:
    """Chaque mot cherché doit se lire, sans casse ni accents, dans l'ordre qu'on veut."""
    found = await _search(space.client, space, "LIGNE prise")
    assert found["total"] == 1
    assert found["best"]["name"] == "Prise de commande en ligne"
    found = await _search(space.client, space, "icones")
    assert _names(found, "referentiels") == ["Icônes de commande"]
    assert (await _search(space.client, space, "commande inconnue"))["total"] == 0


async def test_operateurs_et_ou_non(space: ApiSpace) -> None:
    """« & », « | », « ! », guillemets (ticket 8e48b01c) ; une saisie mal formée se lit
    sans erreur ; sans mot à trouver (« !commande » seul), aucun résultat."""

    async def names(q: str) -> list[str]:
        return _names(await _search(space.client, space, q, section="cartographie"), "cartographie")

    assert await names("commande & !client") == [
        "Commande",
        "Vue des commandes",
        "Prise de commande en ligne",
    ]
    assert await names("caisse | remise") == ["Caisse", "Remise client"]
    assert await names('"commande client"') == ["Commande client"]
    assert await names("(caisse | stock) & !secours & !copie") == [
        "Caisse",
        "Stock principal",
        "Lecture du stock",
    ]
    assert await names("commande & (") == await names("commande")
    assert (await _search(space.client, space, "!commande"))["total"] == 0
    assert (await _search(space.client, space, "& | ( )"))["total"] == 0


async def test_trouve_aussi_par_l_identite(space: ApiSpace) -> None:
    """Une clé trouve son document, marqué trouvé par son identité ; le nom passe avant."""
    found = await _search(space.client, space, "app-caisse")
    assert found["best"]["name"] == "Caisse"
    assert found["best"]["match"] == "identity"
    found = await _search(space.client, space, "remise")
    assert found["best"]["name"] == "Remise client"
    assert found["best"]["match"] == "name"


async def test_trouve_dans_ce_que_l_index_rend_cherchable(space: ApiSpace) -> None:
    """Une valeur de référentiel se trouve par ses propriétés, avec son référentiel pour
    contexte ; le nom de son référentiel seul ne la trouve pas."""
    found = await _search(space.client, space, "belgique")
    assert found["best"]["identity"] == {"referentiel": "pays", "key": "BE"}
    assert (found["best"]["name"], found["best"]["context"]) == ("BE", "Pays")
    assert found["best"]["match"] == "content"
    assert _names(await _search(space.client, space, "pays"), "referentiels") == ["Pays"]


async def test_une_seule_section_et_sa_limite(space: ApiSpace) -> None:
    """Limitée à une section, la recherche n'en rend que les résultats ; les autres
    sections gardent leur total (les puces les montrent)."""
    found = await _search(space.client, space, "commande", section="cartographie", limit=2)
    assert _names(found, "cartographie") == ["Commande", "Commande client"]
    assert _names(found, "documentation") == []
    assert _totals(found)["cartographie"] == 4
    assert _totals(found)["documentation"] == 1
    refused = await space.client.get(
        f"{space.base}/recherche", params={"q": "commande", "section": "inconnue"}
    )
    assert refused.status_code == 422


async def test_recherche_vide(space: ApiSpace) -> None:
    found = await _search(space.client, space, "   ")
    assert found["total"] == 0 and found["best"] is None
    assert all(s["results"] == [] and s["total"] == 0 for s in found["sections"])


async def test_suit_les_changements_de_la_branche(space: ApiSpace) -> None:
    """Ce qui est gardé en mémoire se refait quand la branche change."""
    assert (await _search(space.client, space, "fournisseur"))["total"] == 0
    forge_edit(
        space,
        {
            "cartographie/objets/objet-metier/obj-commande-fournisseur.yaml": (
                "cle: OBJ-COMMANDE-FOURNISSEUR\ntype: objet-metier\nnom: Commande fournisseur\n"
            )
        },
    )
    found = await _search(space.client, space, "fournisseur")
    assert _names(found, "cartographie") == ["Commande fournisseur"]


async def test_chaque_section_suit_son_droit_de_lecture(app: FastAPI, space: ApiSpace) -> None:
    """Seules les sections que la personne peut lire sont cherchées ; sans aucun droit de
    lecture d'un type cherché, la recherche est refusée."""
    reader = await _as(app, "ana@example.org", ["spaces:read", "documentation:read"])
    try:
        found = await _search(reader, space, "commande")
        assert [s["key"] for s in found["sections"]] == ["documentation"]
        assert _names(found, "documentation") == ["Passer une commande"]
        assert found["best"]["name"] == "Passer une commande"
    finally:
        await reader.aclose()
    outsider = await _as(app, "bob@example.org", ["spaces:read"])
    try:
        refused = await outsider.get(f"{space.base}/recherche", params={"q": "commande"})
        assert refused.status_code == 403
    finally:
        await outsider.aclose()


async def test_referentiel_interne_cache_sans_le_droit(app: FastAPI, space: ApiSpace) -> None:
    """Un référentiel interne, ses valeurs comprises, n'est trouvé qu'avec le droit de lire
    les référentiels internes, comme sur l'écran."""
    reader = await _as(app, "eve@example.org", ["spaces:read", "referentiels:read"])
    try:
        assert (await _search(reader, space, "icones"))["total"] == 0
        assert (await _search(reader, space, "etoile"))["total"] == 0
        assert _names(await _search(reader, space, "pays"), "referentiels") == ["Pays"]
    finally:
        await reader.aclose()
    internal = await _as(
        app,
        "joe@example.org",
        ["spaces:read", "referentiels:read", "referentiels:internal_read"],
    )
    try:
        assert (await _search(internal, space, "icones"))["total"] == 1
    finally:
        await internal.aclose()


async def test_objet_ferme_trouve_mais_marque(app: FastAPI, space: ApiSpace) -> None:
    """Sans le droit de voir les Serveurs : un serveur reste trouvé, marqué
    `viewable: false` (seule sa page est refusée) ; une relation vers un serveur reste
    trouvée, une relation entre deux serveurs ne l'est pas (comme la liste des objets)."""
    everything = await _search(space.client, space, "stock")
    assert sorted(_names(everything, "cartographie")) == [
        "Copie du stock",
        "Lecture du stock",
        "Stock de secours",
        "Stock principal",
    ]
    assert all("viewable" not in r for r in everything["sections"][0]["results"])
    await _team_member(app, "ana@example.org", await _profile(app, READ, {SRV: []}))
    async with _team_client(app, "ana@example.org") as ana:
        found = await _search(ana, space, "stock")
    results = {r["name"]: r for r in found["sections"][0]["results"]}
    assert sorted(results) == ["Lecture du stock", "Stock de secours", "Stock principal"]
    assert results["Stock principal"]["viewable"] is False
    assert results["Stock principal"]["context"] == "Serveur"
    assert "viewable" not in results["Lecture du stock"]


async def test_nomme_le_proprietaire(app: FastAPI, space: ApiSpace) -> None:
    """Un résultat qui a un propriétaire (un contrat de flux) le porte : sa référence, son
    nom et le titre de son type. Sans le droit de lire la cartographie, la référence seule,
    celle que le contrat porte déjà."""
    found = await _search(space.client, space, "tickets")
    [result] = [r for s in found["sections"] for r in s["results"]]
    assert result["owner"] == {
        "ref": "application/APP-CAISSE",
        "name": "Caisse",
        "type_title": "Application",
    }
    assert found["best"]["owner"]["name"] == "Caisse"
    assert "owner" not in (await _search(space.client, space, "stock"))["best"]
    reader = await _as(app, "lea@example.org", ["spaces:read", "contrats:read"])
    try:
        alone = await _search(reader, space, "tickets")
        assert alone["best"]["owner"] == {"ref": "application/APP-CAISSE"}
    finally:
        await reader.aclose()


# --- Les définitions du glossaire -----------------------------------------------------------


def test_l_index_retient_les_definitions() -> None:
    """Une définition est le document `definition` de sa clé (celle du chemin), nommé par
    son terme, avec ses autres noms ; le modèle des définitions n'en est pas une ; un
    fichier illisible reste le document de sa clé."""
    path = "definitions/client-fidele.yaml"
    found = index_file(path, str(FILES[path]).encode())
    [doc] = found.documents
    assert (doc.document_type, doc.identity, doc.name) == (
        "definition",
        {"key": "client-fidele"},
        "Client fidèle",
    )
    assert doc.fields == {
        "readable": True,
        "synonyms": ["habitué", "loyal customer"],
        "cultures": ["Stammkunde"],
    }
    assert (found.keys, found.refs) == ([f"path:{path}", "definition:client-fidele"], [])
    model = "definitions/_modele/definition.schema.yaml"
    assert index_file(model, b"type: object\n").documents == []
    [broken] = index_file("definitions/casse.yaml", b"- une liste\n").documents
    assert (broken.identity, broken.name, broken.fields) == (
        {"key": "casse"},
        "casse",
        {"readable": False},
    )
    assert INDEXER_VERSION >= 35


async def test_trouve_les_definitions_par_leurs_noms(space: ApiSpace) -> None:
    """Le terme d'abord, puis un synonyme ou le mot dans une autre culture (trouvés comme
    un contenu) ; le texte de la définition n'est pas cherché. Le lien ouvre sa fiche."""
    found = await _search(space.client, space, "client fidele")
    assert found["best"] == {
        "section": "definitions",
        "document_type": "definition",
        "identity": {"key": "client-fidele"},
        "name": "Client fidèle",
        "context": "",
        "path": "definitions/client-fidele.yaml",
        "url": "/definitions/client-fidele",
        "match": "name",
    }
    for other_name in ("habitue", "loyal customer", "stammkunde"):
        found = await _search(space.client, space, other_name)
        assert _names(found, "definitions") == ["Client fidèle"], other_name
        assert found["best"]["match"] == "content"
    assert _names(await _search(space.client, space, "panier"), "definitions") == ["Panier moyen"]
    assert _totals(await _search(space.client, space, "mois"))["definitions"] == 0


async def test_les_definitions_suivent_leur_droit_et_la_branche(
    app: FastAPI, space: ApiSpace
) -> None:
    """Avec le seul droit de lire les définitions, seule leur section est cherchée ; une
    définition ajoutée sur la branche est trouvée (le dossier est suivi)."""
    reader = await _as(app, "lea@example.org", ["spaces:read", "definitions:read"])
    try:
        found = await _search(reader, space, "panier")
        assert [s["key"] for s in found["sections"]] == ["definitions"]
        assert _names(found, "definitions") == ["Panier moyen"]
        assert (await _search(reader, space, "livraison"))["total"] == 0
        forge_edit(
            space,
            {
                "definitions/delai-de-livraison.yaml": (
                    "cle: delai-de-livraison\nterme: Délai de livraison\n"
                    "definition: Jours entre la commande et la réception.\n"
                )
            },
        )
        assert _names(await _search(reader, space, "livraison"), "definitions") == [
            "Délai de livraison"
        ]
    finally:
        await reader.aclose()


async def test_la_description_du_brouillon_n_est_cherchee_que_dans_le_brouillon(
    app: FastAPI, space: ApiSpace
) -> None:
    """Ticket feb1dd99 : la description d'un modèle est cherchée dans la vue de la personne.
    Écrite dans le brouillon de l'administrateur, elle le trouve chez lui ; une autre
    personne, qui lit la vue publiée, ne le trouve pas par elle tant qu'elle n'est pas
    publiée. Sans le droit de lire la cartographie, le modèle n'apparaît jamais."""
    assert (await _search(space.client, space, "facturation"))["total"] == 0
    model = yaml.safe_load(FILES["cartographie/modeles/vue-commandes.modele.yaml"] or "")
    model["description"] = "Le circuit de facturation des commandes."
    await draft_write(app, space, "cartographie/modeles/vue-commandes.modele.yaml", model)
    found = await _search(space.client, space, "facturation")
    assert _names(found, "cartographie") == ["Vue des commandes"]
    assert found["best"]["match"] == "content"
    reader = await _as(app, "ines@example.org", ["spaces:read", "cartographie:read"])
    try:
        assert (await _search(reader, space, "facturation"))["total"] == 0
        assert _names(await _search(reader, space, "vue des commandes"), "cartographie") == [
            "Vue des commandes"
        ]
    finally:
        await reader.aclose()
    outsider = await _as(app, "omar@example.org", ["spaces:read", "documentation:read"])
    try:
        found = await _search(outsider, space, "facturation")
        assert [s["key"] for s in found["sections"]] == ["documentation"]
        assert found["total"] == 0
    finally:
        await outsider.aclose()
