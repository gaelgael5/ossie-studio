"""Filtre « voisins de X » de `list_documents` sur les objets de la cartographie (ticket
59ccd341) : les relations autour d'un objet en un appel, dans les deux sens, sur 1 à 3
niveaux, avec un décompte calculé sur tous les résultats.

Jeu du ticket : « Portail client » envoie un flux à « Paiement » et en reçoit un
d'« Annuaire » ; « Paiement » envoie un flux à « Comptabilité ». S'y ajoutent, à part : un
CRM dont deux voisins sont reliés entre eux et qu'une association relie à un processus, une
relation d'un objet vers lui-même, un objet sans relation et une clé portée par deux types.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.walk import Link, around, levels
from ossie_studio.mcp_surface import document_type_lists
from ossie_studio.mcp_surface.caller import McpCaller
from tests.space_fixture import ApiSpace, draft_write, forge_edit, make_api_space
from tests.test_mcp_cartographie import AGENT, KEY, _ok, _refused

TYPES = {
    "application": ("Application", "ApplicationComponent"),
    "processus": ("Processus", "BusinessProcess"),
    "flux": ("Flux", "Flow"),
    "association": ("Association", "Association"),
    "acces": ("Accès", "Access"),
}

OBJECTS = {
    "application": {
        "PORTAIL-CLIENT": "Portail client",
        "PAIEMENT": "Paiement",
        "ANNUAIRE": "Annuaire",
        "COMPTABILITE": "Comptabilité",
        "CRM": "CRM",
        "VENTE": "Vente",
        "STOCK": "Stock",
        "FACTURATION": "Facturation",
        "BATCH": "Batch",
        "ISOLE": "Isolé",
        "DOUBLON": "Doublon (application)",
    },
    "processus": {"PRC-COMMANDE": "Prise de commande", "DOUBLON": "Doublon (processus)"},
}

RELATIONS = {
    # (type, clé): (source, cible, nom)
    ("flux", "FLX-PORTAIL-PAIEMENT"): ("PORTAIL-CLIENT", "PAIEMENT", "Paie"),
    ("flux", "FLX-ANNUAIRE-PORTAIL"): ("ANNUAIRE", "PORTAIL-CLIENT", "Identifie"),
    ("flux", "FLX-PAIEMENT-COMPTA"): ("PAIEMENT", "COMPTABILITE", "Comptabilise"),
    ("flux", "FLX-CRM-VENTE"): ("CRM", "VENTE", "Opportunités"),
    ("flux", "FLX-STOCK-CRM"): ("STOCK", "CRM", "Disponibilités"),
    # Deux voisins du CRM reliés entre eux : une relation latérale.
    ("flux", "FLX-VENTE-STOCK"): ("VENTE", "STOCK", "Réservations"),
    ("association", "ASS-CRM-COMMANDE"): ("CRM", "processus/PRC-COMMANDE", "Outille"),
    ("association", "ASS-COMMANDE-FACTURATION"): (
        "processus/PRC-COMMANDE",
        "FACTURATION",
        "Facture",
    ),
    ("flux", "FLX-BATCH-BATCH"): ("BATCH", "BATCH", "Relance"),
}


def _files() -> dict[str, str | None]:
    files: dict[str, str | None] = {
        f"cartographie/types/{slug}.schema.yaml": (
            f"title: {title}\nx-archimate: {arch}\ntype: object\n"
        )
        for slug, (title, arch) in TYPES.items()
    }
    for type_slug, objects in OBJECTS.items():
        for key, name in objects.items():
            files[f"cartographie/objets/{type_slug}/{key.lower()}.yaml"] = (
                f"cle: {key}\ntype: {type_slug}\nnom: {name}\n"
            )
    for (type_slug, key), (source, target, name) in RELATIONS.items():
        files[f"cartographie/objets/{type_slug}/{key.lower()}.yaml"] = (
            f"cle: {key}\ntype: {type_slug}\nsource: {source}\ncible: {target}\nnom: {name}\n"
        )
    return files


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Le jeu publié ; une clé d'API (vue publiée) et un agent connecté (brouillon)."""
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, _files())
    async with app.state.pool.acquire() as conn:
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    callers = {
        KEY: McpCaller(kind="key", ref="k", agent_profile_id=lecture, issuer_id=admin_id),
        AGENT: McpCaller(
            kind="oauth", ref="c", agent_profile_id=lecture, user_id=admin_id, client_id="claude"
        ),
    }

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return callers.get(token)

    app.state.mcp_resolvers.append(resolver)
    return api_space


async def _around(app: FastAPI, space: ApiSpace, token: str = KEY, **args: Any) -> dict[str, Any]:
    return await _ok(app, token, "list_documents", space, document_type="carto_objet", **args)


def _rows(listing: dict[str, Any]) -> list[tuple[str, int, str | None]]:
    return [(d["identity"]["key"], d["level"], d.get("direction")) for d in listing["documents"]]


def _ids(listing: dict[str, Any]) -> set[tuple[str, str]]:
    return {(d["identity"]["type"], d["identity"]["key"]) for d in listing["documents"]}


# --- Critères du ticket, par la primitive ------------------------------------------------


async def test_critere_1_les_deux_sens_en_un_appel(app: FastAPI, space: ApiSpace) -> None:
    found = await _around(app, space, filters={"voisin_de": "application/PORTAIL-CLIENT"})
    assert sorted(_rows(found)) == [
        ("FLX-ANNUAIRE-PORTAIL", 1, "incoming"),
        ("FLX-PORTAIL-PAIEMENT", 1, "outgoing"),
    ]
    [first, _] = found["documents"]
    # Le résumé de chaque relation reste le même que pour `source` et `cible`.
    assert {"source", "target", "archimate", "nature"} <= set(first)
    assert found["neighbourhood"] == {
        "object": "application/PORTAIL-CLIENT",
        "depth": 1,
        "relations": [{"type": "flux", "incoming": 1, "outgoing": 1}],
        "objects_reached": 2,
        "truncated_at_level": None,
        "max_objects": 500,
    }


async def test_critere_2_deux_niveaux(app: FastAPI, space: ApiSpace) -> None:
    found = await _around(app, space, filters={"voisin_de": "PORTAIL-CLIENT", "profondeur": "2"})
    assert _rows(found) == [
        ("FLX-ANNUAIRE-PORTAIL", 1, "incoming"),
        ("FLX-PORTAIL-PAIEMENT", 1, "outgoing"),
        ("FLX-PAIEMENT-COMPTA", 2, None),
    ]
    tally = found["neighbourhood"]
    assert tally["relations"] == [{"type": "flux", "incoming": 1, "outgoing": 1}]
    assert tally["objects_reached"] == 3


async def test_critere_3_un_type_de_relation_sans_occurrence(app: FastAPI, space: ApiSpace) -> None:
    found = await _around(
        app,
        space,
        identity={"type": "acces"},
        filters={"voisin_de": "application/PORTAIL-CLIENT", "profondeur": "3"},
    )
    assert found["documents"] == [] and found["total"] == 0
    assert found["neighbourhood"]["relations"] == []
    assert found["neighbourhood"]["objects_reached"] == 0


async def test_un_seul_type_de_relation_suivi(app: FastAPI, space: ApiSpace) -> None:
    found = await _around(
        app,
        space,
        identity={"type": "association"},
        filters={"voisin_de": "application/CRM", "profondeur": "2"},
    )
    assert _rows(found) == [
        ("ASS-CRM-COMMANDE", 1, "outgoing"),
        ("ASS-COMMANDE-FACTURATION", 2, None),
    ]


async def test_critere_4_une_relation_vers_soi_meme_une_seule_fois(
    app: FastAPI, space: ApiSpace
) -> None:
    found = await _around(app, space, filters={"voisin_de": "application/BATCH"})
    assert _rows(found) == [("FLX-BATCH-BATCH", 1, "both")]
    tally = found["neighbourhood"]
    assert tally["relations"] == [{"type": "flux", "incoming": 1, "outgoing": 1}]
    assert tally["objects_reached"] == 0


async def test_critere_5_objet_sans_relation_ou_inconnu(app: FastAPI, space: ApiSpace) -> None:
    for wanted in ("application/ISOLE", "application/INCONNU"):
        found = await _around(app, space, filters={"voisin_de": wanted, "profondeur": "3"})
        assert found["documents"] == [] and found["total"] == 0
        assert found["neighbourhood"]["objects_reached"] == 0


async def test_critere_6_profondeur_hors_bornes_ou_seule(app: FastAPI, space: ApiSpace) -> None:
    for value in ("0", "4", "deux"):
        refused = await _refused(
            app,
            KEY,
            "list_documents",
            space,
            document_type="carto_objet",
            filters={"voisin_de": "application/CRM", "profondeur": value},
        )
        assert refused["error"] == "list_filter_invalid"
        assert refused["path"] == "$.filters.profondeur"
        assert refused["expected"] == ["1", "2", "3"]
    for name, value in (("profondeur", "2"), ("voisin_type", "application")):
        refused = await _refused(
            app, KEY, "list_documents", space, document_type="carto_objet", filters={name: value}
        )
        assert refused["error"] == "list_filter_invalid"
        assert refused["path"] == f"$.filters.{name}"
        assert "voisin_de" in refused["message"]


async def test_critere_7_pas_avec_source_ou_cible(app: FastAPI, space: ApiSpace) -> None:
    for other in ("source", "cible"):
        refused = await _refused(
            app,
            KEY,
            "list_documents",
            space,
            document_type="carto_objet",
            filters={"voisin_de": "application/CRM", other: "application/CRM"},
        )
        assert refused["error"] == "list_filter_invalid"
        assert refused["path"] == "$.filters.voisin_de"
        assert other in refused["message"]


async def test_critere_8_une_relation_et_le_decompte_complet(app: FastAPI, space: ApiSpace) -> None:
    found = await _around(
        app, space, filters={"voisin_de": "application/CRM", "profondeur": "2"}, limit=1
    )
    assert len(found["documents"]) == 1
    assert found["total"] == 5 and found["has_more"] is True
    assert found["neighbourhood"]["relations"] == [
        {"type": "association", "incoming": 0, "outgoing": 1},
        {"type": "flux", "incoming": 1, "outgoing": 1},
    ]
    assert found["neighbourhood"]["objects_reached"] == 4


async def test_critere_9_concordance_avec_source_et_cible(app: FastAPI, space: ApiSpace) -> None:
    for type_slug, objects in OBJECTS.items():
        for key in objects:
            if key == "DOUBLON":
                continue
            ref = f"{type_slug}/{key}"
            both = await _around(app, space, filters={"voisin_de": ref}, limit=100)
            outgoing = await _around(app, space, filters={"source": ref}, limit=100)
            incoming = await _around(app, space, filters={"cible": ref}, limit=100)
            assert _ids(both) == _ids(outgoing) | _ids(incoming), ref
            assert both["total"] == len(_ids(outgoing) | _ids(incoming)), ref


async def test_critere_10_relation_laterale_au_niveau_1(app: FastAPI, space: ApiSpace) -> None:
    found = await _around(app, space, filters={"voisin_de": "application/CRM", "profondeur": "2"})
    assert _rows(found) == [
        ("FLX-STOCK-CRM", 1, "incoming"),
        ("FLX-CRM-VENTE", 1, "outgoing"),
        ("ASS-CRM-COMMANDE", 1, "outgoing"),
        ("FLX-VENTE-STOCK", 1, None),
        ("ASS-COMMANDE-FACTURATION", 2, None),
    ]
    # Au niveau 1 seulement, la latérale n'y est pas (concordance avec source et cible).
    one = await _around(app, space, filters={"voisin_de": "application/CRM"})
    assert "FLX-VENTE-STOCK" not in [k for k, _l, _d in _rows(one)]


async def test_critere_11_type_des_voisins(app: FastAPI, space: ApiSpace) -> None:
    found = await _around(
        app,
        space,
        filters={"voisin_de": "application/CRM", "profondeur": "3", "voisin_type": "application"},
    )
    # Le processus n'est pas atteint, et la facturation, qu'on n'atteint que par lui, non
    # plus : le parcours ne passe pas par les autres types.
    assert sorted(k for k, _l, _d in _rows(found)) == [
        "FLX-CRM-VENTE",
        "FLX-STOCK-CRM",
        "FLX-VENTE-STOCK",
    ]
    assert found["neighbourhood"]["objects_reached"] == 2


async def test_critere_12_parcours_coupe_et_signale(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(document_type_lists, "NEIGHBOURS_MAX", 2)
    found = await _around(app, space, filters={"voisin_de": "application/CRM", "profondeur": "2"})
    tally = found["neighbourhood"]
    assert tally["truncated_at_level"] == 1
    assert tally["max_objects"] == 2
    assert tally["objects_reached"] == 2


async def test_critere_13_cle_seule_portee_par_deux_types(app: FastAPI, space: ApiSpace) -> None:
    refused = await _refused(
        app,
        KEY,
        "list_documents",
        space,
        document_type="carto_objet",
        filters={"voisin_de": "DOUBLON"},
    )
    assert refused["error"] == "list_filter_invalid"
    assert sorted(refused["expected"]) == ["application/DOUBLON", "processus/DOUBLON"]
    # Clé seule portée par un seul type : acceptée.
    found = await _around(app, space, filters={"voisin_de": "PORTAIL-CLIENT"})
    assert found["neighbourhood"]["object"] == "application/PORTAIL-CLIENT"


async def test_brouillon_et_publie_comme_source_et_cible(app: FastAPI, space: ApiSpace) -> None:
    await draft_write(
        app,
        space,
        "cartographie/objets/flux/flx-isole-crm.yaml",
        {"cle": "FLX-ISOLE-CRM", "type": "flux", "source": "ISOLE", "cible": "CRM", "nom": "x"},
    )
    draft = await _around(
        app, space, AGENT, filters={"voisin_de": "application/ISOLE"}, view="draft"
    )
    assert _rows(draft) == [("FLX-ISOLE-CRM", 1, "outgoing")]
    published = await _around(app, space, filters={"voisin_de": "application/ISOLE"})
    assert published["documents"] == []


# --- Le parcours partagé, sans base ------------------------------------------------------


def _star(size: int) -> dict[str, list[Link]]:
    """X relié à `size` objets, chacun relié à un objet de plus."""
    links: dict[str, list[Link]] = {"X": []}
    for n in range(size):
        first, second = f"N{n:04d}", f"M{n:04d}"
        links["X"].append((f"r{n}", "X", first))
        links[first] = [(f"r{n}", "X", first), (f"s{n}", first, second)]
        links[second] = [(f"s{n}", first, second)]
    return links


def test_parcours_plafonne_garde_les_plus_proches() -> None:
    links = _star(600)
    level, cut = levels("X", lambda n: links.get(n, []), lambda _n: True, 3, limit=500)
    assert len(level) == 501 and cut == 1
    assert set(level.values()) == {0, 1}
    found = around("X", lambda n: links.get(n, []), lambda _n: True, 3, limit=500)
    assert found.truncated_at == 1
    assert len(found.relations) == 500


def test_parcours_non_plafonne_sans_limite() -> None:
    links = _star(3)
    level, cut = levels("X", lambda n: links.get(n, []), lambda _n: True, 2)
    assert cut is None
    assert sorted(level.values()) == [0, 1, 1, 1, 2, 2, 2]


def test_relation_pendante_au_niveau_suivant() -> None:
    """Une extrémité introuvable compte un pas de plus que l'autre : rendue au niveau 1 si
    elle touche l'objet (comme `source` le fait), écartée si elle pend du dernier niveau."""
    links: dict[str, list[Link]] = {
        "X": [("r1", "X", None), ("r2", "X", "A")],
        "A": [("r2", "X", "A"), ("r3", "A", None)],
    }
    one = around("X", lambda n: links.get(n, []), lambda _n: True, 1)
    assert one.relations == {"r1": (1, "outgoing"), "r2": (1, "outgoing")}
    two = around("X", lambda n: links.get(n, []), lambda _n: True, 2)
    assert two.relations["r3"] == (2, None)
