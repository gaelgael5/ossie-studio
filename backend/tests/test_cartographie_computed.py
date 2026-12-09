"""Champs calculés d'un type de cartographie (ticket 3846b80d) : règle JSLT par
propriété (de base comprise), recalculée à chaque enregistrement ou une seule fois,
avec l'objet et ses voisins en entrée."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace, forge_edit, make_api_space

SCHEMA = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    "properties:\n  libelle:\n    type: string\n  premier:\n    type: string\n"
    "  niveau:\n    type: integer\n"
)


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/application.schema.yaml": SCHEMA,
            "cartographie/types/processus.schema.yaml": (
                "title: Processus\nx-archimate: BusinessProcess\ntype: object\n"
            ),
            "cartographie/types/service.schema.yaml": (
                "title: Service\nx-archimate: Serving\ntype: object\n"
            ),
            "cartographie/objets/processus/prc-1.yaml": "cle: PRC-1\ntype: processus\nnom: Vente\n",
        },
    )
    return space


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie{rest}"


async def _set_computed(space: ApiSpace, computed: list[dict[str, str]]) -> Any:
    detail = (await space.client.get(_url(space, "/types/application"))).json()
    return await space.client.put(
        _url(space, "/types/application"),
        json={"schema": detail["document"], "computed": computed},
    )


async def _create(space: ApiSpace, key: str, name: str, **props: Any) -> Any:
    return await space.client.post(
        _url(space, "/objets"),
        json={"key": key, "type": "application", "name": name, "properties": props},
    )


async def _update(space: ApiSpace, key: str, name: str, **props: Any) -> Any:
    return await space.client.put(
        _url(space, f"/objets/application/{key}"), json={"name": name, "properties": props}
    )


async def test_chaque_enregistrement_et_une_fois(space: ApiSpace) -> None:
    saved = await _set_computed(
        space,
        [
            {"property": "libelle", "template": '$.nom + " (" + $.cle + ")"'},
            {"property": "documentation", "template": '"Créée : " + $.nom', "mode": "une_fois"},
        ],
    )
    assert saved.status_code == 200, saved.text
    assert {c["property"] for c in saved.json()["computed"]} == {"libelle", "documentation"}
    created = await _create(space, "APP-1", "Paie", libelle="ignorée")
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["properties"]["libelle"] == "Paie (APP-1)"
    assert body["documentation"] == "Créée : Paie"
    assert {"property": "libelle", "mode": "chaque_enregistrement"} in body["computed"]
    # La fiche renvoie toujours la documentation telle qu'elle est affichée.
    changed = await space.client.put(
        _url(space, "/objets/application/APP-1"),
        json={"name": "Paie v2", "documentation": body["documentation"], "properties": {}},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["properties"]["libelle"] == "Paie v2 (APP-1)"
    # « une seule fois » : la documentation n'a pas suivi le nom.
    assert changed.json()["documentation"] == "Créée : Paie"


async def test_voisins_et_cle_calculee(space: ApiSpace) -> None:
    saved = await _set_computed(
        space,
        [
            {"property": "cle", "template": '"APP-" + $.proprietes.niveau#string'},
            {"property": "premier", "template": "$.relations[0].objet.nom"},
        ],
    )
    assert saved.status_code == 200, saved.text
    created = await _create(space, "", "Paie", niveau=7)
    assert created.status_code == 201, created.text
    assert created.json()["key"] == "APP-7"
    relation = await space.client.post(
        _url(space, "/objets"),
        json={
            "key": "SRV-1",
            "type": "service",
            "name": "sert",
            "source": "application/APP-7",
            "target": "processus/PRC-1",
        },
    )
    assert relation.status_code == 201, relation.text
    again = await _update(space, "APP-7", "Paie", niveau=7)
    assert again.status_code == 200, again.text
    assert again.json()["properties"]["premier"] == "Vente"
    # Une clé recalculée différente sur un objet existant : refusée, jamais renommée.
    moved = await _update(space, "APP-7", "Paie", niveau=8)
    assert moved.status_code == 400, moved.text
    assert [p["code"] for p in moved.json()["error_args"]["problems"]] == ["computed_key_changed"]


async def test_refus_nommes(space: ApiSpace) -> None:
    bad = await _set_computed(space, [{"property": "libelle", "template": "$.nom +"}])
    assert bad.status_code == 400, bad.text
    [problem] = bad.json()["error_args"]["problems"]
    assert problem["code"] == "computed_template" and problem["field"] == "libelle"
    unknown = await _set_computed(space, [{"property": "absente", "template": "$.nom"}])
    assert unknown.status_code == 400
    assert unknown.json()["error_args"]["problems"][0]["code"] == "computed_field"
    # Résultat invalide pour le schéma de la propriété : refus qui la nomme.
    typed = await _set_computed(space, [{"property": "niveau", "template": "$.nom"}])
    assert typed.status_code == 200, typed.text
    refused = await _create(space, "APP-2", "Paie")
    assert refused.status_code == 400, refused.text
    fields = {p.get("field") for p in refused.json()["error_args"]["problems"]}
    assert any("niveau" in (f or "") for f in fields), refused.text


async def test_regles_par_couple_de_types(space: ApiSpace) -> None:
    """Ticket 692dcd89 : une propriété du type de relation calculée selon le couple
    (type source, type cible) ; sans règle de couple, celle de la propriété s'applique."""
    forge_edit(
        space,
        {
            "cartographie/types/service.schema.yaml": (
                "title: Service\nx-archimate: Serving\ntype: object\n"
                "properties:\n  libelle:\n    type: string\n"
            ),
            "cartographie/types/etape.schema.yaml": (
                "title: Étape\nx-archimate: BusinessProcess\ntype: object\n"
            ),
            "cartographie/objets/etape/etp-1.yaml": "cle: ETP-1\ntype: etape\nnom: Saisie\n",
            "cartographie/objets/application/app-1.yaml": (
                "cle: APP-1\ntype: application\nnom: Paie\n"
            ),
        },
    )
    # Règle de la propriété, posée sur le type de relation (ticket 3846b80d).
    service = (await space.client.get(_url(space, "/types/service"))).json()
    fallback = await space.client.put(
        _url(space, "/types/service"),
        json={
            "schema": service["document"],
            "computed": [{"property": "libelle", "template": '"défaut"'}],
        },
    )
    assert fallback.status_code == 200, fallback.text
    detail = (await space.client.get(_url(space, "/types/application"))).json()
    couple = {
        "relation": "service",
        "target": "processus",
        "property": "libelle",
        "template": '$.source.nom + " → " + $.cible.nom',
    }
    saved = await space.client.put(
        _url(space, "/types/application"),
        json={"schema": detail["document"], "relation_computed": [couple]},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["relation_computed"] == [{**couple, "mode": "chaque_enregistrement"}]

    async def relate(key: str, target: str) -> dict[str, Any]:
        answer = await space.client.post(
            _url(space, "/objets"),
            json={
                "key": key,
                "type": "service",
                "name": key,
                "source": "application/APP-1",
                "target": target,
            },
        )
        assert answer.status_code == 201, answer.text
        data: dict[str, Any] = answer.json()
        return data

    assert (await relate("SRV-1", "processus/PRC-1"))["properties"]["libelle"] == "Paie → Vente"
    assert (await relate("SRV-2", "etape/ETP-1"))["properties"]["libelle"] == "défaut"
    # Ticket 12892431 : règle propre à SRV-1 ; SRV-3, même couple, garde celle du couple.
    await relate("SRV-3", "processus/PRC-1")
    own = await space.client.put(
        _url(space, "/objets/service/SRV-1/calculs"),
        json={"computed": [{"property": "libelle", "template": '"cas particulier"'}]},
    )
    assert own.status_code == 200, own.text
    assert own.json()["properties"]["libelle"] == "cas particulier"
    shown = (await space.client.get(_url(space, "/objets/service/SRV-1/calculs"))).json()
    assert "libelle" in shown["properties"] and "nom" in shown["properties"]
    assert [(r["property"], r["origin"]) for r in shown["rules"]] == [("libelle", "relation")]
    other = (await space.client.get(_url(space, "/objets/service/SRV-3/calculs"))).json()
    assert [(r["property"], r["origin"]) for r in other["rules"]] == [("libelle", "couple")]
    # Retirer la règle propre : celle du couple reprend.
    back = await space.client.put(
        _url(space, "/objets/service/SRV-1/calculs"), json={"computed": []}
    )
    assert back.json()["properties"]["libelle"] == "Paie → Vente"
    # Supprimer la relation : sa règle propre disparaît avec elle.
    await space.client.put(
        _url(space, "/objets/service/SRV-3/calculs"),
        json={"computed": [{"property": "nom", "template": '"x"'}]},
    )
    gone = await space.client.delete(_url(space, "/objets/service/SRV-3"))
    assert gone.status_code == 200, gone.text
    service_after = (await space.client.get(_url(space, "/types/service"))).json()
    assert "SRV-3" not in str(service_after)
    # Une règle propre sur un objet qui n'est pas une relation : refusée.
    refused = await space.client.put(
        _url(space, "/objets/application/APP-1/calculs"),
        json={"computed": [{"property": "nom", "template": '"x"'}]},
    )
    assert refused.status_code == 400
    assert refused.json()["error"] == "carto_computed_not_relation"
    # Une règle vers un type de relation ou une cible disparus : retirée avec eux.
    stale = await space.client.put(
        _url(space, "/types/application"),
        json={
            "schema": detail["document"],
            "relation_computed": [couple, {**couple, "relation": "absente", "target": "nulle"}],
        },
    )
    assert stale.status_code == 200, stale.text
    assert [r["relation"] for r in stale.json()["relation_computed"]] == ["service"]
    # Une propriété absente du type de relation, ou un template illisible : refus nommé.
    bad = await space.client.put(
        _url(space, "/types/application"),
        json={
            "schema": detail["document"],
            "relation_computed": [{**couple, "property": "inconnue", "template": "$.nom +"}],
        },
    )
    assert bad.status_code == 400
    codes = {p["code"] for p in bad.json()["error_args"]["problems"]}
    assert codes == {"computed_field", "computed_template"}


async def test_couple_retire_emporte_sa_regle(space: ApiSpace) -> None:
    """Ticket 692dcd89, critère 3 : la cible retirée du type (couple désactivé dans
    `x-relations`), sa règle disparaît du fichier d'extension ; les autres restent."""
    forge_edit(
        space,
        {
            "cartographie/types/service.schema.yaml": (
                "title: Service\nx-archimate: Serving\ntype: object\n"
                "properties:\n  libelle:\n    type: string\n"
            ),
            "cartographie/types/etape.schema.yaml": (
                "title: Étape\nx-archimate: BusinessProcess\ntype: object\n"
            ),
        },
    )
    detail = (await space.client.get(_url(space, "/types/application"))).json()
    rule = {"relation": "service", "property": "libelle", "template": '"x"'}
    couples = [{**rule, "target": "processus"}, {**rule, "target": "etape"}]
    saved = await space.client.put(
        _url(space, "/types/application"),
        json={"schema": detail["document"], "relation_computed": couples},
    )
    assert saved.status_code == 200, saved.text
    assert {r["target"] for r in saved.json()["relation_computed"]} == {"processus", "etape"}

    # La cible « processus » retirée de la relation « service » (écran ou agent, sans
    # renvoyer les règles) : sa règle part avec elle, celle d'« etape » reste.
    document = dict(detail["document"])
    document["x-relations"] = {"desactivees": [{"relation": "service", "cibles": ["processus"]}]}
    answer = await space.client.put(_url(space, "/types/application"), json={"schema": document})
    assert answer.status_code == 200, answer.text
    after = (await space.client.get(_url(space, "/types/application"))).json()
    assert [r["target"] for r in after["relation_computed"]] == ["etape"]


async def test_renommer_une_propriete_garde_son_calcul(space: ApiSpace) -> None:
    """Un renommage de propriété (même position, même définition) fait suivre son champ
    calculé ; avant la correction, le calcul restait sous l'ancien nom (signalé)."""
    saved = await _set_computed(space, [{"property": "libelle", "template": '"x"'}])
    assert saved.status_code == 200, saved.text
    detail = (await space.client.get(_url(space, "/types/application"))).json()
    document = dict(detail["document"])
    document["properties"] = {
        ("intitule" if k == "libelle" else k): v for k, v in document["properties"].items()
    }
    renamed = await space.client.put(_url(space, "/types/application"), json={"schema": document})
    assert renamed.status_code == 200, renamed.text
    after = (await space.client.get(_url(space, "/types/application"))).json()
    assert [c["property"] for c in after["computed"]] == ["intitule"]
    assert not [p for p in after["problems"] if p["code"] == "computed_field"]


async def test_renommer_une_propriete_lue_fait_suivre_les_expressions(space: ApiSpace) -> None:
    """Décision de Gael (ticket a8162553) : la condition d'affichage et le template qui
    lisent `premier` suivent son renommage ; la retirer ensuite, encore lue, est refusé
    (409 `carto_property_read`, expressions nommées) et rien n'est écrit."""
    detail = (await space.client.get(_url(space, "/types/application"))).json()
    saved = await space.client.put(
        _url(space, "/types/application"),
        json={
            "schema": detail["document"],
            "computed": [{"property": "libelle", "template": "$.proprietes.premier"}],
            "proprietes": {"niveau": {"condition": '$.premier == "x"'}},
        },
    )
    assert saved.status_code == 200, saved.text
    detail = (await space.client.get(_url(space, "/types/application"))).json()
    document = dict(detail["document"])
    document["properties"] = {
        ("debut" if k == "premier" else k): v for k, v in document["properties"].items()
    }
    renamed = await space.client.put(_url(space, "/types/application"), json={"schema": document})
    assert renamed.status_code == 200, renamed.text
    after = (await space.client.get(_url(space, "/types/application"))).json()
    assert [c["template"] for c in after["computed"]] == ["$.proprietes.debut"]
    assert after["proprietes"]["niveau"]["condition"] == '$.debut == "x"'

    document = dict(after["document"])
    document["properties"] = {k: v for k, v in document["properties"].items() if k != "debut"}
    refused = await space.client.put(_url(space, "/types/application"), json={"schema": document})
    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["error"] == "carto_property_read"
    assert body["error_args"]["properties"] == "debut"
    assert "calculs.libelle" in body["error_args"]["expressions"]
    assert "proprietes.niveau.condition" in body["error_args"]["expressions"]
    kept = (await space.client.get(_url(space, "/types/application"))).json()
    assert "debut" in kept["document"]["properties"]
