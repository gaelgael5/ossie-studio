"""Comparer les méthodes de contrats avant de les associer (ticket docflow e4e7018f, epic
041b09e0). Exemples inventés : l'API d'une librairie en ligne, vue en direct et derrière
une passerelle.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.compare import (
    CLOSE,
    DIFFERENT,
    FIELD_EXTRA,
    FIELD_MISSING,
    FIELD_TYPE,
    MISSING,
    SAME,
    STATUS_UNREADABLE,
    Compared,
    compare_contracts,
    comparison_payload,
)
from ossie_studio.contrats.compare_read import read_methods
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_contracts_graphql_wsdl import _SDL, _WSDL11

_LIBRAIRIE = """openapi: 3.0.3
info: {title: Librairie, version: '1.0'}
paths:
  /livres/{id}:
    get:
      summary: Lire un livre
      parameters:
        - {name: id, in: path, required: true, schema: {type: string}}
        - {name: langue, in: query, schema: {type: string}}
      responses:
        '200':
          description: ok
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Livre'}
        '404': {description: absent}
  /livres:
    post:
      requestBody:
        required: true
        content:
          application/json:
            schema: {$ref: '#/components/schemas/Livre'}
      responses:
        '201': {description: créé}
components:
  schemas:
    Livre:
      type: object
      required: [titre]
      properties:
        titre: {type: string}
        pages: {type: integer, format: int32}
        auteur: {$ref: '#/components/schemas/Auteur'}
    Auteur:
      type: object
      required: [nom]
      properties:
        nom: {type: string}
        livres:
          type: array
          items: {$ref: '#/components/schemas/Livre'}
"""


def _methods(text: str, fmt: str = "openapi", filename: str = "c.yaml") -> dict:
    reading = read_methods(fmt, filename, text.encode())
    assert reading.error == "", reading.error
    return reading.methods


def test_deux_contrats_identiques_tout_pareil() -> None:
    ref = _methods(_LIBRAIRIE)
    column = compare_contracts(ref, _methods(_LIBRAIRIE))
    assert {d.state for d in column.cells.values()} == {SAME}
    assert (column.extras, column.similarity) == ((), 1.0)


def test_ref_resolus_et_cycle_arrete() -> None:
    ref = _methods(_LIBRAIRIE)
    get = ref["GET /livres/{}"]
    response = next(s for s in get.sections if s.key == "response:200")
    keys = [f.key for f in response.fields]
    assert keys[:4] == ["$", "titre", "pages", "auteur"]
    assert "auteur.nom" in keys and "auteur.livres[]" in keys
    # Livre → Auteur → Livre : le cycle n'est pas redéplié.
    assert "auteur.livres[].titre" not in keys


def test_chemins_renommes_apparies() -> None:
    other = _LIBRAIRIE.replace("/livres/{id}:", "/livres/{livreId}:").replace(
        "{name: id, in: path", "{name: livreId, in: path"
    )
    column = compare_contracts(_methods(_LIBRAIRIE), _methods(other))
    assert column.cells["GET /livres/{}"].state == SAME
    assert column.extras == ()


def test_champ_facultatif_en_plus_presque_pareil() -> None:
    other = _LIBRAIRIE.replace(
        "        pages: {type: integer, format: int32}\n",
        "        pages: {type: integer, format: int32}\n        resume: {type: string}\n",
    )
    column = compare_contracts(_methods(_LIBRAIRIE), _methods(other))
    post = column.cells["POST /livres"]
    assert (post.state, post.reasons) == (CLOSE, ("optional_added",))
    payload = _payload(_LIBRAIRIE, other, method="POST /livres")
    request = next(s for s in payload["detail"]["sections"] if s["kind"] == "request")
    row = next(r for r in request["fields"] if r["key"] == "resume")
    assert row["reference"] is None
    assert row["others"]["B"]["state"] == FIELD_EXTRA


def test_type_change_different() -> None:
    other = _LIBRAIRIE.replace("titre: {type: string}", "titre: {type: integer}")
    column = compare_contracts(_methods(_LIBRAIRIE), _methods(other))
    assert column.cells["POST /livres"].state == DIFFERENT
    assert "type_changed" in column.cells["POST /livres"].reasons
    payload = _payload(_LIBRAIRIE, other, method="POST /livres")
    request = next(s for s in payload["detail"]["sections"] if s["kind"] == "request")
    row = next(r for r in request["fields"] if r["key"] == "titre")
    assert row["others"]["B"]["state"] == FIELD_TYPE
    assert (row["reference"]["type"], row["others"]["B"]["field"]["type"]) == ("string", "integer")


def test_obligatoire_et_code_de_reponse_qui_manquent() -> None:
    other = _LIBRAIRIE.replace("        '404': {description: absent}\n", "")
    column = compare_contracts(_methods(_LIBRAIRIE), _methods(other))
    assert column.cells["GET /livres/{}"].reasons == ("outcome_missing",)
    assert column.cells["GET /livres/{}"].state == DIFFERENT
    # Le code en plus de l'autre côté ne fait que « presque pareil ».
    back = compare_contracts(_methods(other), _methods(_LIBRAIRIE))
    assert back.cells["GET /livres/{}"].state == CLOSE
    # Un champ obligatoire en moins.
    loose = _LIBRAIRIE.replace("required: [titre]", "required: []")
    column = compare_contracts(_methods(_LIBRAIRIE), _methods(loose))
    assert column.cells["POST /livres"].state == DIFFERENT


def test_format_et_description_presque_pareil() -> None:
    other = _LIBRAIRIE.replace("format: int32", "format: int64").replace(
        "summary: Lire un livre", "summary: Lire une fiche"
    )
    column = compare_contracts(_methods(_LIBRAIRIE), _methods(other))
    assert column.cells["GET /livres/{}"].state == CLOSE
    assert set(column.cells["GET /livres/{}"].reasons) == {"description_changed", "format_changed"}


def test_methode_manquante_et_en_plus() -> None:
    other = _LIBRAIRIE.replace("  /livres:\n    post:", "  /auteurs:\n    post:")
    column = compare_contracts(_methods(_LIBRAIRIE), _methods(other))
    assert column.cells["POST /livres"].state == MISSING
    assert column.extras == ("POST /auteurs",)
    # Une méthode pareille sur deux de la référence, une en plus : (1 + 0) / 3.
    assert round(column.similarity, 2) == 0.33
    payload = _payload(_LIBRAIRIE, other, method="POST /auteurs")
    assert payload["extras"]["B"] == [{"key": "POST /auteurs", "label": "POST /auteurs"}]
    # Le détail d'une méthode de l'autre seulement : la référence n'a aucun champ.
    request = next(s for s in payload["detail"]["sections"] if s["kind"] == "request")
    assert request["present"] == {"reference": False, "B": True}


def test_trois_contrats_et_changer_de_reference() -> None:
    other = _LIBRAIRIE.replace("  /livres:\n    post:", "  /auteurs:\n    post:")
    compared = [
        Compared("A", "Direct", "Ventes", methods=_methods(_LIBRAIRIE)),
        Compared("B", "Passerelle", "Ventes", methods=_methods(_LIBRAIRIE)),
        Compared("C", "Autre", "Ventes", methods=_methods(other)),
    ]
    first = comparison_payload("openapi", compared, "", "", supported=True)
    assert first["reference"] == "A"
    assert set(first["similarity"]) == {"B", "C"}
    again = comparison_payload("openapi", compared, "C", "", supported=True)
    assert again["reference"] == "C"
    assert [r["key"] for r in again["rows"]] == ["GET /livres/{}", "POST /auteurs"]
    assert again["rows"][1]["cells"]["A"]["state"] == MISSING
    assert again["extras"]["A"] == [{"key": "POST /livres", "label": "POST /livres"}]


def test_colonne_illisible_signalee_sans_erreur() -> None:
    broken = read_methods("openapi", "c.yaml", b"pas: [un contrat")
    assert broken.error
    compared = [
        Compared("A", "Direct", "Ventes", methods=_methods(_LIBRAIRIE)),
        Compared("B", "Abîmé", "Ventes", status=STATUS_UNREADABLE, error=broken.error),
        Compared("C", "Sans version", "Ventes", status="no_version"),
    ]
    payload = comparison_payload("openapi", compared, "A", "", supported=True)
    assert [c["status"] for c in payload["contracts"]] == ["ok", "unreadable", "no_version"]
    assert payload["similarity"] == {}
    assert payload["rows"][0]["cells"] == {}
    # Référence illisible : aucune ligne, la fenêtre reste ouverte.
    assert comparison_payload("openapi", compared, "B", "", supported=True)["rows"] == []


def test_format_pas_encore_compare() -> None:
    compared = [Compared("A", "Fichiers", "Ventes"), Compared("B", "Fichiers bis", "Ventes")]
    payload = comparison_payload("fichiers", compared, "", "", supported=False)
    assert (payload["supported"], payload["rows"]) == (False, [])


def test_graphql_wsdl_avro() -> None:
    gql = _methods(_SDL, "graphql", "schema.graphql")
    assert gql and all(k.split(".")[0] in ("Query", "Mutation", "Subscription") for k in gql)
    assert {d.state for d in compare_contracts(gql, gql).cells.values()} == {SAME}
    soap = _methods(_WSDL11, "wsdl", "service.wsdl")
    assert soap and {d.state for d in compare_contracts(soap, soap).cells.values()} == {SAME}
    # Les parties des messages dépliées champ par champ, types nommés du XSD compris.
    sent = next(s for s in soap["passer"].sections if s.kind == "input")
    fields = {f.key: (f.type, f.required) for f in sent.fields}
    assert fields["corps.numero"] == ("int", True)
    assert fields["corps.note"] == ("string", False)
    assert fields["corps.lignes"] == ("Ligne[]", True)
    assert fields["corps.lignes.quantite"] == ("int", True)
    assert fields["corps.@devise"] == ("string", True)
    without_note = _WSDL11.replace('<xs:element name="note" type="xs:string" minOccurs="0"/>', "")
    changed = compare_contracts(soap, _methods(without_note, "wsdl", "service.wsdl"))
    assert changed.cells["passer"].reasons == ("optional_missing",)
    schema = (
        '{"type": "record", "name": "Livre", "namespace": "librairie", "fields": ['
        '{"name": "titre", "type": "string"}, {"name": "pages", "type": ["null", "int"]}]}'
    )
    avro = _methods(schema, "avro", "livre.avsc")
    assert list(avro) == ["librairie.Livre"]
    changed = _methods(schema.replace('"string"', '"long"'), "avro", "livre.avsc")
    assert compare_contracts(avro, changed).cells["librairie.Livre"].state == DIFFERENT
    fewer = _methods(
        schema.replace(', {"name": "pages", "type": ["null", "int"]}', ""), "avro", "l.avsc"
    )
    assert compare_contracts(avro, fewer).cells["librairie.Livre"].state == CLOSE


def test_detail_champ_manquant() -> None:
    other = _LIBRAIRIE.replace("        pages: {type: integer, format: int32}\n", "")
    payload = _payload(_LIBRAIRIE, other, method="POST /livres")
    request = next(s for s in payload["detail"]["sections"] if s["kind"] == "request")
    row = next(r for r in request["fields"] if r["key"] == "pages")
    assert (row["others"]["B"]["state"], row["others"]["B"]["field"]) == (FIELD_MISSING, None)


# --- Un `required` qui n'est pas une liste de textes (ticket D2) ------------------------------

_REQUIRED_SUR_PROPRIETE = """openapi: 3.0.3
info: {title: Librairie, version: "1.0"}
paths:
  /livres:
    post:
      requestBody:
        content:
          application/json:
            schema:
              type: object
              properties:
                titre:
                  type: string
                  required: true
      responses:
        "201": {description: ok}
"""


def _request_fields(text: str) -> dict[str, bool]:
    """Les champs de la requête de `POST /livres` et leur obligation."""
    post = _methods(text)["POST /livres"]
    request = next(s for s in post.sections if s.key.startswith("request"))
    return {f.key: f.required for f in request.fields if f.key != "$"}


def test_required_vrai_sur_une_propriete_ne_casse_pas_la_lecture() -> None:
    """Un ancien document écrit `required: true` sur la propriété : la méthode et son champ
    sont lus, le champ n'est pas obligatoire."""
    assert _request_fields(_REQUIRED_SUR_PROPRIETE) == {"titre": False}


def _with_required(value: str, *, all_of: bool) -> str:
    """Un objet `titre`, `pages`, `t` dont le `required` vaut `value`, posé directement ou
    dans une branche d'un `allOf`. Le champ `t` montre un texte seul lu lettre à lettre."""
    props = "{titre: {type: string}, pages: {type: integer}, t: {type: string}}"
    schema = (
        f"{{allOf: [{{type: object, required: {value}, properties: {props}}}]}}"
        if all_of
        else f"{{type: object, required: {value}, properties: {props}}}"
    )
    return f"""openapi: 3.0.3
info: {{title: Librairie, version: "1.0"}}
paths:
  /livres:
    post:
      requestBody:
        content:
          application/json:
            schema: {schema}
      responses:
        "201": {{description: ok}}
"""


@pytest.mark.parametrize("all_of", [False, True], ids=["direct", "allOf"])
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("titre", set()),
        ("[[titre]]", set()),
        ("3", set()),
        ("null", set()),
        ("true", set()),
        ("[]", set()),
        ("[titre, 3]", {"titre"}),
    ],
)
def test_required_lu_comme_une_liste_de_textes(value: str, expected: set, all_of: bool) -> None:
    """Seuls les textes d'une liste rendent un champ obligatoire ; un texte seul n'est pas
    pris pour la liste de ses lettres."""
    fields = _request_fields(_with_required(value, all_of=all_of))
    assert set(fields) == {"titre", "pages", "t"}
    assert {k for k, required in fields.items() if required} == expected


def _payload(ref: str, other: str, *, method: str = "") -> dict:
    compared = [
        Compared("A", "Direct", "Ventes", methods=_methods(ref)),
        Compared("B", "Passerelle", "Ventes", methods=_methods(other)),
    ]
    return comparison_payload("openapi", compared, "A", method, supported=True)


# --- La route ------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def _create(space: ApiSpace, key: str, fmt: str, content: str = "") -> None:
    url = f"{space.base}/contrats"
    created = await space.client.post(
        url, json={"key": key, "name": key, "format": fmt, "domain": "ventes"}
    )
    assert created.status_code == 201, created.text
    if content:
        deposited = await space.client.put(
            f"{url}/{key}/versions/v1", json={"filename": "c.yaml", "content": content}
        )
        assert deposited.status_code == 200, deposited.text


async def test_route_compare_la_derniere_version(space: ApiSpace) -> None:
    await _create(space, "CTR-DIRECT", "openapi", _LIBRAIRIE)
    other = _LIBRAIRIE.replace("titre: {type: string}", "titre: {type: integer}")
    await _create(space, "CTR-PASSERELLE", "openapi", _LIBRAIRIE)
    # La version la plus haute (la dernière du manifeste) est la seule comparée.
    v2 = await space.client.put(
        f"{space.base}/contrats/CTR-PASSERELLE/versions/v2",
        json={"filename": "c.yaml", "content": other},
    )
    assert v2.status_code == 200, v2.text
    await _create(space, "CTR-VIDE", "openapi")
    url = f"{space.base}/contrats/comparer"
    keys = [("cles", "CTR-DIRECT"), ("cles", "CTR-PASSERELLE"), ("cles", "CTR-VIDE")]
    found = await space.client.get(url, params=[*keys, ("methode", "POST /livres")])
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["reference"] == "CTR-DIRECT"
    assert [(c["key"], c["version"], c["status"]) for c in body["contracts"]] == [
        ("CTR-DIRECT", "v1", "ok"),
        ("CTR-PASSERELLE", "v2", "ok"),
        ("CTR-VIDE", "", "no_version"),
    ]
    post = next(r for r in body["rows"] if r["key"] == "POST /livres")
    assert post["cells"]["CTR-PASSERELLE"]["state"] == DIFFERENT
    assert "CTR-VIDE" not in post["cells"]
    assert body["detail"]["method"] == "POST /livres"

    # Changer de référence recalcule.
    again = await space.client.get(url, params=[*keys, ("reference", "CTR-PASSERELLE")])
    assert again.json()["reference"] == "CTR-PASSERELLE"


async def test_route_refus(space: ApiSpace) -> None:
    await _create(space, "CTR-DIRECT", "openapi", _LIBRAIRIE)
    await _create(space, "CTR-SOAP", "wsdl")
    await _create(space, "CTR-FICHIERS", "fichiers")
    await _create(space, "CTR-FICHIERS-BIS", "fichiers")
    url = f"{space.base}/contrats/comparer"
    one = await space.client.get(url, params=[("cles", "CTR-DIRECT")])
    assert (one.status_code, one.json()["error"]) == (422, "contract_compare_count")
    mixed = await space.client.get(url, params=[("cles", "CTR-DIRECT"), ("cles", "CTR-SOAP")])
    assert (mixed.status_code, mixed.json()["error"]) == (422, "contract_compare_formats")
    unknown = await space.client.get(url, params=[("cles", "CTR-DIRECT"), ("cles", "CTR-NON")])
    assert unknown.status_code == 404
    # Contrats de fichiers sans version : comparés (ticket bfbd89dd), rien à montrer.
    files = await space.client.get(
        url, params=[("cles", "CTR-FICHIERS"), ("cles", "CTR-FICHIERS-BIS")]
    )
    assert files.status_code == 200, files.text
    assert (files.json()["supported"], files.json()["rows"]) == (True, [])
    assert {c["status"] for c in files.json()["contracts"]} == {"no_version"}


async def test_route_compare_un_contrat_qui_ecrit_required_vrai(space: ApiSpace) -> None:
    """Ticket D2 : un contrat qui porte `required: true` sur une propriété ne fait plus
    échouer « Comparer »."""
    await _create(space, "CTR-DIRECT", "openapi", _LIBRAIRIE)
    await _create(space, "CTR-ANCIEN", "openapi", _REQUIRED_SUR_PROPRIETE)
    url = f"{space.base}/contrats/comparer"
    found = await space.client.get(url, params=[("cles", "CTR-DIRECT"), ("cles", "CTR-ANCIEN")])
    assert found.status_code == 200, found.text
    assert {c["status"] for c in found.json()["contracts"]} == {"ok"}
