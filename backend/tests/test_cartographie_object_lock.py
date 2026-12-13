"""Verrou posé sur la fiche d'un objet de la cartographie (epic 0cbf1a62, ticket fb3e6ee5) :
il s'ajoute au verrou du type, couvre les relations qui touchent l'objet et le rattachement
des documents de détail ; l'import passe outre et le garde."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.model import CartoObject, parse_object
from ossie_studio.cartographie.process import new_process_xml
from ossie_studio.cartographie.space import keep_lock
from ossie_studio.cartographie.type_lock_rules import ObjectLock
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_cartographie_imports import (  # noqa: F401 — même espace que les imports
    APP_TEMPLATE,
    PASSWORD,
    _apps,
    _declare,
    _import,
    _object,
    space,
)

CHANGE = {"name": "Renommé", "documentation": "", "properties": {}}
RELATION = {
    "key": "REL-ACCES",
    "type": "acces",
    "name": "Lit",
    "source": "processus/PRC-X",
    "target": "document/DOC-Y",
}


def _objets(target: ApiSpace, rest: str = "") -> str:
    return f"{target.base}/cartographie/objets{rest}"


async def _lock(target: ApiSpace, ref: str, locked: bool) -> dict[str, Any]:
    answer = await target.client.put(_objets(target, f"/{ref}/verrou"), json={"locked": locked})
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


def _refused(answer: Any, by: str) -> None:
    assert (answer.status_code, answer.json()["error"]) == (403, "carto_object_locked")
    assert answer.json()["error_args"]["by"] == by


async def test_verrou_de_fiche_refuse_les_ecritures_puis_se_leve(space: ApiSpace) -> None:  # noqa: F811
    """Critères 1, 3, 4 et 7."""
    first = await _lock(space, "processus/PRC-X", True)
    assert first["locked"] is True and first["lock"]["by"] == "object"
    again = await _lock(space, "processus/PRC-X", True)  # idempotent
    assert again["locked"] is True and again["revision"] is None
    detail = await _object(space, "processus/PRC-X") or {}
    assert detail["locked"] is True
    assert detail["lock"] == {"object": True, "type": False, "ends": [], "by": "object"}
    assert "locked: true" in detail["yaml"]
    _refused(await space.client.put(_objets(space, "/processus/PRC-X"), json=CHANGE), "object")
    _refused(await space.client.delete(_objets(space, "/processus/PRC-X")), "object")
    tags = await space.client.put(_objets(space, "/processus/PRC-X/tags"), json={"tags": []})
    _refused(tags, "object")
    # Lever le verrou : seul geste permis, puis l'objet redevient modifiable.
    lifted = await _lock(space, "processus/PRC-X", False)
    assert lifted["locked"] is False
    assert "locked" not in ((await _object(space, "processus/PRC-X")) or {})["yaml"]
    assert (await _lock(space, "processus/PRC-X", False))["revision"] is None
    ok = await space.client.put(_objets(space, "/processus/PRC-X"), json=CHANGE)
    assert ok.status_code == 200, ok.text


async def test_verrou_sur_un_objet_absent(space: ApiSpace) -> None:  # noqa: F811
    answer = await space.client.put(
        _objets(space, "/processus/PRC-ABSENT/verrou"), json={"locked": True}
    )
    assert (answer.status_code, answer.json()["error"]) == (404, "carto_object_not_found")


async def test_relation_vers_un_objet_verrouille(space: ApiSpace) -> None:  # noqa: F811
    """Critère 4 : créer, modifier ou supprimer une relation qui touche un objet verrouillé
    est refusé ; entre deux objets libres, la relation reste libre."""
    await _lock(space, "processus/PRC-X", True)
    _refused(await space.client.post(_objets(space), json=RELATION), "end")
    await _lock(space, "processus/PRC-X", False)
    created = await space.client.post(_objets(space), json=RELATION)
    assert created.status_code == 201, created.text
    await _lock(space, "document/DOC-Y", True)
    # « + Relier… » le sait avant la saisie : la création y est grisée.
    allowed = await space.client.get(
        _objets(space, "/processus/PRC-X/relations-permises"), params={"cible": "document/DOC-Y"}
    )
    assert allowed.json()["verrouillees"] == ["document/DOC-Y"]
    relation = await _object(space, "acces/REL-ACCES") or {}
    assert relation["locked"] is True
    assert relation["lock"]["by"] == "end" and relation["lock"]["ends"] == ["document/DOC-Y"]
    _refused(await space.client.put(_objets(space, "/acces/REL-ACCES"), json=CHANGE), "end")
    _refused(await space.client.delete(_objets(space, "/acces/REL-ACCES")), "end")
    refs = {"refs": ["acces/REL-ACCES"]}
    bulk = await space.client.post(_objets(space, "/suppression"), json=refs)
    assert bulk.json()["deleted"] == []
    # Une relation gardée parce qu'une extrémité est verrouillée : l'extrémité est nommée.
    assert bulk.json()["kept"][0] == {
        "ref": "acces/REL-ACCES",
        "reason": "locked_end",
        "by": ["document/DOC-Y"],
    }
    # L'objet verrouillé sur sa fiche : la raison le dit.
    own = await space.client.post(_objets(space, "/suppression"), json={"refs": ["document/DOC-Y"]})
    assert [k["reason"] for k in own.json()["kept"]] == ["locked_object"]
    await _lock(space, "document/DOC-Y", False)
    gone = await space.client.delete(_objets(space, "/acces/REL-ACCES"))
    assert gone.status_code == 200, gone.text


async def test_import_garde_le_verrou_et_le_type_reste_maitre(space: ApiSpace) -> None:  # noqa: F811
    """Critères 2, 3 et 6 : l'import met à jour un objet verrouillé et le laisse verrouillé ;
    lever le verrou de fiche ne lève pas celui du type."""
    await _declare(space, "application", APP_TEMPLATE)
    assert (await _import(space, "application", _apps(1))).status_code == 200
    await _lock(space, "application/APP-01", True)
    renamed = await _import(space, "application", _apps(1, rename={1: "Par l'import"}))
    assert renamed.json()["modified"] == 1
    after = await _object(space, "application/APP-01") or {}
    assert (after["name"], after["locked"]) == ("Par l'import", True)
    # Une réimportation identique ne voit aucun écart : le verrou n'entre pas en comparaison.
    same = await _import(space, "application", _apps(1, rename={1: "Par l'import"}))
    assert same.json()["unchanged"] == 1
    locks = {"objets_importes": True, "creation_bloquee": False}
    put = await space.client.put(f"{space.base}/cartographie/types/application/verrous", json=locks)
    assert put.status_code == 200, put.text
    lifted = await _lock(space, "application/APP-01", False)
    assert lifted["locked"] is True and lifted["lock"]["by"] == "type"
    change = {"name": "X", "documentation": "", "properties": {"criticite": "haute"}}
    _refused(await space.client.put(_objets(space, "/application/APP-01"), json=change), "type")


async def test_rattacher_un_processus_a_un_objet_verrouille(space: ApiSpace) -> None:  # noqa: F811
    """Attacher ou détacher un document de détail touche la fiche : refusé si verrouillée."""
    url = f"{space.base}/cartographie/processus"
    await _lock(space, "processus/PRC-X", True)
    refused = await space.client.post(
        url, json={"key": "BPMN-A", "name": "A", "detail_of": "processus/PRC-X"}
    )
    _refused(refused, "object")
    free = await space.client.post(url, json={"key": "BPMN-A", "name": "A"})
    assert free.status_code == 201, free.text
    _refused(
        await space.client.post(f"{url}/BPMN-A/rattacher", json={"detail_of": "processus/PRC-X"}),
        "object",
    )
    await _lock(space, "processus/PRC-X", False)
    attached = await space.client.post(
        f"{url}/BPMN-A/rattacher", json={"detail_of": "processus/PRC-X"}
    )
    assert attached.status_code == 200, attached.text
    await _lock(space, "processus/PRC-X", True)
    _refused(await space.client.post(f"{url}/BPMN-A/rattacher", json={"detail_of": ""}), "object")


async def test_importer_un_processus_vers_un_objet_verrouille(space: ApiSpace) -> None:  # noqa: F811
    """Bug 8e3d90ce (critère 4) : importer en choisissant un objet détaillé le rattache,
    comme « Créer » ; verrouillé, c'est refusé et rien n'est écrit. Le fichier peut aussi
    porter lui-même le rattachement."""
    url = f"{space.base}/cartographie/processus"
    plain = new_process_xml("AUTRE", "Importé")
    await _lock(space, "processus/PRC-X", True)
    chosen = {"key": "BPMN-I", "name": "I", "content": plain, "detail_of": "processus/PRC-X"}
    _refused(await space.client.post(f"{url}/importer", json=chosen), "object")
    carried = new_process_xml("AUTRE", "Importé", "PRC-X", "processus")
    in_file = {"key": "BPMN-I", "name": "I", "content": carried}
    _refused(await space.client.post(f"{url}/importer", json=in_file), "object")
    assert (await space.client.get(f"{url}/BPMN-I")).status_code == 404
    # Sans objet détaillé, l'import passe comme avant, verrou ou non.
    free = await space.client.post(
        f"{url}/importer", json={"key": "BPMN-I", "name": "I", "content": plain}
    )
    assert free.status_code == 201, free.text
    assert free.json()["detail_of"] is None
    # Verrou levé : le même import rattaché passe.
    await _lock(space, "processus/PRC-X", False)
    attached = await space.client.post(f"{url}/importer", json={**chosen, "key": "BPMN-J"})
    assert attached.status_code == 201, attached.text
    assert attached.json()["detail_of"]["key"] == "PRC-X"


async def test_enregistrer_ou_supprimer_un_processus_d_un_objet_verrouille(
    space: ApiSpace,  # noqa: F811
) -> None:
    """Décision de Gael (ticket 8e3d90ce) : l'enregistrement de l'éditeur qui détache ou
    rattache vers un objet verrouillé est refusé, éditer le contenu reste libre ; la
    suppression d'un processus rattaché à un objet verrouillé est refusée."""
    url = f"{space.base}/cartographie/processus"
    created = await space.client.post(
        url, json={"key": "BPMN-A", "name": "A", "detail_of": "processus/PRC-X"}
    )
    assert created.status_code == 201, created.text
    assert (await space.client.post(url, json={"key": "BPMN-B", "name": "B"})).status_code == 201
    await _lock(space, "processus/PRC-X", True)
    # Contenu édité, rattachement inchangé : libre.
    kept = new_process_xml("BPMN-A", "A modifié", "PRC-X", "processus")
    edited = await space.client.put(f"{url}/BPMN-A", json={"content": kept})
    assert edited.status_code == 200, edited.text
    # Détacher par le contenu, ou rattacher un autre processus : refusé, rien n'est écrit.
    detached = new_process_xml("BPMN-A", "A")
    _refused(await space.client.put(f"{url}/BPMN-A", json={"content": detached}), "object")
    assert (await space.client.get(f"{url}/BPMN-A")).json()["detail_of"]["key"] == "PRC-X"
    carried = new_process_xml("BPMN-B", "B", "PRC-X", "processus")
    _refused(await space.client.put(f"{url}/BPMN-B", json={"content": carried}), "object")
    assert (await space.client.get(f"{url}/BPMN-B")).json()["detail_of"] is None
    free = new_process_xml("BPMN-B", "B modifié")
    assert (await space.client.put(f"{url}/BPMN-B", json={"content": free})).status_code == 200
    # Supprimer : le rattaché est refusé et reste, le libre part.
    _refused(await space.client.delete(f"{url}/BPMN-A"), "object")
    assert (await space.client.get(f"{url}/BPMN-A")).status_code == 200
    assert (await space.client.delete(f"{url}/BPMN-B")).status_code == 200
    # Absent : toujours 404, avant tout contrôle de verrou.
    assert (await space.client.delete(f"{url}/BPMN-Z")).status_code == 404
    # Verrou levé : le détachement et la suppression passent.
    await _lock(space, "processus/PRC-X", False)
    assert (await space.client.put(f"{url}/BPMN-A", json={"content": detached})).status_code == 200
    assert (await space.client.delete(f"{url}/BPMN-A")).status_code == 200


async def test_lecteur_ne_pose_pas_le_verrou(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    await create_plain_user(app, "lea@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'lea@example.org'")
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur-verrou', '{spaces:read,cartographie:read}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, reader)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as lea:
        await login(lea, "lea@example.org", PASSWORD)
        denied = await lea.put(_objets(space, "/processus/PRC-X/verrou"), json={"locked": True})
        assert denied.status_code == 403


def test_keep_lock_seulement_quand_l_ecriture_ne_le_donne_pas() -> None:
    before = CartoObject("A", "t", "B", locked=True)
    assert keep_lock(CartoObject("A", "t", "B"), before).locked is True
    assert keep_lock(CartoObject("A", "t", "B", locked=False), before).locked is False
    assert keep_lock(CartoObject("A", "t", "B"), None).locked is None


def test_drapeau_lu_et_ecrit() -> None:
    assert parse_object("cle: A\ntype: t\nnom: B\nlocked: true\n").locked is True
    # Une valeur écrite à la main autrement que `true` se lit comme absente.
    assert parse_object("cle: A\ntype: t\nnom: B\nlocked: oui\n").locked is None
    assert CartoObject("A", "t", "B", locked=True).document()["locked"] is True
    assert "locked" not in CartoObject("A", "t", "B", locked=False).document()


def test_le_type_est_cite_avant_la_fiche() -> None:
    assert ObjectLock().by is None and not ObjectLock().locked
    assert ObjectLock(by_object=True, by_type=True).by == "type"
    assert ObjectLock(by_object=True, ends=("a/B",)).by == "object"
    assert ObjectLock(ends=("a/B",)).by == "end"


# Ticket fdcd642c : une section `verrous` qui n'est pas un dictionnaire rend le fichier
# d'extension du type illisible.
_BAD_LOCKS = {"cartographie/types/processus.extend.yaml": "verrous: pas-un-dictionnaire\n"}


def _extend_refused(answer: Any) -> None:
    assert answer.status_code == 400, answer.text
    assert answer.json()["error"] == "carto_type_extend_unreadable"
    assert answer.json()["error_args"]["detail"]


async def test_extension_illisible_verrou_et_fiche_refus_nomme(space: ApiSpace) -> None:  # noqa: F811
    """Ticket fdcd642c, critères 2 et 3 : poser le verrou d'une fiche, ou ouvrir la fiche,
    quand le fichier d'extension du type est illisible rend un refus nommé, pas un 500.
    Un objet d'un autre type, lisible, garde son comportement (critère 5)."""
    forge_edit(space, _BAD_LOCKS)
    put = await space.client.put(_objets(space, "/processus/PRC-X/verrou"), json={"locked": True})
    _extend_refused(put)
    _extend_refused(await space.client.get(_objets(space, "/processus/PRC-X")))
    other = await _object(space, "document/DOC-Y") or {}
    assert other["locked"] is False
