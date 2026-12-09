from __future__ import annotations

import pytest
import yaml

from ossie_studio.parsers.conventions import load_schema
from ossie_studio.parsers.openapi import (
    Analysis,
    OpenApiError,
    OpenApiParser,
    analyze,
    proposed_version_name,
)


def _doc(**overrides: object) -> bytes:
    base: dict[str, object] = {
        "openapi": "3.1.0",
        "info": {"title": "API boutique", "version": "2.1.0"},
        "paths": {},
        "components": {"schemas": {}},
    }
    base.update(overrides)
    return yaml.safe_dump(base).encode("utf-8")


def _schema_of(parser: OpenApiParser, filename: str, raw: bytes, key: str) -> dict:
    objects = {o.key: o for o in parser.parse({filename: raw})}
    return load_schema(objects[key].schema)


# --- Analyse -----------------------------------------------------------------


def test_analyse_openapi_31() -> None:
    raw = _doc(
        components={
            "schemas": {
                "Commande": {"type": "object"},
                "Ligne": {"type": "object"},
            }
        },
        paths={
            "/commandes": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/Commande"}
                            }
                        }
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    )
    a = analyze(raw)
    assert isinstance(a, Analysis)
    assert a.openapi == "3.1.0"
    assert a.title == "API boutique"
    assert a.declared_version == "2.1.0"
    assert a.schema_count == 2
    assert a.operation_count == 1
    assert a.external_refs == []
    assert proposed_version_name(a.declared_version) == "v2"


def test_analyse_refuse_swagger_2() -> None:
    raw = yaml.safe_dump({"swagger": "2.0", "info": {}}).encode("utf-8")
    with pytest.raises(OpenApiError) as exc:
        analyze(raw)
    assert exc.value.code == "swagger_unsupported"


def test_analyse_refuse_non_openapi() -> None:
    with pytest.raises(OpenApiError) as exc:
        analyze(b"- ceci\n- n'est pas\n- un contrat\n")
    assert exc.value.code == "not_openapi"


def test_analyse_refuse_yaml_invalide() -> None:
    with pytest.raises(OpenApiError) as exc:
        analyze(b"{ ceci : : : pas valide")
    assert exc.value.code == "yaml_invalid"


def test_analyse_refuse_ref_interne_absente() -> None:
    raw = _doc(
        components={
            "schemas": {
                "Commande": {
                    "type": "object",
                    "properties": {"remise": {"$ref": "#/components/schemas/Remise"}},
                }
            }
        }
    )
    with pytest.raises(OpenApiError) as exc:
        analyze(raw)
    assert exc.value.code == "ref_missing"
    assert "Remise" in exc.value.detail


def test_analyse_signale_ref_externe_sans_refus() -> None:
    raw = _doc(
        components={
            "schemas": {
                "Commande": {
                    "type": "object",
                    "properties": {"montant": {"$ref": "commun.yaml#/Money"}},
                }
            }
        }
    )
    a = analyze(raw)
    assert a.external_refs == ["commun.yaml#/Money"]


@pytest.mark.parametrize(
    ("declared", "expected"),
    [("4.0.0", "v4"), ("", "v1"), ("1.2", "v1"), ("v3", "v3"), ("2026-01", "v2026")],
)
def test_version_proposee(declared: str, expected: str) -> None:
    assert proposed_version_name(declared) == expected


# --- Parseur : un schéma par objet, identifié par le chemin et la version déclarée ---
# (sources Git, ticket 56be38c6 ; le dépôt de fichiers a quitté les Sources, e3ea0336)


def test_un_schema_par_objet_prefixe_par_version() -> None:
    raw = _doc(
        components={"schemas": {"Commande": {"type": "object"}, "Ligne": {"type": "object"}}}
    )
    keys = sorted(o.key for o in OpenApiParser().parse({"v1.yaml": raw}))
    assert keys == ["v1-2-1-0-commande", "v1-2-1-0-ligne"]


def test_versions_coexistent() -> None:
    raw = _doc(components={"schemas": {"Commande": {"type": "object"}}})
    parser = OpenApiParser()
    keys_v1 = {o.key for o in parser.parse({"v1.yaml": raw})}
    keys_v2 = {o.key for o in parser.parse({"v2.yaml": raw})}
    # Commande v1 et v2 sont deux schémas distincts.
    assert keys_v1 == {"v1-2-1-0-commande"}
    assert keys_v2 == {"v2-2-1-0-commande"}


def test_schema_porte_origine_et_usage() -> None:
    raw = _doc(
        components={"schemas": {"Commande": {"type": "object"}}},
        paths={
            "/commandes": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/Commande"}
                            }
                        }
                    }
                }
            }
        },
    )
    schema = _schema_of(OpenApiParser(), "v1.yaml", raw, "v1-2-1-0-commande")
    assert schema["$id"] == "v1-2-1-0-commande.schema.yaml"
    assert schema["x-source"] == {"file": "v1.yaml", "pointer": "#/components/schemas/Commande"}
    assert schema["x-used-by"] == ["POST /commandes"]


def test_ref_interne_pointe_vers_le_fichier_genere() -> None:
    raw = _doc(
        components={
            "schemas": {
                "Commande": {
                    "type": "object",
                    "properties": {"ligne": {"$ref": "#/components/schemas/Ligne"}},
                },
                "Ligne": {"type": "object"},
            }
        }
    )
    schema = _schema_of(OpenApiParser(), "v2.yaml", raw, "v2-2-1-0-commande")
    assert schema["properties"]["ligne"] == {"$ref": "v2-2-1-0-ligne.schema.yaml"}


def test_ref_externe_devient_x_unresolved() -> None:
    raw = _doc(
        components={
            "schemas": {
                "Commande": {
                    "type": "object",
                    "properties": {"montant": {"$ref": "commun.yaml#/Money"}},
                }
            }
        }
    )
    schema = _schema_of(OpenApiParser(), "v1.yaml", raw, "v1-2-1-0-commande")
    assert schema["properties"]["montant"] == {"x-unresolved-type": "commun.yaml#/Money"}


# --- Conversion 3.0 → 2020-12 ------------------------------------------------


def test_30_nullable_type_admet_null() -> None:
    raw = _doc(
        openapi="3.0.3",
        components={
            "schemas": {
                "Commande": {
                    "type": "object",
                    "properties": {"note": {"type": "string", "nullable": True}},
                }
            }
        },
    )
    schema = _schema_of(OpenApiParser(), "v1.yaml", raw, "v1-2-1-0-commande")
    assert schema["properties"]["note"]["type"] == ["string", "null"]
    assert "nullable" not in schema["properties"]["note"]


def test_30_nullable_avec_ref_devient_anyof() -> None:
    raw = _doc(
        openapi="3.0.3",
        components={
            "schemas": {
                "Commande": {
                    "type": "object",
                    "properties": {
                        "ligne": {"$ref": "#/components/schemas/Ligne", "nullable": True}
                    },
                },
                "Ligne": {"type": "object"},
            }
        },
    )
    schema = _schema_of(OpenApiParser(), "v1.yaml", raw, "v1-2-1-0-commande")
    ligne = schema["properties"]["ligne"]
    assert ligne == {"anyOf": [{"$ref": "v1-2-1-0-ligne.schema.yaml"}, {"type": "null"}]}


def test_30_example_devient_examples() -> None:
    raw = _doc(
        openapi="3.0.3",
        components={"schemas": {"Commande": {"type": "string", "example": "ABC"}}},
    )
    schema = _schema_of(OpenApiParser(), "v1.yaml", raw, "v1-2-1-0-commande")
    assert schema["examples"] == ["ABC"]
    assert "example" not in schema


def test_30_exclusive_minimum_booleen_devient_numerique() -> None:
    raw = _doc(
        openapi="3.0.3",
        components={
            "schemas": {"Commande": {"type": "integer", "minimum": 5, "exclusiveMinimum": True}}
        },
    )
    schema = _schema_of(OpenApiParser(), "v1.yaml", raw, "v1-2-1-0-commande")
    assert schema["exclusiveMinimum"] == 5
    assert "minimum" not in schema


def test_31_type_tableau_inchange() -> None:
    raw = _doc(
        components={"schemas": {"Commande": {"type": ["string", "null"], "example": "x"}}},
    )
    schema = _schema_of(OpenApiParser(), "v1.yaml", raw, "v1-2-1-0-commande")
    # 3.1 : type tableau gardé ; example (OpenAPI) normalisé en examples (standard).
    assert schema["type"] == ["string", "null"]
    assert schema["examples"] == ["x"]
    assert "example" not in schema


def test_sortie_deterministe() -> None:
    raw = _doc(components={"schemas": {"Commande": {"type": "object"}}})
    parser = OpenApiParser()
    first = parser.parse({"v1.yaml": raw})[0].schema
    second = parser.parse({"v1.yaml": raw})[0].schema
    assert first == second
    assert first.endswith("\n")


# --- Lecteur YAML et analyse retenue (ticket cec00d29) ------------------------------

_HEAD = "openapi: 3.0.3\ninfo: {title: T, version: '1'}\n"
# Ce que les contrats des tests portent et que les deux lecteurs doivent lire de même :
# codes de réponse en clés entières, dates, booléens YAML 1.1, clés en double, ancres
# et clé de fusion, Unicode, JSON (y compris des paires de substitution échappées, que
# libyaml refuse et que le lecteur Python accepte).
_READER_CASES = [
    _HEAD + "paths:\n  /a:\n    get:\n      responses:\n        200: {description: ok}\n"
    "        '201': {description: créé}\n",
    _HEAD + "x-dates: {jour: 2026-12-08, instant: 2026-12-08T10:00:00Z}\n",
    _HEAD + "x-bool: [yes, No, on, OFF, true, 12:30, 0o17, 08, 1e3]\n",
    _HEAD + "x-double: 1\nx-double: 2\n",
    _HEAD + "x-base: &base {type: string}\nx-fusion: {<<: *base, format: date}\n",
    _HEAD + 'x-texte: "\U0001f600 é"\n',
    '{"openapi": "3.0.3", "info": {"title": "T", "version": "1"}, "paths": {},'
    ' "x-n": [1, 2.5, null, true, 1e3], "x-e": "\\ud83d\\ude00"}',
]


def _forbidden(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("lecteur YAML en Python pur appelé")


@pytest.mark.parametrize(
    "text",
    _READER_CASES,
    ids=["codes-entiers", "dates", "booleens", "cles-en-double", "fusion", "unicode", "json"],
)
def test_load_document_lecteur_rapide_meme_document_que_le_lecteur_python(
    text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 3 : libyaml quand il est là, même résultat que `yaml.safe_load`."""
    from ossie_studio.parsers.openapi import load_document

    expected = yaml.load(text, Loader=yaml.SafeLoader)
    monkeypatch.setattr(yaml, "safe_load", _forbidden)
    assert load_document(text.encode("utf-8")) == expected


def _count_yaml_loads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Compte les chargements YAML (`yaml.safe_load` passe aussi par `yaml.load`)."""
    calls = [0]
    original = yaml.load

    def counted(*args: object, **kwargs: object) -> object:
        calls[0] += 1
        return original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(yaml, "load", counted)
    return calls


def test_analyse_d_un_meme_contenu_chargee_une_seule_fois(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Critère 2 : le dépôt analysait trois fois le même contenu."""
    raw = _doc(
        info={"title": "Analyse retenue", "version": "7.0.0"},
        components={"schemas": {"Commande": {"$ref": "https://ailleurs/x.yaml"}}},
    )
    calls = _count_yaml_loads(monkeypatch)
    first = analyze(raw)
    first.external_refs.append("modifié par l'appelant")
    second = analyze(raw)
    assert calls[0] == 1
    assert second.declared_version == "7.0.0"
    assert second.external_refs == ["https://ailleurs/x.yaml"]
    # Un autre contenu est analysé pour lui-même.
    other = _doc(info={"title": "Analyse retenue", "version": "8.0.0"})
    assert analyze(other).declared_version == "8.0.0"
    assert calls[0] == 2


def test_analyse_refusee_retenue_aussi(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = _doc(
        info={"title": "Refus retenu", "version": "1"},
        components={"schemas": {"A": {"$ref": "#/components/schemas/Absent"}}},
    )
    calls = _count_yaml_loads(monkeypatch)
    for _ in range(2):
        with pytest.raises(OpenApiError) as refused:
            analyze(raw)
        assert (refused.value.code, refused.value.detail) == (
            "ref_missing",
            "#/components/schemas/Absent",
        )
    assert calls[0] == 1


# --- Ancres imbriquées dans une source collectée (ticket 6b54d76f) ------------------


def test_collecte_ancres_piegees_fichiers_en_erreur_les_autres_collectes() -> None:
    """Critères 2 et 3 : la collecte se termine, chaque fichier piégé est en erreur avec
    une cause qui le nomme, le contrat sain est collecté."""
    from ossie_studio.sources.collect_core import TechManifest, run_collection
    from tests.test_import_contracts import RECURSIVE, bomb, deadline, merge_bomb

    sound = _doc(components={"schemas": {"Commande": {"type": "object"}}})
    files = {
        "api/bombe.yaml": bomb(12),
        "api/fusion.yaml": merge_bomb(12),
        "api/boucle.yaml": RECURSIVE,
        "api/sain.yaml": sound,
    }
    with deadline(5):
        plan = run_collection(files, (OpenApiParser(),), TechManifest(), {})
    causes = {e.source: e.detail for e in plan.errors}
    assert "une fois dépliées" in causes["api/bombe.yaml"]
    assert "une fois dépliées" in causes["api/fusion.yaml"]
    assert "se cite elle-même" in causes["api/boucle.yaml"]
    assert "api/sain.yaml" not in causes
    assert any("commande" in path for path in plan.writes)
    assert all(len(content) < 100_000 for content in plan.writes.values())


def test_collecte_juste_sous_la_borne_de_profondeur_sans_epuiser_la_pile() -> None:
    """La borne de profondeur (`MAX_NESTING`) laisse assez de pile à la conversion et à
    l'écriture du schéma, toutes deux récursives."""
    from ossie_studio.parsers.openapi import MAX_NESTING
    from ossie_studio.sources.collect_core import TechManifest, run_collection

    def nested(depth: int) -> bytes:
        body = "{items: " * depth + "{type: string}" + "}" * depth
        return (_HEAD + "paths: {}\ncomponents:\n  schemas:\n    A: " + body + "\n").encode()

    # Racine, `components`, `schemas`, `A` : quatre niveaux avant le premier `items`.
    deepest = MAX_NESTING - 5
    plan = run_collection({"api.yaml": nested(deepest)}, (OpenApiParser(),), TechManifest(), {})
    assert plan.errors == [] and len(plan.writes) == 1
    refused = run_collection(
        {"api.yaml": nested(deepest + 2)}, (OpenApiParser(),), TechManifest(), {}
    )
    assert [e.detail for e in refused.errors] == [f"plus de {MAX_NESTING} niveaux"]


# Ticket 6fc642af : un nom de schéma que YAML ne lit pas comme un texte (`No` → False,
# `404` → entier) faisait planter le parseur (TypeError au tri ou à la clé).
_NON_TEXT_NAMES = [("No", "False"), ("404", "404"), ("Null", "None"), ("~", "None"),
                   ("Yes", "True"), ("1.5", "1.5")]  # fmt: skip


def _contract_named(*names: str) -> bytes:
    body = "".join(f"    {n}:\n      type: object\n" for n in names)
    return (_HEAD + "paths: {}\ncomponents:\n  schemas:\n" + body).encode()


@pytest.mark.parametrize(("name", "read_as"), _NON_TEXT_NAMES)
def test_nom_de_schema_non_textuel_refus_nomme(name: str, read_as: str) -> None:
    from ossie_studio.sources.collect_core import TechManifest, run_collection

    files = {
        "api.yaml": _contract_named(name, "User"),
        "seul.yaml": _contract_named(name),
        "sain.yaml": _doc(components={"schemas": {"Commande": {"type": "object"}}}),
    }
    plan = run_collection(files, (OpenApiParser(),), TechManifest(), {})
    errors = {e.source: (e.cause, e.detail) for e in plan.errors}
    for path in ("api.yaml", "seul.yaml"):
        assert errors[path][0] == "syntax"
        assert errors[path][1].startswith("schema_name_not_text") and read_as in errors[path][1]
    assert "sain.yaml" not in errors and any("commande" in p for p in plan.writes)
    assert not any(p.startswith(("api-", "seul-")) for p in plan.writes)


def test_nom_de_schema_non_textuel_analyse_et_recherche_le_signalent() -> None:
    from ossie_studio.parsers.openapi import inspect_contract

    with pytest.raises(OpenApiError) as refused:
        analyze(_contract_named("No", "User"))
    assert refused.value.code == "schema_name_not_text"
    found = inspect_contract("api.yaml", _contract_named("404"))
    assert found is not None and (found.status, found.error) == ("invalid", "schema_name_not_text")


# Ticket aeaf6ab4 (2) : un nom de propriété que YAML ne lit pas comme un texte (`on` →
# True, `200` → entier) était écrit tel quel dans le raw (« true », « 200 »).
def _contract_with_property(prop: str, *, nested: bool = False) -> bytes:
    flat = f"      properties:\n        {prop}: {{type: string}}\n"
    deep = (
        "      properties:\n        lignes:\n          type: array\n          items:\n"
        "            type: object\n            properties:\n"
        f"              {prop}: {{type: string}}\n"
    )
    head = _HEAD + "paths: {}\ncomponents:\n  schemas:\n    Commande:\n      type: object\n"
    return (head + (deep if nested else flat)).encode()


@pytest.mark.parametrize(("prop", "read_as"), [("on", "True"), ("200", "200"), ("No", "False")])
@pytest.mark.parametrize("nested", [False, True])
def test_nom_de_propriete_non_textuel_refus_nomme(prop: str, read_as: str, nested: bool) -> None:
    from ossie_studio.sources.collect_core import TechManifest, run_collection

    files = {"api.yaml": _contract_with_property(prop, nested=nested)}
    plan = run_collection(files, (OpenApiParser(),), TechManifest(), {})
    cause, detail = {e.source: (e.cause, e.detail) for e in plan.errors}["api.yaml"]
    assert cause == "syntax" and detail.startswith("property_name_not_text")
    assert read_as in detail and "Commande" in detail
    assert not plan.writes
    with pytest.raises(OpenApiError) as refused:
        analyze(_contract_with_property(prop, nested=nested))
    assert refused.value.code == "property_name_not_text"


def test_nom_de_propriete_entre_guillemets_accepte() -> None:
    from ossie_studio.sources.collect_core import TechManifest, run_collection

    files = {"api.yaml": _contract_with_property("'on'", nested=True)}
    plan = run_collection(files, (OpenApiParser(),), TechManifest(), {})
    assert plan.errors == [] and len(plan.writes) == 1
    assert analyze(files["api.yaml"]).schema_count == 1
