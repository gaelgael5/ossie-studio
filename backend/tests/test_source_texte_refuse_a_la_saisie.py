"""Un texte de source que la base refuse est refusé à la saisie (ticket aba7b174).

Rejeu qui a ouvert le ticket : une source Git déclarée avec un libellé qui porte le
caractère nul répondait 201 ; chaque collecte répondait ensuite 502 `collect_failed`, sans
cause, parce que le libellé, la connexion et les paramètres partent tels quels en base avec
la collecte. Décision de Gael (27/12/2026, « refuser à la saisie ») : la validation du
manifeste refuse ce texte, avec la règle de `db/text.py` et un champ nommé
(`label_unstorable`, `connection_unstorable`, `parameters_unstorable`), par l'écran, par
l'agent comme dans un manifeste poussé hors d'Ossie. Une source déjà déclarée ainsi passe
« en erreur », et la liste des sources nomme le champ, jusqu'à la correction du libellé.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from ossie_studio.sources.manifest import ManifestError, manifest_from_mapping, parse_manifest
from tests.test_secret_owner import Join, join  # noqa: F401 — fixture partagée
from tests.test_source_connection_use import (  # noqa: F401 — fixture partagée
    GIT_PARAMS,
    Stage,
    _agent,
    _body,
    _tool,
    stage,
)

_NUL = "Acme\x00Librairie"
_DEMI = "Acme\ud800Librairie"  # demi-caractère UTF-16 isolé


def _git(**fields: Any) -> dict[str, Any]:
    mapping: dict[str, Any] = {
        "version": 2,
        "slug": "livres",
        "label": "Livres",
        "type": "git",
        "connection": "forge-a",
        "parameters": dict(GIT_PARAMS),
    }
    return {**mapping, **fields}


def _refused(mapping: dict[str, Any]) -> list[str]:
    with pytest.raises(ManifestError) as refused:
        manifest_from_mapping(mapping)
    return refused.value.fields


def _pushed(label: str = "Livres", connection: str = "forge-a") -> str:
    """Un manifeste écrit à la main (poussé hors d'Ossie), avec les échappements YAML."""
    return (
        f'version: 2\nslug: livres\nlabel: "{label}"\ntype: git\nconnection: "{connection}"\n'
        "parameters:\n  repository: octocat/r0\n  branch: main\n"
        "  directories: [src]\n  parsers: [jsonschema-demo]\n"
    )


async def _post_raw(scene: Stage, url: str, body: dict[str, Any], method: str = "POST") -> Any:
    """Le corps JSON écrit avec ses échappements `\\u…` : un demi-caractère isolé ne
    s'encode pas en UTF-8, l'appelant l'envoie échappé."""
    return await scene.alice.request(
        method,
        url,
        content=json.dumps(body, ensure_ascii=True),
        headers={"content-type": "application/json"},
    )


# --- La règle, dans la validation du manifeste -------------------------------------------


@pytest.mark.parametrize("label", [_NUL, _DEMI])
def test_le_libelle_refuse_par_la_base_est_un_refus_nomme(label: str) -> None:
    assert _refused(_git(label=label)) == ["label_unstorable"]


def test_la_connexion_refusee_par_la_base_est_un_refus_nomme() -> None:
    assert _refused(_git(connection="forge\x00a")) == ["connection_unstorable"]


@pytest.mark.parametrize(
    ("source_type", "parameters"),
    [
        ("git", {**GIT_PARAMS, "directories": ["src\x00"]}),
        ("git", {**GIT_PARAMS, "exclusions": ["tests/\ud800"]}),
        ("postgres", {"database": "librairie\x00"}),
        ("postgres", {"database": "librairie", "schemas": ["public\x00"]}),
        ("postgres", {"database": "librairie", "relation_profiles": ["\x00"]}),
        ("sqlserver", {"database": "librairie", "exclusions": ["a\ud800"]}),
    ],
)
def test_un_texte_des_parametres_refuse_par_la_base_est_un_refus_nomme(
    source_type: str, parameters: dict[str, Any]
) -> None:
    """Critère 3 : les textes que les contrôles par type ne lisent pas, qui partent en
    base avec la collecte (`source_parameters`)."""
    fields = _refused(_git(type=source_type, parameters=parameters))
    assert fields == ["parameters_unstorable"], fields


def test_une_cle_des_parametres_refusee_par_la_base_est_nommee() -> None:
    fields = _refused(_git(parameters={**GIT_PARAMS, "a\x00": 1}))
    assert "parameters_unstorable" in fields


@pytest.mark.parametrize("label", ["Librairie été", "Boutique 📚", "Ça « marche »"])
def test_accents_et_emoji_restent_acceptes_tels_quels(label: str) -> None:
    assert manifest_from_mapping(_git(label=label)).label == label


@pytest.mark.parametrize("label", ["Acme\\0Librairie", "Acme\\uD800Librairie"])
def test_un_manifeste_pousse_avec_un_tel_libelle_est_refuse_a_la_lecture(label: str) -> None:
    with pytest.raises(ManifestError) as refused:
        parse_manifest(_pushed(label))
    assert refused.value.fields == ["label_unstorable"]


# --- Critères 1 et 2 : par l'écran, sur une vraie base -----------------------------------


@pytest.mark.parametrize("label", [_NUL, _DEMI], ids=["nul", "demi-caractere"])
async def test_declarer_avec_un_tel_libelle_est_refuse(stage: Stage, label: str) -> None:  # noqa: F811
    declared = await _post_raw(
        stage, stage.sources, {"slug": "livres", "type": "git", **_body("forge-a", label=label)}
    )
    assert declared.status_code == 400, declared.text
    assert declared.json() == {
        "error": "invalid_request",
        "error_args": {"fields": ["label_unstorable"]},
    }
    assert "livres" not in await stage.listed(stage.alice)


async def test_declarer_avec_un_tel_parametre_ou_une_telle_connexion_est_refuse(
    stage: Stage,  # noqa: F811
) -> None:
    body = {"slug": "livres", "type": "git", **_body("forge-a", directories=["src\x00"])}
    declared = await stage.alice.post(stage.sources, json=body)
    assert declared.status_code == 400, declared.text
    assert declared.json()["error_args"]["fields"] == ["parameters_unstorable"]
    body = {"slug": "livres", "type": "git", **_body("forge\x00a")}
    declared = await stage.alice.post(stage.sources, json=body)
    assert declared.status_code == 400, declared.text
    assert declared.json()["error_args"]["fields"] == ["connection_unstorable"]


async def test_modifier_avec_un_tel_libelle_est_refuse_et_la_source_reste_collectable(
    stage: Stage,  # noqa: F811
) -> None:
    body = {"slug": "livres", "type": "git", **_body("forge-a", label="Librairie été 📚")}
    declared = await stage.alice.post(stage.sources, json=body)
    assert declared.status_code == 201, declared.text
    assert declared.json()["label"] == "Librairie été 📚"
    for label in (_NUL, _DEMI):
        updated = await _post_raw(
            stage, f"{stage.sources}/livres", _body("forge-a", label=label), method="PUT"
        )
        assert updated.status_code == 400, updated.text
        assert updated.json()["error_args"]["fields"] == ["label_unstorable"]
    updated = await stage.alice.put(
        f"{stage.sources}/livres", json=_body("forge-a", exclusions=["\x00"])
    )
    assert updated.status_code == 400, updated.text
    assert updated.json()["error_args"]["fields"] == ["parameters_unstorable"]
    collected = await stage.alice.post(f"{stage.sources}/livres/collect")
    assert collected.status_code == 200, collected.text


async def test_l_agent_passe_par_le_meme_refus(stage: Stage) -> None:  # noqa: F811
    token = await _agent(stage, "alice@example.org")
    ok, refusal = await _tool(
        stage, token, "declare_source", slug="livres", type="git",
        **_body("forge-a", label=_NUL),
    )  # fmt: skip
    assert not ok and "label_unstorable" in str(refusal), refusal
    ok, declared = await _tool(
        stage, token, "declare_source", slug="livres", type="git", **_body("forge-a")
    )
    assert ok, declared
    ok, refusal = await _tool(
        stage, token, "update_source", source="livres", **_body("forge-a", label=_NUL)
    )
    assert not ok and "label_unstorable" in str(refusal), refusal
    ok, refusal = await _tool(
        stage, token, "update_source", source="livres",
        **_body("forge-a", directories=["src\x00"]),
    )  # fmt: skip
    assert not ok and "parameters_unstorable" in str(refusal), refusal


# --- Critères 2 et 4 : un manifeste poussé, une source déclarée avant la correction ------


@pytest.mark.parametrize("label", ["Acme\\0Librairie", "Acme\\uD800Librairie"])
async def test_un_manifeste_pousse_avec_un_tel_libelle_est_en_erreur_et_nomme(
    stage: Stage,  # noqa: F811
    label: str,
) -> None:
    """Une source déclarée avant la correction est dans ce cas : la liste la dit en
    erreur et nomme le libellé ; la collecte est refusée par un code nommé, plus par un
    502 `collect_failed` sans cause."""
    stage.publish("livres", _pushed(label))
    listed = (await stage.listed(stage.alice))["livres"]
    assert listed["ok"] is False and listed["error"] == "label_unstorable", listed
    collected = await stage.alice.post(f"{stage.sources}/livres/collect")
    assert 400 <= collected.status_code < 500, collected.text
    assert stage.forge.cloned == []
    # Le libellé corrigé, la source se collecte.
    stage.publish("livres", _pushed("Acme Librairie"))
    assert (await stage.listed(stage.alice))["livres"]["ok"] is True
    collected = await stage.alice.post(f"{stage.sources}/livres/collect")
    assert collected.status_code == 200, collected.text
