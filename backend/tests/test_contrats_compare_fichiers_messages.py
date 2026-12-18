"""Comparer aussi les contrats de fichiers et de messages (MOM) avant de les associer
(ticket docflow bfbd89dd, epic 041b09e0). Exemples inventés : les fichiers d'inventaire
et les messages de commande d'une librairie en ligne.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.compare import (
    CLOSE,
    DIFFERENT,
    FIELD_EXTRA,
    SAME,
    Compared,
    compare_contracts,
    comparison_payload,
)
from ossie_studio.contrats.compare_read import UNREADABLE_SCHEMA, read_methods
from tests.space_fixture import ApiSpace, make_api_space

_STOCK = """parties:
- cle: entrepot
  nom: Entrepôt
fichiers:
- cle: stock
  nom: STOCK
  description: Le stock du jour
  emetteurs: [entrepot]
  forme:
    type: separateur
    separateur: ';'
    encodage: utf-8
    bom: false
    entete: true
  colonnes:
  - nom: Isbn
    type: texte
    longueur: 13
    obligation: obligatoire
  - nom: Quantite
    type: entier
    obligation: obligatoire
  - nom: Etat
    type: texte
    obligation: facultative
    liste: etats
  commande: Etat
  regles:
  - valeur: NEUF
    colonnes:
    - colonne: Quantite
      obligation: obligatoire
listes:
- cle: etats
  nom: États
  valeurs:
  - valeur: NEUF
  - valeur: OCCASION
"""

_OPTIONAL_COLUMN = """  - nom: Remarque
    type: texte
    obligation: facultative
"""
_REQUIRED_COLUMN = """  - nom: Rayon
    type: texte
    obligation: obligatoire
"""


def _files(text: str) -> dict[str, Any]:
    reading = read_methods("fichiers", "c.fichiers.yaml", text.encode())
    assert reading.error == "", reading.error
    return reading.methods


def _with_column(column: str) -> str:
    return _STOCK.replace("  commande: Etat\n", column + "  commande: Etat\n")


def test_fichiers_identiques_tout_pareil() -> None:
    stock = _files(_STOCK)
    assert list(stock) == ["stock"]
    assert stock["stock"].label == "stock (STOCK)"
    column = compare_contracts(stock, _files(_STOCK))
    assert {d.state for d in column.cells.values()} == {SAME}
    assert column.similarity == 1.0


def test_colonne_obligatoire_en_plus_differente_facultative_presque_pareille() -> None:
    stock = _files(_STOCK)
    required = compare_contracts(stock, _files(_with_column(_REQUIRED_COLUMN)))
    assert required.cells["stock"].state == DIFFERENT
    assert required.cells["stock"].reasons == ("required_added",)
    optional = compare_contracts(stock, _files(_with_column(_OPTIONAL_COLUMN)))
    assert (optional.cells["stock"].state, optional.cells["stock"].reasons) == (
        CLOSE,
        ("optional_added",),
    )
    # Une colonne facultative en moins : presque pareil aussi.
    fewer = compare_contracts(_files(_with_column(_OPTIONAL_COLUMN)), stock)
    assert fewer.cells["stock"].reasons == ("optional_missing",)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("    longueur: 13\n", "    longueur: 10\n"),  # longueur d'une colonne commune
        ("    type: entier\n", "    type: decimal\n"),  # type
        (  # obligation
            "    type: entier\n    obligation: obligatoire\n",
            "    type: entier\n    obligation: facultative\n",
        ),
        (  # « vide » n'est pas « facultative »
            "    obligation: facultative\n    liste: etats\n",
            "    obligation: vide\n    liste: etats\n",
        ),
        ("    separateur: ';'\n", "    separateur: ','\n"),  # forme
        ("    entete: true\n", "    entete: false\n"),
        ("  - valeur: OCCASION\n", ""),  # une valeur permise de moins
        ("      obligation: obligatoire\n", "      obligation: facultative\n"),  # règle
    ],
)
def test_ecarts_qui_rendent_un_fichier_different(old: str, new: str) -> None:
    changed = _STOCK.replace(old, new, 1)
    assert changed != _STOCK
    cell = compare_contracts(_files(_STOCK), _files(changed)).cells["stock"]
    assert cell.state == DIFFERENT, cell


def test_description_presque_pareil_et_detail_du_fichier() -> None:
    other = _with_column(_OPTIONAL_COLUMN).replace("Le stock du jour", "Stock quotidien")
    assert compare_contracts(_files(_STOCK), _files(other)).cells["stock"].reasons == (
        "description_changed",
        "optional_added",
    )
    compared = [
        Compared("A", "Entrepôt", "Ventes", methods=_files(_STOCK)),
        Compared("B", "Boutique", "Ventes", methods=_files(other)),
    ]
    payload = comparison_payload("fichiers", compared, "A", "stock", supported=True)
    assert payload["trait_gaps"] == []
    sections = {s["key"]: s for s in payload["detail"]["sections"]}
    assert list(sections) == ["shape", "columns", "values:Etat", "rules"]
    shape = {f["key"]: f["reference"]["type"] for f in sections["shape"]["fields"]}
    assert (shape["separateur"], shape["entete"]) == ('";"', "true")
    columns = {f["key"]: f for f in sections["columns"]["fields"]}
    assert columns["Isbn"]["reference"]["type"] == "texte(13)"
    assert columns["Remarque"]["others"]["B"]["state"] == FIELD_EXTRA
    values = [f["key"] for f in sections["values:Etat"]["fields"]]
    assert values == ["NEUF", "OCCASION"]
    rules = [f["key"] for f in sections["rules"]["fields"]]
    assert rules == ["$commande", "NEUF", "NEUF.Quantite"]


def test_fichier_illisible() -> None:
    reading = read_methods("fichiers", "c.fichiers.yaml", b"- une liste")
    assert reading.error


# --- Contrats de messages ----------------------------------------------------------------------

_COMMANDE = {
    "type": "object",
    "required": ["numero"],
    "properties": {
        "numero": {"type": "string"},
        "client": {"$ref": "#/$defs/Client"},
    },
    "$defs": {
        "Client": {
            "type": "object",
            "required": ["email"],
            "properties": {"email": {"type": "string", "format": "email"}},
        }
    },
}


def _messages_yaml(technology: str = "kafka", schema: dict[str, Any] | str = _COMMANDE) -> str:
    text = schema if isinstance(schema, str) else json.dumps(schema)
    envelope = (
        "    topic: librairie.commandes\n"
        if technology == "kafka"
        else "    exchange: librairie\n    routing_key: commande.passee\n"
    )
    return (
        f"technology: {technology}\n"
        "channels:\n"
        "- name: commandes\n"
        "  envelope:\n"
        f"{envelope}"
        "    headers:\n"
        "    - name: correlation-id\n"
        "      required: true\n"
        "  messages:\n"
        "  - name: CommandePassee\n"
        "    payload:\n"
        "      format: json-schema\n"
        f"      schema: {json.dumps(text)}\n"
    )


def _messages(text: str) -> tuple[dict[str, Any], dict[str, str]]:
    reading = read_methods("messages", "c.messages.yaml", text.encode())
    assert reading.error == "", reading.error
    return reading.methods, reading.traits


def test_messages_identiques_et_ref_resolus() -> None:
    methods, traits = _messages(_messages_yaml())
    assert list(methods) == ["commandes / CommandePassee"]
    assert traits == {"technology": "kafka"}
    payload = next(s for s in methods["commandes / CommandePassee"].sections if s.kind == "payload")
    fields = {f.key: (f.type, f.required, f.format) for f in payload.fields}
    assert fields["client.email"] == ("string", True, "email")
    assert fields["numero"] == ("string", True, "")
    same = compare_contracts(methods, _messages(_messages_yaml())[0])
    assert {d.state for d in same.cells.values()} == {SAME}


def test_message_champ_facultatif_en_plus_presque_pareil_visible_au_detail() -> None:
    wider = json.loads(json.dumps(_COMMANDE))
    wider["properties"]["note"] = {"type": "string"}
    ref, _ = _messages(_messages_yaml())
    other, _ = _messages(_messages_yaml(schema=wider))
    key = "commandes / CommandePassee"
    cell = compare_contracts(ref, other).cells[key]
    assert (cell.state, cell.reasons) == (CLOSE, ("optional_added",))
    compared = [
        Compared("A", "Commandes", "Ventes", methods=ref, traits={"technology": "kafka"}),
        Compared("B", "Commandes bis", "Ventes", methods=other, traits={"technology": "kafka"}),
    ]
    payload = comparison_payload("messages", compared, "A", key, supported=True)
    found = next(s for s in payload["detail"]["sections"] if s["kind"] == "payload")
    note = next(f for f in found["fields"] if f["key"] == "note")
    assert note["others"]["B"]["state"] == FIELD_EXTRA


def test_technologie_differente_signalee_en_tete() -> None:
    ref, ref_traits = _messages(_messages_yaml("kafka"))
    other, other_traits = _messages(_messages_yaml("rabbitmq"))
    compared = [
        Compared("A", "Kafka", "Ventes", methods=ref, traits=ref_traits),
        Compared("B", "Rabbit", "Ventes", methods=other, traits=other_traits),
    ]
    payload = comparison_payload("messages", compared, "A", "", supported=True)
    assert payload["trait_gaps"] == [
        {"key": "B", "trait": "technology", "reference": "kafka", "value": "rabbitmq"}
    ]
    assert payload["rows"][0]["cells"]["B"]["state"] == DIFFERENT


def test_schema_illisible_ne_ressemble_pas_a_un_schema_vide() -> None:
    methods, _ = _messages(_messages_yaml(schema="{pas du json"))
    payload = next(s for s in methods["commandes / CommandePassee"].sections if s.kind == "payload")
    assert [f.type for f in payload.fields] == [UNREADABLE_SCHEMA]


# --- La route ------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def _mom(space: ApiSpace, key: str, technology: str, envelope: dict[str, Any]) -> None:
    base = f"{space.base}/contrats"
    created = await space.client.post(
        base, json={"key": key, "name": key, "format": "messages", "domain": "ventes"}
    )
    assert created.status_code == 201, created.text
    url = f"{base}/{key}/messages/versions"
    version = await space.client.post(url, json={"name": "v1", "technology": technology})
    assert version.status_code == 201, version.text
    channel = {"name": "commandes", "description": "", "envelope": envelope}
    put = await space.client.put(f"{url}/v1/canaux", json={"channel": channel})
    assert put.status_code == 200, put.text
    message = {
        "name": "CommandePassee",
        "description": "",
        "payload": {"format": "json-schema", "schema": json.dumps(_COMMANDE)},
    }
    body = {"channel": "commandes", "message": message, "previous": ""}
    put = await space.client.put(f"{url}/v1/canaux/messages", json=body)
    assert put.status_code == 200, put.text


async def test_route_compare_deux_contrats_de_messages(space: ApiSpace) -> None:
    await _mom(space, "CTR-KAFKA", "kafka", {"topic": "librairie.commandes"})
    await _mom(space, "CTR-RABBIT", "rabbitmq", {"exchange": "librairie"})
    found = await space.client.get(
        f"{space.base}/contrats/comparer",
        params=[("cles", "CTR-KAFKA"), ("cles", "CTR-RABBIT")],
    )
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["supported"] is True
    assert [r["key"] for r in body["rows"]] == ["commandes / CommandePassee"]
    assert body["rows"][0]["cells"]["CTR-RABBIT"]["state"] == DIFFERENT
    assert body["trait_gaps"] == [
        {"key": "CTR-RABBIT", "trait": "technology", "reference": "kafka", "value": "rabbitmq"}
    ]
