"""Identifiants générés (epic d7de066e, ticket 7734ac1c) : régler la règle dans la fiche d'un
type — activer, règle par défaut, modifier, tester.

La règle est rangée dans le fichier d'extension du type, section `identifiant`
(`actif`, `formule`). Jeu de test du ticket 1 : type Application (`x-trigram: APP`,
propriété `trigram`), type Flux (`x-trigram: FLX`, propriété `source`) ; application
« Portail client », clé `PORTAIL`, `trigram: PCL` ; flux `FLX-COMMANDES` dont la source est
`PORTAIL`.

La règle par défaut est préremplie par l'écran (vérifié par les tests de l'écran) ; elle est
écrite ici dans la grammaire d'urban-json 0.9.0 (question posée à Gael au ticket 1).
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.key_counters import db_counter_values
from ossie_studio.cartographie.key_rule_setting import KeyRule, parse_key_rule, rule_problems
from tests.space_fixture import ApiSpace, admin_workdir, forge_edit, make_api_space
from tests.test_cartographie_key_rules import SOURCE_RULE, TYPE_RULE
from tests.test_kind_rights_cartographie import READ, _as, _profile, _team_member

EXTEND = "cartographie/types/flux.extend.yaml"
FLUX_OBJECT = "cartographie/objets/flux/flx-commandes.yaml"
FLUX_OBJECT_TEXT = (
    "cle: FLX-COMMANDES\ntype: flux\nnom: Commandes\nproprietes:\n  source: PORTAIL\n"
)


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
            "cartographie/objets/application/vitrine.yaml": (
                "cle: VITRINE\ntype: application\nnom: Vitrine\n"
            ),
            FLUX_OBJECT: FLUX_OBJECT_TEXT,
            "cartographie/objets/flux/flx-catalogue.yaml": (
                "cle: FLX-CATALOGUE\ntype: flux\nnom: Catalogue\nproprietes:\n  source: VITRINE\n"
            ),
        },
    )
    return space


def _type_url(space: ApiSpace, slug: str = "flux") -> str:
    return f"{space.base}/cartographie/types/{slug}"


async def _detail(space: ApiSpace) -> dict[str, Any]:
    response = await space.client.get(_type_url(space))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _save(space: ApiSpace, rule: dict[str, Any] | None, **extra: Any) -> Any:
    """Enregistre le type tel qu'il est, avec la règle donnée (None : sans la clé)."""
    detail = await _detail(space)
    body: dict[str, Any] = {"schema": {**detail["document"], **extra}}
    if rule is not None:
        body["identifiant"] = rule
    return await space.client.put(_type_url(space), json=body)


async def _draft_text(app: FastAPI, space: ApiSpace, rel: str) -> str | None:
    workdir = await admin_workdir(app, space)

    def read(root: Path) -> str | None:
        file = root / rel
        return file.read_text(encoding="utf-8") if file.is_file() else None

    return await workdir.read_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, read
    )


async def _extend(app: FastAPI, space: ApiSpace) -> dict[str, Any]:
    text = await _draft_text(app, space, EXTEND)
    data = yaml.safe_load(text) if text else {}
    return data if isinstance(data, dict) else {}


async def _preview(space: ApiSpace, **body: Any) -> dict[str, Any]:
    response = await space.client.post(f"{_type_url(space)}/identifiant/apercu", json=body)
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


async def test_activer_ecrit_la_regle_dans_le_fichier_d_extension(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 1 : enregistrer la règle activée l'écrit dans le fichier d'extension du type ;
    la fiche du type la rend."""
    assert (await _detail(space))["identifiant"] == {"actif": False, "formule": ""}
    saved = await _save(space, {"actif": True, "formule": TYPE_RULE})
    assert saved.status_code == 200, saved.text
    assert saved.json()["identifiant"] == {"actif": True, "formule": TYPE_RULE}
    assert (await _extend(app, space))["identifiant"] == {"actif": True, "formule": TYPE_RULE}
    assert (await _detail(space))["identifiant"] == {"actif": True, "formule": TYPE_RULE}


async def test_tester_avec_un_objet_existant_numero_fictif_compteur_immobile(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 2 : tester avec un objet existant affiche une clé de la forme attendue, avec
    le numéro fictif ; le compteur n'a pas bougé. Sans formule envoyée, l'aperçu prend celle
    enregistrée sur le type."""
    assert (await _save(space, {"actif": True, "formule": TYPE_RULE})).status_code == 200
    answer = await _preview(space, key="FLX-COMMANDES")
    assert (answer["key"], answer["key_valid"], answer["error"]) == ("FLX-00000", True, None)
    async with app.state.pool.acquire() as conn:
        assert await db_counter_values(conn, uuid.UUID(space.space_id)) == {}


async def test_formule_des_flux_trigramme_de_la_source_ou_l_erreur(space: ApiSpace) -> None:
    """Critère 3 : avec la formule des flux, la clé commence par le trigramme de la source ;
    une source sans `trigram` : l'erreur le dit."""
    assert (await _save(space, {"actif": True, "formule": SOURCE_RULE})).status_code == 200
    answer = await _preview(space, key="FLX-COMMANDES")
    assert answer["key"] == "PCL-00000"
    missing = await _preview(space, key="FLX-CATALOGUE")
    assert missing["key"] is None
    assert missing["error"]["code"] == "key_rule_property_missing"
    assert missing["error"]["detail"] == "trigram (application/VITRINE)"
    assert "trigram" in missing["error"]["message"]


@pytest.mark.parametrize(
    ("formula", "code"),
    [
        ('upper(concat([get(type(), "trigram"), "-"])', "key_rule_syntax"),
        ('inconnue(get(type(), "trigram"))', "key_rule_function_unknown"),
        ("", "key_rule_formula_required"),
    ],
)
async def test_formule_mal_ecrite_enregistrement_refuse(
    app: FastAPI, space: ApiSpace, formula: str, code: str
) -> None:
    """Critère 4 : une formule mal écrite (parenthèse manquante, fonction inconnue) ou une
    règle active sans formule : enregistrement refusé, le problème porte sur la formule (que
    l'écran montre sous le champ) ; rien n'est écrit."""
    refused = await _save(space, {"actif": True, "formule": formula}, title="Flux renommé")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "carto_type_invalid"
    [problem] = refused.json()["error_args"]["problems"]
    assert (problem["code"], problem["field"], problem["path"]) == (code, "formule", EXTEND)
    if code == "key_rule_function_unknown":
        assert problem["detail"] == "inconnue"
    assert await _draft_text(app, space, EXTEND) is None
    assert (await _detail(space))["title"] == "Flux"


async def test_desactiver_puis_reactiver_retrouve_la_formule_saisie(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 5 : désactivée, la règle garde sa formule ; réactivée, c'est elle qu'on
    retrouve."""
    assert (await _save(space, {"actif": True, "formule": SOURCE_RULE})).status_code == 200
    assert (await _save(space, {"actif": False, "formule": SOURCE_RULE})).status_code == 200
    assert (await _extend(app, space))["identifiant"] == {"actif": False, "formule": SOURCE_RULE}
    assert (await _detail(space))["identifiant"] == {"actif": False, "formule": SOURCE_RULE}
    assert (await _save(space, {"actif": True, "formule": SOURCE_RULE})).status_code == 200
    assert (await _detail(space))["identifiant"] == {"actif": True, "formule": SOURCE_RULE}
    # Rien de réglé : la section part du fichier.
    assert (await _save(space, {"actif": False, "formule": ""})).status_code == 200
    assert "identifiant" not in await _extend(app, space)


async def test_les_objets_gardent_leur_cle(app: FastAPI, space: ApiSpace) -> None:
    """Critère 6 : les objets existants du type gardent leur clé (et leur fichier) après
    activation, modification et désactivation."""
    for rule in (
        {"actif": True, "formule": TYPE_RULE},
        {"actif": True, "formule": SOURCE_RULE},
        {"actif": False, "formule": SOURCE_RULE},
    ):
        assert (await _save(space, rule)).status_code == 200
        assert await _draft_text(app, space, FLUX_OBJECT) == FLUX_OBJECT_TEXT
    listed = await space.client.get(f"{space.base}/cartographie/objets")
    assert listed.status_code == 200, listed.text
    keys = sorted(o["key"] for o in listed.json()["objects"] if o["type"] == "flux")
    assert keys == ["FLX-CATALOGUE", "FLX-COMMANDES"]


async def test_sans_le_droit_de_modifier_lecture_et_test_seulement(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 7 : le réglage demande le droit de modifier le type ; sans ce droit, il se lit
    (et se teste) mais ne s'enregistre pas. La règle est publiée (sur la branche) : un
    brouillon n'est vu que de son auteur."""
    forge_edit(space, {EXTEND: f"identifiant:\n  actif: true\n  formule: '{TYPE_RULE}'\n"})
    await _team_member(app, "lea@example.org", await _profile(app, READ, {}))
    async with _as(app, "lea@example.org") as lea:
        detail = await lea.get(_type_url(space))
        assert detail.status_code == 200, detail.text
        assert detail.json()["identifiant"] == {"actif": True, "formule": TYPE_RULE}
        preview = await lea.post(f"{_type_url(space)}/identifiant/apercu", json={})
        assert preview.json()["key"] == "FLX-00000"
        refused = await lea.put(
            _type_url(space),
            json={"schema": detail.json()["document"], "identifiant": {"actif": False}},
        )
        assert refused.status_code == 403
    assert (await _detail(space))["identifiant"]["actif"] is True


async def test_reecrire_le_type_sans_la_regle_la_garde(app: FastAPI, space: ApiSpace) -> None:
    """Un agent, un import ou un ancien écran qui réécrit le type sans la règle la garde."""
    assert (await _save(space, {"actif": True, "formule": TYPE_RULE})).status_code == 200
    assert (await _save(space, None, title="Flux renommé")).status_code == 200
    detail = await _detail(space)
    assert detail["title"] == "Flux renommé"
    assert detail["identifiant"] == {"actif": True, "formule": TYPE_RULE}
    assert (await _extend(app, space))["identifiant"] == {"actif": True, "formule": TYPE_RULE}


async def test_apercu_sans_formule_ni_regle_enregistree(space: ApiSpace) -> None:
    answer = await _preview(space, key="FLX-COMMANDES")
    assert answer["key"] is None
    assert answer["error"]["code"] == "key_rule_formula_required"


async def test_formule_ecrite_a_la_main_illisible_signalee(space: ApiSpace) -> None:
    """Une formule écrite à la main qui ne s'analyse pas est signalée sur la fiche du type,
    sans empêcher de la lire."""
    forge_edit(space, {EXTEND: "identifiant:\n  actif: true\n  formule: 'concat(['\n"})
    detail = await _detail(space)
    assert detail["identifiant"] == {"actif": True, "formule": "concat(["}
    [problem] = detail["identifiant_problems"]
    assert (problem["code"], problem["field"]) == ("key_rule_syntax", "formule")


async def test_catalogue_des_fonctions_d_une_regle(space: ApiSpace) -> None:
    """L'éditeur de la formule propose `sequence`, `object` et `type` ; celui des imports
    ne les propose pas (ticket 5 du même epic)."""
    rules = await space.client.get("/api/jslt-functions/identifiants")
    assert rules.status_code == 200, rules.text
    names = {f["name"] for f in rules.json()["functions"]}
    assert {"sequence", "object", "type", "padleft", "slugify"} <= names
    imports = await space.client.get("/api/jslt-functions")
    assert not {"sequence", "object", "type"} & {f["name"] for f in imports.json()["functions"]}


# --- Lecture et vérification de la section (sans espace) -----------------------------------


def test_section_absente_ou_illisible() -> None:
    assert parse_key_rule({}) == KeyRule()
    assert parse_key_rule({"identifiant": {"actif": True, "formule": " a "}}) == KeyRule(True, "a")
    assert parse_key_rule({"identifiant": {"formule": "a"}}) == KeyRule(False, "a")
    for raw in ("oui", {"actif": "oui"}, {"formule": 3}, {"actif": True, "autre": 1}):
        with pytest.raises(CartographieError) as caught:
            parse_key_rule({"identifiant": raw})
        assert caught.value.code == "type_extend_unreadable"


def test_regle_desactivee_sans_formule_rien_a_signaler() -> None:
    assert rule_problems("x", KeyRule(False, "")) == []
    assert KeyRule(False, "").section() is None
    assert KeyRule(False, "a").section() == {"actif": False, "formule": "a"}
    [problem] = rule_problems("x", KeyRule(False, "concat(["))
    assert problem.code == "key_rule_syntax"
