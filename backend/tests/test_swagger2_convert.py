"""Conversion Swagger 2.0 → OpenAPI 3.0 (ticket docflow 88b24cc4) et son rangement dans
l'espace Contrats : la conversion devient le fichier de la version, le fichier reçu est
gardé à côté. Aucune base : fonctions pures et fichiers temporaires."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from ossie_studio.contrats.format import (
    Contract,
    ContractError,
    check_contract,
    contract_path,
    deposit_version,
    detect_format,
    dump_contract,
    manifest_path,
    parse_contract,
    read_contract,
    received_format,
    remove_version,
)
from ossie_studio.parsers import openapi
from ossie_studio.parsers.openapi import OpenApiError
from ossie_studio.parsers.swagger2 import MAX_DEPTH, convert, convert_file

# Un petstore synthétique : chaque partie de Swagger 2.0 qui change de forme en 3.0.
PETSTORE: dict[str, Any] = {
    "swagger": "2.0",
    "info": {"title": "Animalerie", "version": "1.4.2"},
    "host": "api.animalerie.test",
    "basePath": "/v1",
    "schemes": ["https", "http"],
    "consumes": ["application/json"],
    "produces": ["application/json", "application/xml"],
    "tags": [{"name": "animaux"}],
    "x-proprio": "equipe-a",
    "paths": {
        "/animaux": {
            "parameters": [{"name": "X-Trace", "in": "header", "type": "string"}],
            "get": {
                "operationId": "listerAnimaux",
                "tags": ["animaux"],
                "parameters": [
                    {"$ref": "#/parameters/Limite"},
                    {
                        "name": "statut",
                        "in": "query",
                        "type": "array",
                        "items": {"type": "string", "enum": ["dispo", "vendu"]},
                        "collectionFormat": "multi",
                    },
                ],
                "responses": {
                    "200": {
                        "description": "La liste",
                        "schema": {"type": "array", "items": {"$ref": "#/definitions/Animal"}},
                        "headers": {"X-Total": {"type": "integer", "description": "Total"}},
                        "examples": {"application/json": [{"id": 1, "nom": "Rex"}]},
                    },
                    "default": {"$ref": "#/responses/Erreur"},
                },
            },
            "post": {
                "operationId": "creerAnimal",
                "parameters": [{"$ref": "#/parameters/CorpsAnimal"}],
                "responses": {"201": {"description": "Créé"}},
            },
        },
        "/animaux/{id}/photo": {
            "post": {
                "consumes": ["multipart/form-data"],
                "parameters": [
                    {"name": "id", "in": "path", "required": True, "type": "integer"},
                    {"name": "fichier", "in": "formData", "type": "file", "required": True},
                    {"name": "legende", "in": "formData", "type": "string", "description": "L"},
                ],
                "responses": {"204": {"description": "ok"}},
            }
        },
    },
    "parameters": {
        "Limite": {"name": "limite", "in": "query", "type": "integer", "default": 20},
        "CorpsAnimal": {
            "name": "animal",
            "in": "body",
            "required": True,
            "schema": {"$ref": "#/definitions/Animal"},
        },
    },
    "responses": {"Erreur": {"description": "Erreur", "schema": {"$ref": "#/definitions/Err"}}},
    "definitions": {
        "Animal": {
            "type": "object",
            "discriminator": "espece",
            "required": ["nom"],
            "properties": {
                "id": {"type": "integer", "format": "int64"},
                "nom": {"type": "string", "x-nullable": True},
                "proprio": {"$ref": "#/definitions/Personne"},
                "espece": {"type": "string"},
            },
        },
        # Références imbriquées : Personne → Adresse → Pays, et une liste de Personne.
        "Personne": {
            "type": "object",
            "properties": {
                "adresse": {"$ref": "#/definitions/Adresse"},
                "amis": {"type": "array", "items": {"$ref": "#/definitions/Personne"}},
            },
        },
        "Adresse": {"allOf": [{"$ref": "#/definitions/Pays"}, {"type": "object"}]},
        "Pays": {"type": "object", "properties": {"code": {"type": "string"}}},
        "Err": {"type": "object", "properties": {"message": {"type": "string"}}},
    },
    "securityDefinitions": {
        "cle": {"type": "apiKey", "name": "X-Cle", "in": "header"},
        "base": {"type": "basic"},
        "oauth": {
            "type": "oauth2",
            "flow": "accessCode",
            "authorizationUrl": "https://sso.test/auth",
            "tokenUrl": "https://sso.test/token",
            "scopes": {"lire": "Lire"},
        },
    },
    "security": [{"cle": []}],
}


def _refs(node: Any) -> list[str]:
    if isinstance(node, dict):
        own = [node["$ref"]] if "$ref" in node else []
        return own + [r for v in node.values() for r in _refs(v)]
    if isinstance(node, list):
        return [r for v in node for r in _refs(v)]
    return []


def test_convert_petstore_produit_un_openapi_3_lisible() -> None:
    out = convert(PETSTORE)
    assert out["openapi"] == "3.0.3"
    assert out["info"] == PETSTORE["info"]
    assert out["x-proprio"] == "equipe-a"
    assert out["servers"] == [
        {"url": "https://api.animalerie.test/v1"},
        {"url": "http://api.animalerie.test/v1"},
    ]
    assert set(out["components"]["schemas"]) == {"Animal", "Personne", "Adresse", "Pays", "Err"}
    # Plus aucune référence de forme 2.0, et chacune vise une entrée qui existe.
    for ref in _refs(out):
        section, name = ref.removeprefix("#/components/").split("/")
        assert name in out["components"][section], ref
    analysis = openapi.analyze(json.dumps(out).encode())
    assert (analysis.operation_count, analysis.schema_count) == (3, 5)


def test_convert_refs_imbriquees_reecrites() -> None:
    schemas = convert(PETSTORE)["components"]["schemas"]
    assert schemas["Personne"]["properties"]["adresse"] == {"$ref": "#/components/schemas/Adresse"}
    assert schemas["Personne"]["properties"]["amis"]["items"] == {
        "$ref": "#/components/schemas/Personne"
    }
    assert schemas["Adresse"]["allOf"][0] == {"$ref": "#/components/schemas/Pays"}
    assert schemas["Animal"]["discriminator"] == {"propertyName": "espece"}
    assert schemas["Animal"]["properties"]["nom"] == {"type": "string", "nullable": True}


def test_convert_body_global_devient_request_body() -> None:
    post = convert(PETSTORE)["paths"]["/animaux"]["post"]
    assert "parameters" not in post
    assert post["requestBody"] == {
        "required": True,
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Animal"}}},
    }


def test_convert_form_data_devient_objet_multipart() -> None:
    post = convert(PETSTORE)["paths"]["/animaux/{id}/photo"]["post"]
    assert post["parameters"] == [
        {"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}
    ]
    body = post["requestBody"]
    assert body["required"] is True
    assert body["content"]["multipart/form-data"]["schema"] == {
        "type": "object",
        "properties": {
            "fichier": {"type": "string", "format": "binary"},
            "legende": {"type": "string", "description": "L"},
        },
        "required": ["fichier"],
    }


def test_convert_form_data_sans_consumes_de_formulaire_prend_urlencoded() -> None:
    doc = {
        "swagger": "2.0",
        "info": {"title": "F", "version": "1"},
        "paths": {
            "/login": {
                "post": {
                    "parameters": [{"name": "nom", "in": "formData", "type": "string"}],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    body = convert(doc)["paths"]["/login"]["post"]["requestBody"]
    assert list(body["content"]) == ["application/x-www-form-urlencoded"]
    assert "required" not in body


def test_convert_parametres_reponses_et_securite() -> None:
    out = convert(PETSTORE)
    get = out["paths"]["/animaux"]["get"]
    assert out["paths"]["/animaux"]["parameters"] == [
        {"name": "X-Trace", "in": "header", "schema": {"type": "string"}}
    ]
    assert get["parameters"][0] == {"$ref": "#/components/parameters/Limite"}
    assert get["parameters"][1]["style"] == "form" and get["parameters"][1]["explode"] is True
    assert out["components"]["parameters"]["Limite"]["schema"] == {"type": "integer", "default": 20}
    ok = get["responses"]["200"]
    assert set(ok["content"]) == {"application/json", "application/xml"}
    assert ok["content"]["application/json"]["example"] == [{"id": 1, "nom": "Rex"}]
    assert "example" not in ok["content"]["application/xml"]
    assert ok["headers"]["X-Total"] == {"description": "Total", "schema": {"type": "integer"}}
    assert get["responses"]["default"] == {"$ref": "#/components/responses/Erreur"}
    assert "content" not in out["paths"]["/animaux"]["post"]["responses"]["201"]
    schemes = out["components"]["securitySchemes"]
    assert schemes["base"] == {"type": "http", "scheme": "basic"}
    assert schemes["cle"] == {"type": "apiKey", "name": "X-Cle", "in": "header"}
    assert schemes["oauth"]["flows"]["authorizationCode"] == {
        "authorizationUrl": "https://sso.test/auth",
        "tokenUrl": "https://sso.test/token",
        "scopes": {"lire": "Lire"},
    }
    assert out["security"] == [{"cle": []}]


def test_convert_sans_host_garde_le_base_path() -> None:
    doc = {"swagger": "2.0", "info": {}, "basePath": "/api", "paths": {}}
    assert convert(doc)["servers"] == [{"url": "/api"}]
    assert "servers" not in convert({"swagger": "2.0", "info": {}, "paths": {}})


@pytest.mark.parametrize(
    ("doc", "code"),
    [
        ({"openapi": "3.0.0"}, "not_openapi"),
        (["swagger", "2.0"], "not_openapi"),
        (
            {"swagger": "2.0", "definitions": {"A": {"$ref": "#/definitions/Absent"}}},
            "ref_missing",
        ),
        (
            {
                "swagger": "2.0",
                "paths": {
                    "/x": {
                        "post": {
                            "parameters": [
                                {"name": "b", "in": "body", "schema": {}},
                                {"name": "f", "in": "formData", "type": "string"},
                            ],
                            "responses": {},
                        }
                    }
                },
            },
            "swagger_unconvertible",
        ),
        (
            {"swagger": "2.0", "securityDefinitions": {"s": {"type": "inconnu"}}},
            "swagger_unconvertible",
        ),
    ],
)
def test_convert_document_invalide_refuse(doc: Any, code: str) -> None:
    with pytest.raises(OpenApiError) as caught:
        convert(doc)
    assert caught.value.code == code


def test_convert_boucle_d_ancres_yaml_erreur_rendue() -> None:
    """Un alias YAML vers un ancêtre fait une structure infinie : erreur rendue."""
    raw = b"swagger: '2.0'\ninfo: {}\ndefinitions:\n  A: &a\n    properties:\n      b: *a\n"
    with pytest.raises(OpenApiError) as caught:
        convert_file("s.yaml", raw)
    assert (caught.value.code, caught.value.detail) == ("swagger_unconvertible", "profondeur")
    deep: dict[str, Any] = {"swagger": "2.0", "x-deep": {}}
    node = deep["x-deep"]
    for _ in range(MAX_DEPTH - 2):
        node["n"] = {}
        node = node["n"]
    assert convert(deep)["x-deep"]  # juste sous la borne : converti


def test_convert_file_garde_la_forme_recue() -> None:
    as_json = convert_file("s.json", json.dumps(PETSTORE).encode())
    assert json.loads(as_json)["openapi"] == "3.0.3"
    as_yaml = convert_file("s.yaml", yaml.safe_dump(PETSTORE).encode())
    assert as_yaml.startswith(b"openapi: 3.0.3")
    with pytest.raises(OpenApiError) as caught:
        convert_file("s.yaml", b"swagger: [\n")
    assert caught.value.code == "yaml_invalid"


# --- Rangement dans l'espace Contrats -----------------------------------------------------


def _space(tmp_path: Path) -> Path:
    contract = Contract(key="CTR-A", name="A", format="openapi", domain="ventes")
    target = tmp_path / manifest_path("ventes", "CTR-A")
    target.parent.mkdir(parents=True)
    target.write_text(dump_contract(contract), encoding="utf-8")
    return tmp_path


def test_received_format_reconnait_swagger_detect_format_reste_strict() -> None:
    raw = json.dumps(PETSTORE).encode()
    assert received_format("swagger.json", raw) == "openapi"
    assert detect_format("swagger.json", raw) is None


def test_depot_swagger_range_la_conversion_et_garde_l_original(tmp_path: Path) -> None:
    root = _space(tmp_path)
    raw = json.dumps(PETSTORE).encode()
    contract, replaced = deposit_version(root, "CTR-A", "1.4.2", "swagger.json", raw)
    version = contract.version("1.4.2")
    assert version is not None and replaced is False
    assert (version.file, version.original) == (
        # Converti, puis rangé en YAML (08/12/2026) ; le Swagger reçu reste en JSON.
        "versions/1.4.2.yaml",
        "versions/swagger2/1.4.2.json",
    )
    assert (root / contract_path(contract, version.original)).read_bytes() == raw
    analyzed = openapi.analyze((root / contract_path(contract, version.file)).read_bytes())
    assert analyzed.openapi == "3.0.3"
    assert (root / "contrats/ventes.ctr-a.1.4.2.swagger2.json").read_bytes() == raw
    manifest = (root / manifest_path("ventes", "CTR-A")).read_text(encoding="utf-8")
    assert "original: versions/swagger2/1.4.2.json" in manifest
    assert parse_contract(manifest).version("1.4.2") == version
    assert check_contract(root, contract) == []


def test_depot_openapi3_sur_une_version_convertie_retire_l_original(tmp_path: Path) -> None:
    root = _space(tmp_path)
    deposit_version(root, "CTR-A", "v1", "swagger.json", json.dumps(PETSTORE).encode())
    v3 = b'{"openapi": "3.0.3", "info": {"title": "A", "version": "1"}, "paths": {}}'
    contract, replaced = deposit_version(root, "CTR-A", "v1", "openapi.json", v3)
    assert replaced is True and contract.version("v1").original == ""  # type: ignore[union-attr]
    assert not (root / "contrats/ventes.ctr-a.v1.swagger2.json").exists()


def test_retirer_une_version_convertie_supprime_les_deux_fichiers(tmp_path: Path) -> None:
    root = _space(tmp_path)
    deposit_version(root, "CTR-A", "v1", "s.yaml", yaml.safe_dump(PETSTORE).encode())
    assert (root / "contrats/ventes.ctr-a.v1.swagger2.yaml").is_file()
    remove_version(root, "CTR-A", "v1")
    assert [f.name for f in (root / "contrats").iterdir()] == ["ventes.ctr-a.contrat.yaml"]


def test_depot_swagger_inconvertible_refuse_rien_n_est_ecrit(tmp_path: Path) -> None:
    root = _space(tmp_path)
    bad = b'{"swagger": "2.0", "definitions": {"A": {"$ref": "#/definitions/B"}}}'
    with pytest.raises(ContractError) as caught:
        deposit_version(root, "CTR-A", "v1", "swagger.json", bad)
    assert (caught.value.code, caught.value.detail) == (
        "contract_version_malformed",
        "ref_missing #/definitions/B",
    )
    assert [f.name for f in (root / "contrats").iterdir()] == ["ventes.ctr-a.contrat.yaml"]
    assert read_contract(root, "CTR-A").versions == ()  # type: ignore[union-attr]


def test_original_absent_ou_mal_place_signale(tmp_path: Path) -> None:
    root = _space(tmp_path)
    contract, _ = deposit_version(root, "CTR-A", "v1", "s.json", json.dumps(PETSTORE).encode())
    (root / "contrats/ventes.ctr-a.v1.swagger2.json").unlink()
    assert [p.code for p in check_contract(root, contract)] == ["contract_version_file_invalid"]
