"""Chercher les doublons présumés parmi les contrats, pour les associer (Gael, 18/12/2026) :
`contrats/duplicates.py` et la route `contrats/associer/doublons`. Une librairie inventée."""

from __future__ import annotations

from fastapi import FastAPI

from ossie_studio.contrats.duplicates import (
    METHODS,
    NAME,
    SAME_CONTENT,
    Candidate,
    find_duplicates,
    name_words,
)
from tests.space_fixture import ApiSpace
from tests.test_contrats_associate import _V1, _V1_AUTRE, _create, space  # noqa: F401
from tests.test_contrats_compare import _REQUIRED_SUR_PROPRIETE

M = frozenset


def test_les_mots_qui_distinguent_un_nom() -> None:
    assert name_words("CTR OPENAPI Catalogue-Livres v2") == {"catalogue", "livres"}
    assert name_words("Catalogue des livres 1.0") == {"catalogue", "des", "livres"}


def test_trois_indices_et_des_lignes_par_format() -> None:
    found = find_duplicates(
        [
            Candidate("CTR-A", "Catalogue", "openapi", M({"GET /livres", "GET /auteurs"}), "d1"),
            Candidate("CTR-B", "Autre nom", "openapi", M({"GET /livres", "GET /auteurs"}), "d1"),
            # Proche de B par ses méthodes : la même ligne, de proche en proche.
            Candidate("CTR-C", "Encore", "openapi", M({"GET /livres", "GET /auteurs", "POST /x"})),
            # Même nom que A mais un autre format : jamais avec A.
            Candidate("CTR-D", "OPENAPI Catalogue", "wsdl"),
            Candidate("CTR-E", "CTR Catalogue v2", "wsdl"),
            Candidate("CTR-F", "Paiements", "openapi", M({"POST /paiements"})),
        ]
    )
    assert [g.keys for g in found] == [["CTR-A", "CTR-B", "CTR-C"], ["CTR-D", "CTR-E"]]
    reasons = {(p.a, p.b): p.reasons for p in found[0].pairs}
    assert reasons[("CTR-A", "CTR-B")] == [SAME_CONTENT, METHODS]
    assert reasons[("CTR-A", "CTR-C")] == [METHODS]
    assert found[1].pairs[0].reasons == [NAME]


def test_une_methode_trop_commune_ne_rapproche_personne() -> None:
    many = [
        Candidate(f"CTR-{i:02}", f"Rayon{i}", "openapi", M({"GET /health", f"GET /x{i}"}))
        for i in range(50)
    ]
    assert find_duplicates(many) == []


async def test_route_rend_les_lignes(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    await _create(space, "CTR-LIVRES", content=_V1)
    await _create(space, "CTR-LIVRES-GW", content=_V1)
    await _create(space, "CTR-AUTEURS", content=_V1_AUTRE)
    response = await space.client.get(f"{space.base}/contrats/associer/doublons")
    assert response.status_code == 200, response.text
    [group] = response.json()["groups"]
    assert [c["key"] for c in group["contracts"]] == ["CTR-LIVRES", "CTR-LIVRES-GW"]
    assert group["contracts"][0]["latest_version"] == "v1"
    assert group["pairs"][0]["reasons"][0] == SAME_CONTENT
    assert group["owners_differ"] is False


def test_jamais_entre_deux_domaines_mais_entre_deux_proprietaires() -> None:
    """Gael, 19/12/2026 : le même contenu dans deux domaines n'est pas un doublon à associer ;
    chez deux propriétaires, si (une application séparée en deux modules)."""
    same = M({"GET /livres", "GET /auteurs"})

    def contract(key: str, domain: str, owner: str = "") -> Candidate:
        return Candidate(key, "Catalogue", "openapi", same, "d1", domain=domain, owner=owner)

    found = find_duplicates(
        [
            contract("CTR-A", "ventes", "application/APP-BOUTIQUE"),
            contract("CTR-B", "ventes", "application/APP-BOUTIQUE"),
            contract("CTR-C", "ventes", "application/APP-STOCK"),
            contract("CTR-D", "stock", "application/APP-BOUTIQUE"),
            contract("CTR-E", "ventes"),
            contract("CTR-F", "ventes"),
        ]
    )
    assert [g.keys for g in found] == [["CTR-A", "CTR-B", "CTR-C", "CTR-E", "CTR-F"]]


def test_un_nom_proche_sans_methode_commune_ne_suffit_pas() -> None:
    """Gael, 19/12/2026 : « Suivi » et « Suivi API » sans aucune méthode commune remontaient
    par le seul nom. Les méthodes lisibles décident ; illisibles, le nom suffit encore."""
    found = find_duplicates(
        [
            Candidate("CTR-A", "Suivi", "openapi", M({"GET /suivi/{id}"})),
            Candidate("CTR-B", "Suivi API", "openapi", M({"GET /Suivi/Dernier", "POST /x"})),
            Candidate("CTR-C", "Stock", "wsdl"),
            Candidate("CTR-D", "Stock API", "wsdl"),
        ]
    )
    assert [g.keys for g in found] == [["CTR-C", "CTR-D"]]


async def test_route_limitee_au_domaine(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    await _create(space, "CTR-LIVRES", content=_V1)
    await _create(space, "CTR-LIVRES-GW", content=_V1)
    url = f"{space.base}/contrats/associer/doublons"
    assert len((await space.client.get(url, params={"domaine": "ventes"})).json()["groups"]) == 1
    assert (await space.client.get(url, params={"domaine": "stock"})).json()["groups"] == []


def test_une_methode_generique_ne_rapproche_personne() -> None:
    """Gael, 19/12/2026 : les méthodes de santé qu'un socle commun ajoute à chaque service
    rapprochaient des contrats de services différents à 100 %. Portées par plus de
    `GENERIC_LIMIT` contrats de l'espace (tous domaines), elles ne comptent plus ; les
    méthodes propres d'un même contrat vu sous deux vues le rapprochent toujours."""
    health = {"GET /sante/version", "GET /sante/ping"}
    services = ["Paniers", "Factures", "Livraisons", "Clients", "Avis", "Stocks"]
    many = [
        Candidate(f"CTR-{i}", f"{n} sante", "openapi", M(health), domain="ventes")
        for i, n in enumerate(services)
    ]
    # Une vue directe et une vue passerelle du même contrat : méthodes propres + santé.
    many += [
        Candidate(
            "CTR-P1", "Direct paniers", "openapi", M(health | {"GET /paniers"}), domain="ventes"
        ),
        Candidate(
            "CTR-P2", "Passerelle paniers", "openapi", M(health | {"GET /paniers"}), domain="ventes"
        ),
    ]
    found = find_duplicates(many)
    assert [g.keys for g in found] == [["CTR-P1", "CTR-P2"]]
    assert found[0].pairs[0].reasons == [METHODS]
    # Limitée à un domaine, la recherche voit encore la santé comme générique.
    assert [g.keys for g in find_duplicates(many, domain="ventes")] == [["CTR-P1", "CTR-P2"]]
    assert find_duplicates(many, domain="achats") == []


async def test_route_lit_un_contrat_qui_ecrit_required_vrai(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
) -> None:
    """Ticket D2 : un contrat qui porte `required: true` sur une propriété ne fait plus
    échouer la recherche de doublons."""
    await _create(space, "CTR-LIVRES", content=_V1)
    await _create(space, "CTR-LIVRES-GW", content=_V1)
    await _create(space, "CTR-ANCIEN", content=_REQUIRED_SUR_PROPRIETE)
    response = await space.client.get(f"{space.base}/contrats/associer/doublons")
    assert response.status_code == 200, response.text
    [group] = response.json()["groups"]
    assert [c["key"] for c in group["contracts"]] == ["CTR-LIVRES", "CTR-LIVRES-GW"]
