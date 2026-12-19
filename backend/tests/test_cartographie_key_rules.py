"""Identifiants générés (epic d7de066e, ticket 02199190) : évaluer une règle de clé —
fonctions `sequence`, `object`, `type`, table des compteurs, aperçu sans tirer de numéro.

Jeu de test du ticket : type Application (`x-trigram: APP`, propriété `trigram`), type Flux
(`x-trigram: FLX`, propriété `source`) ; application « Portail client », clé `PORTAIL`,
`trigram: PCL`.

Les formules sont écrites dans la grammaire d'urban-json 0.9.0, qui n'accepte pas la lecture
d'une propriété sur le résultat d'une fonction (`type().trigram`) : `get(type(), "trigram")`.
`concat` joint un tableau, `slugify` met en minuscules (d'où `upper`). Question posée à Gael.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.key_counters import (
    MemoryCounters,
    db_counter_values,
    db_draw,
    loop_counters,
)
from ossie_studio.cartographie.key_rules import (
    KeyRuleError,
    find_object,
    object_record,
    preview_rule,
    run_rule,
    type_record,
)
from ossie_studio.cartographie.model import CartoObject, CartoType
from ossie_studio.cartographie.space import Cartographie
from tests.space_connection_helpers import insert_space
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

# La règle par défaut (trigramme du type, numéro sur 5 chiffres) et celle des flux entre
# applications écrite par Gael, dans la grammaire d'urban-json 0.9.0.
TYPE_RULE = (
    'upper(slugify(concat([get(type(), "trigram"), "-", padleft(sequence("flx"), 5, "0")])))'
)
SOURCE_RULE = (
    'upper(slugify(concat([get(object($.source, null), "trigram"), "-", '
    'padleft(sequence("flx"), 5, "0")])))'
)

APPLICATION = CartoType(
    "application",
    "Application",
    "ApplicationComponent",
    properties={"trigram": {"type": "string"}},
    trigram="APP",
)
FLUX = CartoType(
    "flux", "Flux", "ApplicationComponent", properties={"source": {"type": "string"}}, trigram="FLX"
)
SERVEUR = CartoType("serveur", "Serveur", "Node", trigram="SRV")
SANS = CartoType("sans-trigramme", "Sans trigramme", "ApplicationComponent")
PORTAIL = CartoObject("PORTAIL", "application", "Portail client", properties={"trigram": "PCL"})


def _space(*objects: CartoObject) -> Cartographie:
    types = {t.slug: t for t in (APPLICATION, FLUX, SERVEUR, SANS)}
    return Cartographie(types=types, objects={o.ref: (f"{o.ref}.yaml", o) for o in objects})


def _flux(source: str = "PORTAIL") -> CartoObject:
    return CartoObject("", "flux", "Commandes", properties={"source": source})


def _run(
    space: Cartographie, ctype: CartoType, source: str, obj: CartoObject, counters: Any
) -> str:
    return run_rule(
        source,
        object_record(obj),
        type_record(ctype),
        find=lambda key, type_slug: find_object(space, key, type_slug),
        counters=counters,
        preview=False,
    )


def _error(space: Cartographie, ctype: CartoType, source: str, obj: CartoObject) -> KeyRuleError:
    with pytest.raises(KeyRuleError) as caught:
        _run(space, ctype, source, obj, MemoryCounters())
    return caught.value


# --- Les formules (processus d'évaluation, compteurs en mémoire) ---------------------------


def test_regle_des_flux_entre_applications_pcl_00001_puis_00002() -> None:
    """Critère 5 : pour un flux dont `source` vaut `PORTAIL`, la règle des flux entre
    applications rend PCL-00001, puis PCL-00002."""
    space, counters = _space(PORTAIL), MemoryCounters()
    assert _run(space, FLUX, SOURCE_RULE, _flux(), counters) == "PCL-00001"
    assert _run(space, FLUX, SOURCE_RULE, _flux(), counters) == "PCL-00002"


def test_regle_par_defaut_trigramme_du_type() -> None:
    """Critère 6 : la règle du trigramme du type, sur un flux, rend FLX-0000n."""
    counters = MemoryCounters({"flx": 6})
    assert _run(_space(), FLUX, TYPE_RULE, _flux(), counters) == "FLX-00007"


def test_sequence_incremente_a_chaque_appel_dans_une_meme_formule() -> None:
    counters = MemoryCounters()
    key = _run(
        _space(),
        FLUX,
        'concat([sequence("a"), "-", sequence("a"), "-", sequence()])',
        _flux(),
        counters,
    )
    assert key == "1-2-1"
    assert counters.values == {"a": 2, "commun": 1}


def test_cle_presente_dans_deux_types_refus_qui_les_nomme() -> None:
    """Critère 7 : `object("PORTAIL", null)` avec la clé dans deux types : refus qui nomme
    les deux types ; avec le type, l'objet de ce type."""
    serveur = CartoObject("PORTAIL", "serveur", "Frontal", properties={})
    space = _space(PORTAIL, serveur)
    error = _error(space, FLUX, 'get(object("PORTAIL", null), "nom")', _flux())
    assert error.code == "key_rule_object_ambiguous"
    assert "application" in error.detail and "serveur" in error.detail
    assert "PORTAIL" in error.message
    key = _run(
        space, FLUX, 'get(object("PORTAIL", "application"), "trigram")', _flux(), MemoryCounters()
    )
    assert key == "PCL"


def test_cle_introuvable_refus_qui_la_nomme() -> None:
    """Critère 8."""
    error = _error(_space(PORTAIL), FLUX, 'get(object("ABSENT", null), "trigram")', _flux())
    assert error.code == "key_rule_object_not_found"
    assert "ABSENT" in error.message


def test_type_sans_trigramme_refus() -> None:
    """Critère 9 : le trigramme d'un type qui n'en a pas : refus qui le dit."""
    obj = CartoObject("", SANS.slug, "x")
    error = _error(_space(), SANS, TYPE_RULE, obj)
    assert error.code == "key_rule_type_trigram_missing"
    assert "Sans trigramme" in error.message and "trigramme" in error.message


def test_propriete_absente_ou_vide_refus_qui_la_nomme() -> None:
    """Une application sans `trigram` : refus qui nomme la propriété et l'objet."""
    sans = CartoObject("NU", "application", "Sans trigramme", properties={})
    error = _error(_space(sans), FLUX, SOURCE_RULE, _flux("NU"))
    assert error.code == "key_rule_property_missing"
    assert "trigram" in error.detail and "application/NU" in error.detail


def test_un_repli_prevu_par_la_regle_rattrape_le_refus() -> None:
    sans = CartoObject("NU", "application", "Sans trigramme", properties={})
    rule = 'trydefault(get(object($.source, null), "trigram"), "XXX")'
    assert _run(_space(sans), FLUX, rule, _flux("NU"), MemoryCounters()) == "XXX"


@pytest.mark.parametrize(
    ("rule", "code"),
    [
        ('inconnue("x")', "key_rule_function_unknown"),
        ('concat([get(type(), "trigram")', "key_rule_syntax"),
        ('""', "key_rule_empty"),
        ("null", "key_rule_empty"),
        ("$.absente", "key_rule_empty"),
        ('{"a": 1}', "key_rule_not_text"),
        ("sequence(12)", "key_rule_counter_name"),
        ('get(object(12, null), "x")', "key_rule_object_key"),
        ('get(object("PORTAIL", "inconnu"), "x")', "key_rule_type_unknown"),
    ],
)
def test_refus_nommes(rule: str, code: str) -> None:
    """Une formule qui ne s'évalue pas rend un refus qui dit pourquoi."""
    assert _error(_space(PORTAIL), FLUX, rule, _flux()).code == code


def test_objet_non_consultable_ses_proprietes_ne_sortent_pas() -> None:
    space = _space(PORTAIL)
    found = find_object(space, "PORTAIL", None, visible=lambda ref: False)
    assert found == ("error", "key_rule_object_forbidden", "application/PORTAIL")


def test_apercu_numero_fictif_sans_rien_tirer() -> None:
    """Critère 10 (en mémoire) : l'aperçu rend la clé du calcul, numéro fictif à la place
    du numéro, sans tirer."""
    space = _space(PORTAIL)
    preview = preview_rule(space, FLUX, SOURCE_RULE, _flux())
    assert preview.payload() == {
        "key": "PCL-00000",
        "key_valid": True,
        "preview_number": "0",
        "error": None,
    }
    refused = preview_rule(space, FLUX, SOURCE_RULE, _flux("ABSENT")).payload()
    assert refused["key"] is None
    assert refused["error"]["code"] == "key_rule_object_not_found"


def test_sans_compteurs_aucun_numero_ne_se_tire() -> None:
    with pytest.raises(KeyRuleError) as caught:
        _run(_space(), FLUX, TYPE_RULE, _flux(), None)
    assert caught.value.code == "key_rule_counters_unavailable"


# --- Les compteurs en base ------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\nx-trigram: APP\n"
                "type: object\nproperties:\n  trigram:\n    type: string\n"
            ),
            "cartographie/types/flux.schema.yaml": (
                "title: Flux\nx-archimate: ApplicationComponent\nx-trigram: FLX\n"
                "type: object\nproperties:\n  source:\n    type: string\n"
            ),
            "cartographie/objets/application/portail.yaml": (
                "cle: PORTAIL\ntype: application\nnom: Portail client\n"
                "proprietes:\n  trigram: PCL\n"
            ),
            "cartographie/objets/flux/flx-commandes.yaml": (
                "cle: FLX-COMMANDES\ntype: flux\nnom: Commandes\nproprietes:\n  source: PORTAIL\n"
            ),
        },
    )
    return space


async def _draw(app: FastAPI, space_id: uuid.UUID, name: str) -> int:
    async with app.state.pool.acquire() as conn:
        return await db_draw(conn, space_id, name)


async def _values(app: FastAPI, space: ApiSpace) -> dict[str, int]:
    async with app.state.pool.acquire() as conn:
        return await db_counter_values(conn, uuid.UUID(space.space_id))


async def test_compteur_1_2_3_puis_un_autre_nom_repart_de_1(app: FastAPI, space: ApiSpace) -> None:
    """Critère 1."""
    space_id = uuid.UUID(space.space_id)
    assert [await _draw(app, space_id, "flx") for _ in range(3)] == [1, 2, 3]
    assert await _draw(app, space_id, "app") == 1
    assert await _values(app, space) == {"app": 1, "flx": 3}


async def test_tirages_simultanes_valeurs_differentes(app: FastAPI, space: ApiSpace) -> None:
    """Critère 2 : des tirages simultanés du même compteur rendent des valeurs différentes
    (vingt à la fois, chacun sur sa connexion)."""
    space_id = uuid.UUID(space.space_id)
    drawn = await asyncio.gather(*(_draw(app, space_id, "flx") for _ in range(20)))
    assert sorted(drawn) == list(range(1, 21))


async def test_compteurs_propres_a_un_espace(app: FastAPI, space: ApiSpace) -> None:
    space_id = uuid.UUID(space.space_id)
    async with app.state.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT connection_id, repo_url FROM git_spaces WHERE id = $1", space_id
        )
        other = await insert_space(
            conn, name="autre", like=row["connection_id"], repo_url=row["repo_url"] + "-autre"
        )
    assert await _draw(app, space_id, "flx") == 1
    assert await _draw(app, other, "flx") == 1


async def test_calcul_qui_echoue_apres_tirage_ne_rend_pas_le_numero(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 3 : un calcul qui échoue après avoir tiré un numéro ne le remet pas en jeu."""
    counters = loop_counters(app.state.pool, uuid.UUID(space.space_id))
    rule = 'concat([sequence("flx"), get(object("ABSENT", null), "trigram")])'
    space_view = _space(PORTAIL)
    with pytest.raises(KeyRuleError) as caught:
        await asyncio.to_thread(_run, space_view, FLUX, rule, _flux(), counters)
    assert caught.value.code == "key_rule_object_not_found"
    key = await asyncio.to_thread(_run, space_view, FLUX, TYPE_RULE, _flux(), counters)
    assert key == "FLX-00002"


async def test_aucune_sequence_ni_table_creee_par_un_nouveau_compteur(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 4 : aucun objet de base (séquence, table, vue) n'est créé au tirage d'un
    nouveau nom de compteur."""
    query = "SELECT count(*) FROM pg_class WHERE relkind IN ('S', 'r', 'v', 'm', 'p')"
    async with app.state.pool.acquire() as conn:
        before = await conn.fetchval(query)
        for name in ("flx", "app", "nouveau", "encore-un"):
            await db_draw(conn, uuid.UUID(space.space_id), name)
        after = await conn.fetchval(query)
    assert after == before


def test_tirage_depuis_la_boucle_refuse_au_lieu_de_s_attendre() -> None:
    async def scenario() -> None:
        counters = loop_counters(None, uuid.uuid4())
        with pytest.raises(RuntimeError):
            counters.draw("flx")

    asyncio.run(scenario())


# --- L'aperçu par l'API ---------------------------------------------------------------------


def _preview_url(space: ApiSpace, slug: str = "flux") -> str:
    return f"{space.base}/cartographie/types/{slug}/identifiant/apercu"


async def test_apercu_meme_cle_que_le_calcul_compteurs_immobiles(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 10 : l'aperçu rend la même clé que le calcul, avec le numéro fictif à la
    place du numéro ; les compteurs n'ont pas bougé après dix aperçus."""
    await _draw(app, uuid.UUID(space.space_id), "flx")
    for _ in range(10):
        response = await space.client.post(
            _preview_url(space), json={"formula": SOURCE_RULE, "key": "FLX-COMMANDES"}
        )
        assert response.status_code == 200, response.text
        assert response.json()["key"] == "PCL-00000"
        assert response.json()["key_valid"] is True
    typed = await space.client.post(
        _preview_url(space),
        json={"formula": SOURCE_RULE, "object": {"name": "x", "properties": {"source": "PORTAIL"}}},
    )
    assert typed.json()["key"] == "PCL-00000"
    assert await _values(app, space) == {"flx": 1}
    counters = loop_counters(app.state.pool, uuid.UUID(space.space_id))
    real = await asyncio.to_thread(_run, _space(PORTAIL), FLUX, SOURCE_RULE, _flux(), counters)
    assert real == "PCL-00002"


async def test_apercu_rend_le_refus(space: ApiSpace) -> None:
    response = await space.client.post(
        _preview_url(space),
        json={"formula": SOURCE_RULE, "object": {"name": "x", "properties": {"source": "ABSENT"}}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["key"] is None
    assert body["error"]["code"] == "key_rule_object_not_found"
    assert body["error"]["detail"] == "ABSENT"
    syntax = await space.client.post(_preview_url(space), json={"formula": "concat(["})
    assert syntax.json()["error"]["code"] == "key_rule_syntax"


async def test_apercu_type_ou_objet_inconnu(space: ApiSpace) -> None:
    unknown_type = await space.client.post(_preview_url(space, "inconnu"), json={"formula": '"A"'})
    assert unknown_type.status_code == 404
    unknown_object = await space.client.post(
        _preview_url(space), json={"formula": '"A"', "key": "ABSENT"}
    )
    assert unknown_object.status_code == 404
