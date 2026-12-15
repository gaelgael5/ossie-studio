"""Relation Flux → contrat de fichiers et fichier (ticket docflow 9d0054a7, epic « Contrats de
fichiers »).

Une référence d'une relation Flux vers un contrat de fichiers cite, facultativement, **un
fichier** (sa clé) au même niveau que l'opération d'un contrat d'API. Le fichier est cherché
dans toutes les versions ; disparu de toutes, la référence est signalée et reste sur la
relation ; une clé inconnue **nouvelle** est refusée à l'écriture.

L'exemple est abstrait et inventé (la demande est générique) : un flux entre deux
applications de test transporte `FICHIER_B` du « Contrat de test »."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoObject
from ossie_studio.cartographie.object_link_writes import file_save_object_links
from ossie_studio.cartographie.object_links import CONTRACT
from ossie_studio.cartographie.space import read_cartographie, save_object, save_objects
from ossie_studio.contrats.files import create_files_version, drop_file, update_spec
from ossie_studio.contrats.files_model import Column, DataFile, FilesSpec, Party
from ossie_studio.contrats.format import FORMAT_FILES, Contract, save_contract
from ossie_studio.doc_index.rules import CartoRule
from tests.carto_helpers import link_contracts, object_contracts
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

KEY = "CTR-TEST"
NOW = "2026-12-08T10:00:00Z"
LATER = "2026-12-09T08:30:00Z"
_SPEC = FilesSpec(
    parties=(Party("partie-a", "Partie A"), Party("partie-b", "Partie B")),
    files=(
        DataFile("fichier-a", "FICHIER_A", emitters=("partie-a",), columns=(Column("Id"),)),
        DataFile("fichier-b", "FICHIER_B", emitters=("partie-b",), columns=(Column("Id"),)),
    ),
)
_CARTO = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    ),
    "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
    # La sorte « contrat » cochée sur le type (ticket 0318d40d : aucune par défaut).
    "cartographie/types/flux.extend.yaml": "liens_permis:\n- contrat\n",
    "cartographie/objets/application/app-test-a.yaml": (
        "cle: APP-TEST-A\ntype: application\nnom: Application de test A\n"
    ),
    "cartographie/objets/application/app-test-b.yaml": (
        "cle: APP-TEST-B\ntype: application\nnom: Application de test B\n"
    ),
}
_API_CONTRACT = {
    "contrats/tests.ctr-api.contrat.yaml": (
        "cle: CTR-API\nnom: API de test\nformat: openapi\nversions:\n"
        "- version: v1\n  fichier: versions/v1.yaml\n"
    ),
    "contrats/tests.ctr-api.v1.version.yaml": (
        "openapi: 3.0.3\ninfo: {title: Test, version: 1.0.0}\npaths:\n"
        "  /lignes:\n    post: {responses: {'201': {description: ok}}}\n"
    ),
}
_FILE_B = {"contrat": KEY, "fichier": "fichier-b"}


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """La cartographie de test, un contrat d'API et le « Contrat de test » en version 1.0."""
    _write(tmp_path, {**_CARTO, **_API_CONTRACT})
    contract = Contract(key=KEY, name="Contrat de test", format=FORMAT_FILES, domain="tests")
    assert save_contract(tmp_path, contract, create=True) == []
    create_files_version(tmp_path, KEY, "1.0", now=NOW)
    update_spec(tmp_path, KEY, "1.0", lambda _spec: _SPEC, now=NOW)
    return tmp_path


def _flow(name: str = "Transporte le fichier", **extra: Any) -> CartoObject:
    return CartoObject(
        key="REL-TRANSPORTE",
        type="flux",
        name=name,
        source="application/APP-TEST-A",
        target="application/APP-TEST-B",
        **extra,
    )


def _link(root: Path, refs: list[dict[str, str]]) -> None:
    """Les contrats de la relation, par ses liens (ticket 0318d40d) ; créée au besoin."""
    if "flux/REL-TRANSPORTE" not in read_cartographie(root).objects:
        save_object(root, _flow(), create=True)
    file_save_object_links(root, "flux", "REL-TRANSPORTE", {CONTRACT: refs})


def _linked(root: Path) -> list[dict[str, Any]]:
    return list(read_cartographie(root).object_links["flux/REL-TRANSPORTE"].contracts)


def _flow_problems(root: Path) -> list[tuple[str, str]]:
    return [
        (p.code, p.detail) for p in read_cartographie(root).problems if p.code.startswith("flow_")
    ]


def _refused_codes(exc: pytest.ExceptionInfo[CartographieError]) -> list[tuple[str, str]]:
    return [(p.code, p.detail) for p in exc.value.problems]


# --- Le schéma de la référence ---------------------------------------------------------------


def test_le_fichier_s_ecrit_et_se_relit(root: Path) -> None:
    """Critères 1 et 2 : le contrat et son fichier, ou le contrat seul, sans signalement."""
    _link(root, [_FILE_B, {"contrat": KEY}])
    assert _linked(root) == [_FILE_B, {"contrat": KEY}]
    assert _flow_problems(root) == []


def test_fichier_et_operation_ensemble_refuses(root: Path) -> None:
    """Une entrée cite une opération (contrat d'API) ou un fichier, pas les deux ; une clé de
    fichier mal formée est refusée par le schéma."""
    with pytest.raises(CartographieError) as both:
        _link(root, [{**_FILE_B, "operation": "POST /lignes"}])
    assert [p.code for p in both.value.problems] == ["object_link_invalid"]
    with pytest.raises(CartographieError) as malformed:
        _link(root, [{"contrat": KEY, "fichier": "FICHIER_B"}])
    assert [p.code for p in malformed.value.problems] == ["object_link_invalid"]


# --- Un fichier qui disparaît du contrat ----------------------------------------------------


def test_fichier_retire_de_toutes_les_versions_signale(root: Path) -> None:
    """Critère 3 : signalé à la lecture et à la publication (avertissement) ; la référence
    reste sur la relation."""
    _link(root, [_FILE_B])
    update_spec(root, KEY, "1.0", lambda spec: drop_file(spec, "fichier-b"), now=LATER)
    assert _flow_problems(root) == [("flow_file_unknown", f"{KEY} · fichier-b")]
    assert _linked(root) == [_FILE_B]
    findings = [f for f in CartoRule().check(root) if f.message_code.startswith("flow_")]
    assert [(f.level, f.message_code, f.args) for f in findings] == [
        ("warning", "flow_file_unknown", {"detail": f"{KEY} · fichier-b", "field": "contrats"})
    ]


def test_fichier_present_dans_une_ancienne_version_valide(root: Path) -> None:
    """Critère 4 : présent dans 1.0, retiré de 1.1, la référence tient."""
    _link(root, [_FILE_B])
    create_files_version(root, KEY, "1.1", now=LATER)
    update_spec(root, KEY, "1.1", lambda spec: drop_file(spec, "fichier-b"), now=LATER)
    assert _flow_problems(root) == []


def test_reference_cassee_conservee_quand_on_modifie_les_liens(root: Path) -> None:
    """Une référence devenue cassée ne bloque pas une autre modification des liens : seule
    une clé inconnue nouvelle est refusée."""
    _link(root, [_FILE_B])
    update_spec(root, KEY, "1.0", lambda spec: drop_file(spec, "fichier-b"), now=LATER)
    _link(root, [_FILE_B, {"contrat": KEY}])
    assert _linked(root) == [_FILE_B, {"contrat": KEY}]


# --- Clé de fichier inconnue à l'écriture ------------------------------------------------------


def test_cle_de_fichier_inconnue_refusee_a_l_ecriture(root: Path) -> None:
    """Critère 5 : refusée avec le message, rien n'est écrit ; de même pour un fichier cité
    sur un contrat d'API, qui n'en a pas."""
    for refs, detail in (
        ([{"contrat": KEY, "fichier": "fichier-z"}], f"{KEY} · fichier-z"),
        ([{"contrat": "CTR-API", "fichier": "fichier-b"}], "CTR-API · fichier-b"),
    ):
        with pytest.raises(CartographieError) as refused:
            _link(root, refs)
        assert _refused_codes(refused) == [("flow_file_unknown", detail)]
        assert "flux/REL-TRANSPORTE" not in read_cartographie(root).object_links


def test_cle_inconnue_ajoutee_a_une_relation_existante_refusee(root: Path) -> None:
    _link(root, [_FILE_B])
    with pytest.raises(CartographieError) as refused:
        _link(root, [_FILE_B, {"contrat": KEY, "fichier": "fichier-z"}])
    assert _refused_codes(refused) == [("flow_file_unknown", f"{KEY} · fichier-z")]


def test_un_contrat_ne_s_ecrit_plus_dans_l_objet(root: Path) -> None:
    """Ticket 0318d40d : un lot (import, MCP) qui écrit `proprietes.contrats` est refusé,
    tout ou rien ; un contrat s'ajoute par les liens de l'objet, que le type contrôle."""
    good = _flow()
    bad = replace(good, key="REL-AUTRE", properties={"contrats": [_FILE_B]})
    with pytest.raises(CartographieError) as refused:
        save_objects(root, [(good, True), (bad, True)])
    assert [(p.code, p.field) for p in refused.value.problems] == [("property_unknown", "contrats")]
    assert "flux/REL-TRANSPORTE" not in read_cartographie(root).objects


# --- API ---------------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """L'espace de test : la cartographie, puis le « Contrat de test » écrit par l'API
    (version 1.0, deux parties, `FICHIER_A` et `FICHIER_B`)."""
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(sp, {**_CARTO, **_API_CONTRACT})
    url = f"{sp.base}/contrats"
    body = {"key": KEY, "name": "Contrat de test", "format": "fichiers", "domain": "Tests"}
    assert (await sp.client.post(url, json=body)).status_code == 201
    assert (await sp.client.post(f"{url}/{KEY}/versions", json={"name": "1.0"})).status_code == 201
    version = f"{url}/{KEY}/versions/1.0"
    for key, name in (("partie-a", "Partie A"), ("partie-b", "Partie B")):
        put = await sp.client.put(f"{version}/parties/{key}", json={"name": name, "create": True})
        assert put.status_code == 200, put.text
    for key, name in (("fichier-a", "FICHIER_A"), ("fichier-b", "FICHIER_B")):
        file_body: dict[str, Any] = {"name": name, "emitters": ["partie-a"], "create": True}
        put = await sp.client.put(f"{version}/fichiers/{key}", json=file_body)
        assert put.status_code == 200, put.text
    return sp


_CREATE = {
    "key": "REL-TRANSPORTE",
    "type": "flux",
    "name": "Transporte le fichier",
    "source": "application/APP-TEST-A",
    "target": "application/APP-TEST-B",
}


async def _save_flow(space: ApiSpace, refs: list[dict[str, str]]) -> Any:
    """La relation créée, puis ses contrats posés par ses liens (ticket 0318d40d)."""
    return await link_contracts(space, refs, key="REL-TRANSPORTE", create=_CREATE)


async def test_api_choisir_le_contrat_puis_le_fichier(space: ApiSpace) -> None:
    """Critères 1 et 2 : enregistré, relu ; la fiche du contrat propose ses fichiers (clé et
    nom) et liste le flux avec le fichier cité."""
    saved = await _save_flow(space, [_FILE_B, {"contrat": KEY}])
    assert saved.status_code == 200, saved.text
    fiche = await space.client.get(f"{space.base}/cartographie/objets/flux/REL-TRANSPORTE")
    assert await object_contracts(space, "REL-TRANSPORTE") == [_FILE_B, {"contrat": KEY}]
    assert [p["code"] for p in fiche.json()["problems"]] == []
    detail = (await space.client.get(f"{space.base}/contrats/{KEY}")).json()
    assert detail["files"] == [
        {"key": "fichier-a", "name": "FICHIER_A"},
        {"key": "fichier-b", "name": "FICHIER_B"},
    ]
    assert detail["operations"] == []
    assert [(f["ref"], f["fichier"], f["broken"]) for f in detail["flows"]] == [
        ("flux/REL-TRANSPORTE", "fichier-b", ""),
        ("flux/REL-TRANSPORTE", "", ""),
    ]


async def test_api_cle_de_fichier_inconnue_refusee(space: ApiSpace) -> None:
    """Critère 5 : refusé avec le problème qui nomme la référence ; rien n'est écrit."""
    refused = await _save_flow(space, [{"contrat": KEY, "fichier": "fichier-z"}])
    assert (refused.status_code, refused.json()["error"]) == (400, "carto_object_invalid")
    problems = refused.json()["error_args"]["problems"]
    assert [(p["code"], p["detail"]) for p in problems] == [
        ("flow_file_unknown", f"{KEY} · fichier-z")
    ]
    assert await object_contracts(space, "REL-TRANSPORTE") == []


async def test_api_contrat_d_api_inchange(space: ApiSpace) -> None:
    """Critère 6 : un contrat d'API garde ses opérations et n'a pas de fichier."""
    saved = await _save_flow(space, [{"contrat": "CTR-API", "operation": "POST /lignes"}])
    assert saved.status_code == 200, saved.text
    detail = (await space.client.get(f"{space.base}/contrats/CTR-API")).json()
    assert detail["operations"] == ["POST /lignes"]
    assert detail["files"] == []
    assert [(f["operation"], f["fichier"], f["broken"]) for f in detail["flows"]] == [
        ("POST /lignes", "", "")
    ]
