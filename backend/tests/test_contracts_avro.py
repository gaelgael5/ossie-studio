"""Contrats Avro : parseur des sources Git et format de l'espace Contrats (ticket docflow
a4aa2865, epic « Contrats — espace Contrats et formats GraphQL / WSDL »).

Le parseur `avro` s'aligne sur `graphql` et `wsdl` : un `.avsc` ou un `.avpr` reconnu par
son contenu (un `.json` ne l'est jamais), identifié par son chemin, un schéma raw par type
nommé (imbriqués compris), les messages d'un protocole en `x-used-by` ; un type défini dans
un autre fichier n'est pas suivi mais signalé. Dans l'espace Contrats, `avro` est un format
comme les autres : dépôt d'un `.avsc` ou d'un `.avpr`, marquage « exposé » depuis raw.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.format import (
    Contract,
    ContractError,
    ContractVersion,
    check_deposit,
    default_filename,
    deposit_version,
    detect_format,
    expose_version,
    raw_contract_format,
    read_content,
    read_contract,
    read_contracts,
    save_contract,
    suggest_exposed_name,
    suggest_version_name,
    version_content_path,
)
from ossie_studio.contrats.operations import contract_operations, file_operations
from ossie_studio.contrats.raw import db_raw_contracts, db_with_contents, split_raw_path
from ossie_studio.models import GitSpace
from ossie_studio.parsers import avro, openapi
from ossie_studio.parsers.base import ParserError
from ossie_studio.parsers.contract_copies import AVRO_COPIES, COPY_KINDS, copy_names
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.parsers.registry import (
    code_plugins,
    conflicting_glob,
    contract_plugins,
    select_code_plugins,
)
from ossie_studio.sources.collect import SourceCollector
from ossie_studio.sources.explorer import FAMILIES, FAMILY_AVRO, collect_source_entries
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_collect_service import _base_branch, _make_bare_with, _push, _raw, setup
from tests.test_contracts_graphql_wsdl import _SDL

__all__ = ["setup"]  # fixture importée : pytest la trouve dans ce module

# Un schéma avec un record et un enum imbriqués, et un type défini dans un autre fichier.
_COMMANDE = {
    "type": "record",
    "name": "Commande",
    "namespace": "com.acme.commandes",
    "doc": "Une commande passée par un client.",
    "fields": [
        {"name": "numero", "type": "long", "doc": "Numéro de la commande."},
        {"name": "note", "type": ["null", "string"], "default": None},
        {"name": "passeeLe", "type": {"type": "long", "logicalType": "timestamp-millis"}},
        {
            "name": "client",
            "type": {
                "type": "record",
                "name": "Client",
                "fields": [
                    {"name": "nom", "type": "string"},
                    {
                        "name": "statut",
                        "type": {
                            "type": "enum",
                            "name": "Statut",
                            "namespace": "com.acme.clients",
                            "symbols": ["ACTIF", "INACTIF"],
                            "default": "ACTIF",
                        },
                    },
                ],
            },
        },
        {"name": "adresse", "type": "com.acme.commun.Adresse"},
    ],
}

_ADRESSE = {
    "type": "record",
    "name": "Adresse",
    "namespace": "com.acme.commun",
    "fields": [{"name": "ville", "type": "string"}],
}

_PROTOCOLE = {
    "protocol": "Commandes",
    "namespace": "com.acme.service",
    "types": [
        {
            "type": "record",
            "name": "Demande",
            "fields": [
                {"name": "numero", "type": "long"},
                {
                    "name": "montant",
                    "type": {
                        "type": "fixed",
                        "name": "Montant",
                        "size": 8,
                        "logicalType": "decimal",
                        "precision": 12,
                        "scale": 2,
                    },
                },
            ],
        },
        {"type": "record", "name": "Accuse", "fields": [{"name": "ok", "type": "boolean"}]},
        {"type": "error", "name": "Refus", "fields": [{"name": "motif", "type": "string"}]},
    ],
    "messages": {
        "passer": {
            "request": [{"name": "demande", "type": "Demande"}],
            "response": "Accuse",
            "errors": ["Refus"],
        },
        "annuler": {"request": [{"name": "numero", "type": "long"}], "response": "null"},
        # Le type rendu est défini ailleurs : signalé.
        "consulter": {
            "request": [{"name": "numero", "type": "long"}],
            "response": "com.acme.commun.Adresse",
        },
    },
}

_COMMANDE_AVSC = json.dumps(_COMMANDE, indent=2)
_ADRESSE_AVSC = json.dumps(_ADRESSE, indent=2)
_PROTOCOLE_AVPR = json.dumps(_PROTOCOLE, indent=2)
# Des JSON quelconques, dont un qui a la forme d'un schéma Avro : un `.json` n'est jamais
# lu comme de l'Avro, ni comme de l'OpenAPI.
_JSON_AVRO_LIKE = json.dumps({"type": "record", "name": "Parametres", "fields": []})
_PACKAGE_JSON = '{"name": "front", "version": "1.0.0", "dependencies": {}}'

_PREFIX_COMMANDE = "schemas-commande-avsc"
_PREFIX_PROTOCOLE = "protocole-commandes-avpr"


def _repo_files() -> dict[str, str]:
    return {
        "schemas/commande.avsc": _COMMANDE_AVSC,
        "schemas/adresse.avsc": _ADRESSE_AVSC,
        "protocole/commandes.avpr": _PROTOCOLE_AVPR,
        "config/parametres.json": _JSON_AVRO_LIKE,
        "front/package.json": _PACKAGE_JSON,
    }


def _by_key(objects: list) -> dict[str, dict]:  # type: ignore[type-arg]
    return {o.key: load_schema(o.schema) for o in objects}


# --- reconnaissance -------------------------------------------------------------


def test_reconnu_par_l_extension_et_le_contenu() -> None:
    """Critère 1 : `.avsc` (type nommé à la racine, ou dans un tableau racine) et `.avpr`
    (`protocol` et `types`) ; un `.json` n'est ni de l'Avro ni de l'OpenAPI."""
    assert avro.sniff_contract("s/commande.avsc", _COMMANDE_AVSC.encode()) == "avro"
    union = json.dumps(["null", _ADRESSE]).encode()
    assert avro.sniff_contract("s/union.AVSC", union) == "avro"
    assert avro.sniff_contract("p/commandes.avpr", _PROTOCOLE_AVPR.encode()) == "avro"
    # Le même contenu dans un `.json` : ignoré par les deux parseurs.
    assert avro.sniff_contract("c/parametres.json", _JSON_AVRO_LIKE.encode()) is None
    assert openapi.sniff_contract("c/parametres.json", _JSON_AVRO_LIKE.encode()) is None
    assert avro.sniff_contract("c/commande.json", _COMMANDE_AVSC.encode()) is None
    # Un `.avsc` sans type nommé, un `.avpr` sans `types` : rien à tirer, ignorés.
    assert avro.sniff_contract("s/texte.avsc", b'"string"') is None
    assert avro.sniff_contract("s/liste.avsc", b'{"type": "array", "items": "int"}') is None
    assert avro.sniff_contract("p/vide.avpr", b'{"protocol": "P"}') is None
    # Un JSON illisible qui a l'air d'Avro est retenu, pour être signalé.
    assert avro.sniff_contract("s/casse.avsc", b'{"type": "record", "name": ') == "avro"
    assert avro.sniff_contract("p/casse.avpr", b'{"protocol": "P", ') == "avro"
    assert avro.sniff_contract("s/autre.avsc", b"pas du json") is None


def test_le_parseur_se_choisit_sur_une_source_git() -> None:
    assert "avro" in {p.id for p in code_plugins()}
    assert "avro" in {p.id for p in contract_plugins()}
    assert [p.id for p in select_code_plugins(["openapi", "avro"])] == ["openapi", "avro"]
    assert conflicting_glob(["csharp", "openapi", "graphql", "wsdl", "avro", "markdown"]) is None
    assert FAMILY_AVRO in FAMILIES
    assert COPY_KINDS["avro"] is AVRO_COPIES


# --- conversion ----------------------------------------------------------------------


def test_avsc_un_schema_par_type_nomme_imbriques_compris() -> None:
    """Critères 1 et 3 : un schéma par type nommé, nom complet avec `namespace` ; union
    avec `null` facultative ; `timestamp-millis` → `date-time`."""
    objects, notes = avro.contract_schemas("schemas/commande.avsc", _COMMANDE_AVSC.encode())
    schemas = _by_key(objects)
    assert set(schemas) == {
        f"{_PREFIX_COMMANDE}-com-acme-commandes-commande",
        f"{_PREFIX_COMMANDE}-com-acme-commandes-client",
        f"{_PREFIX_COMMANDE}-com-acme-clients-statut",
    }
    commande = schemas[f"{_PREFIX_COMMANDE}-com-acme-commandes-commande"]
    assert commande["$id"] == f"{_PREFIX_COMMANDE}-com-acme-commandes-commande.schema.yaml"
    assert commande["title"] == "Commande"
    assert commande["description"] == "Une commande passée par un client."
    assert (commande["x-avro-kind"], commande["x-avro-namespace"]) == (
        "record",
        "com.acme.commandes",
    )
    assert commande["x-source"] == {"file": "schemas/commande.avsc", "pointer": "#"}
    props = commande["properties"]
    assert props["numero"] == {
        "type": "integer",
        "format": "int64",
        "description": "Numéro de la commande.",
    }
    # Critère 3.
    assert "note" not in commande["required"]
    assert props["note"] == {"type": "string", "default": None}
    assert props["passeeLe"] == {
        "type": "string",
        "format": "date-time",
        "x-avro-logical-type": "timestamp-millis",
    }
    assert props["client"] == {"$ref": f"{_PREFIX_COMMANDE}-com-acme-commandes-client.schema.yaml"}
    assert commande["required"] == ["numero", "passeeLe", "client", "adresse"]
    # Le record imbriqué hérite de l'espace de noms ; l'enum déclare le sien.
    client = schemas[f"{_PREFIX_COMMANDE}-com-acme-commandes-client"]
    assert client["x-source"]["pointer"] == "#/fields/3/type"
    statut = f"{_PREFIX_COMMANDE}-com-acme-clients-statut.schema.yaml"
    assert client["properties"]["statut"] == {"$ref": statut}
    enum = schemas[f"{_PREFIX_COMMANDE}-com-acme-clients-statut"]
    assert (enum["type"], enum["enum"], enum["default"]) == (
        "string",
        ["ACTIF", "INACTIF"],
        "ACTIF",
    )
    assert enum["x-avro-kind"] == "enum"
    # Un `.avsc` n'a pas d'opérations.
    assert all("x-used-by" not in s for s in schemas.values())
    # Critère 2 : type défini dans un autre fichier → non suivi, signalé.
    assert props["adresse"] == {"x-unresolved-type": "com.acme.commun.Adresse"}
    assert [(n.source, n.cause, n.detail) for n in notes] == [
        ("schemas/commande.avsc", "unresolved_type", "com.acme.commun.Adresse")
    ]


def test_avpr_messages_en_x_used_by() -> None:
    """Critère 1 : les messages du protocole notés sur les types qu'ils reçoivent,
    renvoient ou lèvent ; un message qui cite un type absent est signalé."""
    objects, notes = avro.contract_schemas("protocole/commandes.avpr", _PROTOCOLE_AVPR.encode())
    schemas = _by_key(objects)
    key = f"{_PREFIX_PROTOCOLE}-com-acme-service"
    assert set(schemas) == {f"{key}-demande", f"{key}-montant", f"{key}-accuse", f"{key}-refus"}
    assert schemas[f"{key}-demande"]["x-used-by"] == ["Commandes.passer"]
    assert schemas[f"{key}-accuse"]["x-used-by"] == ["Commandes.passer"]
    refus = schemas[f"{key}-refus"]
    assert (refus["x-used-by"], refus["x-avro-kind"]) == (["Commandes.passer"], "error")
    assert refus["x-source"]["pointer"] == "#/types/2"
    montant = schemas[f"{key}-montant"]
    assert "x-used-by" not in montant
    assert montant == {
        **montant,
        "type": "number",
        "x-avro-logical-type": "decimal",
        "x-avro-precision": 12,
        "x-avro-scale": 2,
        "x-avro-size": 8,
        "x-avro-kind": "fixed",
    }
    assert [(n.cause, n.detail) for n in notes] == [("unresolved_type", "com.acme.commun.Adresse")]
    found = avro.inspect_contract("protocole/commandes.avpr", _PROTOCOLE_AVPR.encode())
    assert found is not None and (found.status, found.format, found.title) == (
        "supported",
        "avro",
        "Commandes",
    )


def test_conversion_des_types() -> None:
    """Primitifs, unions, tableaux, maps et types logiques vers JSON Schema."""
    schema = {
        "type": "record",
        "name": "Tout",
        "fields": [
            {"name": "a", "type": ["null", "int", "string"]},
            {"name": "b", "type": ["int", "string"]},
            {"name": "c", "type": {"type": "array", "items": "double"}},
            {"name": "d", "type": {"type": "map", "values": ["null", "boolean"]}},
            {"name": "e", "type": {"type": "int", "logicalType": "date"}},
            {"name": "f", "type": {"type": "string", "logicalType": "uuid"}},
            {"name": "g", "type": {"type": "long", "logicalType": "timestamp-micros"}},
            {"name": "h", "type": "bytes"},
            {"name": "i", "type": {"type": "string", "logicalType": "inconnu"}},
            {"name": "j", "type": ["Tout", "null"]},
        ],
    }
    [obj], notes = avro.contract_schemas("t.avsc", json.dumps(schema).encode())
    body = load_schema(obj.schema)
    props = body["properties"]
    integer, string = {"type": "integer", "format": "int32"}, {"type": "string"}
    assert props["a"] == {"oneOf": [integer, string]}
    assert props["b"] == {"oneOf": [integer, string]}
    assert props["c"] == {"type": "array", "items": {"type": "number", "format": "double"}}
    assert props["d"] == {
        "type": "object",
        "additionalProperties": {"oneOf": [{"type": "null"}, {"type": "boolean"}]},
    }
    assert props["e"] == {"type": "string", "format": "date", "x-avro-logical-type": "date"}
    assert props["f"] == {"type": "string", "format": "uuid", "x-avro-logical-type": "uuid"}
    assert props["g"]["format"] == "date-time"
    assert props["h"] == {"type": "string", "x-avro-type": "bytes"}
    assert props["i"] == {"type": "string", "x-avro-logical-type": "inconnu"}
    assert props["j"] == {"$ref": "t-avsc-tout.schema.yaml"}  # récursif, facultatif
    assert body["required"] == ["b", "c", "d", "e", "f", "g", "h", "i"]
    assert notes == []


def test_fichier_mal_forme_signale_avec_sa_cause() -> None:
    """Critère 4 (parseur) : JSON illisible, forme Avro fautive — avec l'endroit."""
    with pytest.raises(ParserError) as exc:
        avro.contract_schemas("s/casse.avsc", b'{"type": "record", "name": ')
    assert exc.value.code == "syntax"
    sans_champs = json.dumps({"type": "record", "name": "A", "fields": "x"}).encode()
    with pytest.raises(ParserError) as exc:
        avro.contract_schemas("s/a.avsc", sans_champs)
    assert (exc.value.code, exc.value.detail) == (
        "syntax",
        "# : record A : « fields » doit être une liste",
    )
    champ = json.dumps({"type": "record", "name": "A", "fields": [{"name": "x"}]}).encode()
    with pytest.raises(ParserError) as exc:
        avro.contract_schemas("s/a.avsc", champ)
    assert exc.value.detail == "#/fields/0 : champ x sans « type »"
    found = avro.inspect_contract("s/a.avsc", champ)
    assert found is not None and (found.status, found.format) == ("invalid", "avro")


# --- collecte ------------------------------------------------------------------


async def _collect(collector: SourceCollector, space: GitSpace, url: str):  # type: ignore[no-untyped-def]
    return await collector.collect(
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
        author_email="a@a",
        force=False,
        parsers=["avro", "openapi"],
    )


async def test_collecte_un_schema_par_type_nomme_json_ignores(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critères 1 et 2 : un schéma par type nommé, les messages en `x-used-by` ; les JSON
    quelconques ignorés en silence ; le type défini dans un autre fichier reste non
    résolu (même si ce fichier est collecté), signalé dans le compte rendu."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", _repo_files())
    report = await _collect(collector, space, url)
    raw = _raw(tmp_path, space)
    names = {p.name for p in raw.glob("*.schema.yaml")}
    assert {
        f"{_PREFIX_COMMANDE}-com-acme-commandes-commande.schema.yaml",
        f"{_PREFIX_COMMANDE}-com-acme-commandes-client.schema.yaml",
        f"{_PREFIX_COMMANDE}-com-acme-clients-statut.schema.yaml",
        "schemas-adresse-avsc-com-acme-commun-adresse.schema.yaml",
        f"{_PREFIX_PROTOCOLE}-com-acme-service-demande.schema.yaml",
    } <= names
    assert not any("parametres" in n or "package" in n for n in names)
    demande = load_schema(
        (raw / f"{_PREFIX_PROTOCOLE}-com-acme-service-demande.schema.yaml").read_text("utf-8")
    )
    assert demande["x-used-by"] == ["Commandes.passer"]
    statuts = {f.path: f.statut for f in report.files}
    for path in ("config/parametres.json", "front/package.json"):
        assert statuts[path] == "ignoré", path
    assert report.errors == []
    # Critère 2.
    commande = load_schema(
        (raw / f"{_PREFIX_COMMANDE}-com-acme-commandes-commande.schema.yaml").read_text("utf-8")
    )
    assert commande["properties"]["adresse"] == {"x-unresolved-type": "com.acme.commun.Adresse"}
    assert {(n.source, n.cause, n.detail) for n in report.notes} == {
        ("schemas/commande.avsc", "unresolved_type", "com.acme.commun.Adresse"),
        ("protocole/commandes.avpr", "unresolved_type", "com.acme.commun.Adresse"),
    }


async def test_fichier_mal_forme_signale_les_autres_continuent(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critère 4."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    files = {
        **_repo_files(),
        "schemas/casse.avsc": '{"type": "record", "name": "Casse", ',
        "schemas/sans-champs.avsc": json.dumps({"type": "record", "name": "A", "fields": 1}),
    }
    url, _ = _make_bare_with(tmp_path, "src", files)
    report = await _collect(collector, space, url)
    causes = {e.source: (e.cause, e.detail) for e in report.errors}
    assert causes["schemas/casse.avsc"][0] == "syntax"
    assert causes["schemas/sans-champs.avsc"] == (
        "syntax",
        "# : record A : « fields » doit être une liste",
    )
    raw = _raw(tmp_path, space)
    assert (raw / f"{_PREFIX_COMMANDE}-com-acme-commandes-commande.schema.yaml").exists()
    assert (raw / f"{_PREFIX_PROTOCOLE}-com-acme-service-accuse.schema.yaml").exists()


async def test_avsc_modifie_seul_retransforme(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critère 5."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(tmp_path, "src", _repo_files())
    await _collect(collector, space, url)
    changed = {
        **_ADRESSE,
        "fields": [{"name": "ville", "type": "string"}, {"name": "cp", "type": "int"}],
    }
    (work / "schemas/adresse.avsc").write_text(json.dumps(changed), encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, url)
    assert report.read == 1  # seul le schéma modifié est relu
    assert report.modified == 1
    raw = _raw(tmp_path, space)
    adresse = load_schema(
        (raw / "schemas-adresse-avsc-com-acme-commun-adresse.schema.yaml").read_text("utf-8")
    )
    assert adresse["properties"]["cp"] == {"type": "integer", "format": "int32"}


async def test_rechercher_les_contrats_avro(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", _repo_files())
    found = await collector.find_contracts(
        space=space,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
    )
    assert [(c.path, c.format, c.status, c.title) for c in found] == [
        ("protocole/commandes.avpr", "avro", "supported", "Commandes"),
        ("schemas/adresse.avsc", "avro", "supported", "com.acme.commun.Adresse"),
        ("schemas/commande.avsc", "avro", "supported", "com.acme.commandes.Commande"),
    ]


# --- espace Contrats -------------------------------------------------------------------


def test_noms_des_copies_avro() -> None:
    assert copy_names(["p/commandes.avpr"], kind=AVRO_COPIES) == {
        "p/commandes.avpr": "p/contrat.full.avro.avpr"
    }
    assert copy_names(["s/a.avsc", "s/b.avsc"], kind=AVRO_COPIES) == {
        "s/a.avsc": "s/a.contrat.full.avro.avsc",
        "s/b.avsc": "s/b.contrat.full.avro.avsc",
    }


def test_deposer_un_avsc_et_un_avpr(tmp_path: Path) -> None:
    """Critère 6 (format) : un contrat Avro se crée et reçoit une version par dépôt d'un
    `.avsc` ou d'un `.avpr` ; un `.json` ou un autre format est refusé."""
    root = tmp_path / "espace"
    contract = Contract("CTR-EVENEMENTS", "Évènements commandes", "avro", domain="ventes")
    assert save_contract(root, contract, create=True) == []
    assert suggest_version_name(contract, _COMMANDE_AVSC.encode()) == "v1"
    # La date du dépôt est enregistrée (« mise à jour le », ticket 4fe25600) : fixée ici.
    now = "2026-01-01T00:00:00Z"
    deposit_version(root, "CTR-EVENEMENTS", "v1", "commande.avsc", _COMMANDE_AVSC.encode(), now=now)
    deposit_version(
        root, "CTR-EVENEMENTS", "v2", "commandes.avpr", _PROTOCOLE_AVPR.encode(), now=now
    )
    written = read_contract(root, "CTR-EVENEMENTS")
    assert written is not None
    assert written.versions == (
        ContractVersion("v1", file="versions/v1.avsc", updated_at=now),
        ContractVersion("v2", file="versions/v2.avpr", updated_at=now),
    )
    assert (root / "contrats/ventes.ctr-evenements.v2.version.avpr").read_text(
        "utf-8"
    ) == _PROTOCOLE_AVPR
    assert read_contracts(root).problems == []
    assert contract_operations(root, None, written) == ["annuler", "consulter", "passer"]

    assert detect_format("commande.avsc", _COMMANDE_AVSC.encode()) == "avro"
    assert detect_format("commande.json", _COMMANDE_AVSC.encode()) is None
    with pytest.raises(ContractError) as exc:
        check_deposit("avro", "commande.json", _COMMANDE_AVSC.encode())
    assert (exc.value.code, exc.value.detail) == ("contract_version_format_mismatch", "")
    with pytest.raises(ContractError) as exc:
        check_deposit("graphql", "commande.avsc", _COMMANDE_AVSC.encode())
    assert (exc.value.code, exc.value.detail) == ("contract_version_format_mismatch", "avro")
    with pytest.raises(ContractError) as exc:
        check_deposit("avro", "casse.avsc", b'{"type": "record", "name": "A"}')
    assert exc.value.code == "contract_version_malformed"


def test_nom_de_fichier_deduit_du_contenu() -> None:
    """Un dépôt sans nom (agent) : le contenu dit schéma ou protocole Avro."""
    assert default_filename(_COMMANDE_AVSC) == "contrat.avsc"
    assert default_filename(_PROTOCOLE_AVPR) == "contrat.avpr"
    assert default_filename(_SDL) == "contrat.graphql"


def test_operations_d_un_contrat_avro() -> None:
    assert file_operations("avro", "p.avpr", _PROTOCOLE_AVPR.encode()) == {
        "passer",
        "annuler",
        "consulter",
    }
    assert file_operations("avro", "s.avsc", _COMMANDE_AVSC.encode()) == set()
    assert file_operations("avro", "p.avpr", b"{") == set()


async def test_exposer_un_contrat_avro_trouve_dans_git(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critère 6 (raw) : la collecte tient la copie intégrale, l'explorateur la liste avec
    son format ; marquée « exposée », la version se lit dans cette copie, qui suit Git.
    L'espace Contrats la lit en base (ticket fe9b62bd) : la vue ne porte que le
    manifeste de la source."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(tmp_path, "src", _repo_files())
    await _collect(collector, space, url)
    raw = _raw(tmp_path, space)
    assert (raw / "contracts/protocole/contrat.full.avro.avpr").read_text(
        "utf-8"
    ) == _PROTOCOLE_AVPR
    entries = collect_source_entries(raw.parents[2], "api")
    assert sorted((c.path, c.format, c.source, c.operations) for c in entries.contracts) == [
        ("protocole/contrat.full.avro.avpr", "avro", "protocole/commandes.avpr", 3),
        ("schemas/adresse.contrat.full.avro.avsc", "avro", "schemas/adresse.avsc", 0),
        ("schemas/commande.contrat.full.avro.avsc", "avro", "schemas/commande.avsc", 0),
    ]

    root = tmp_path / "espace"
    (root / "sources" / "api").mkdir(parents=True)
    (root / "sources" / "api" / "manifest.yaml").write_text("slug: api\n", encoding="utf-8")

    async def content(c: Contract) -> str:
        """Le contenu de la version tel que l'écran le lit : l'objet en base."""
        async with collector._pool.acquire() as conn:
            raw = await db_raw_contracts(conn, space.id)
            rel = version_content_path(root, raw, c, c.versions[0])
            found = split_raw_path(rel) if rel is not None else None
            assert rel is not None and found is not None
            data = read_content(root, await db_with_contents(conn, space.id, raw, [found]), rel)
        assert data is not None
        return data.decode("utf-8")

    async with collector._pool.acquire() as conn:
        raw = await db_raw_contracts(conn, space.id)
    assert raw_contract_format(root, raw, "api", "schemas/commande.avsc") == "avro"
    contract = Contract("CTR-COMMANDES", "Commandes (Avro)", "avro", domain="ventes")
    assert save_contract(root, contract, create=True) == []
    assert suggest_exposed_name(root, raw, contract, "api", "schemas/commande.avsc") == "v1"
    exposed = expose_version(root, raw, contract, "v1", "api", "schemas/commande.avsc")
    assert await content(exposed) == _COMMANDE_AVSC
    assert [p.name for p in (root / "contrats").iterdir()] == ["ventes.ctr-commandes.contrat.yaml"]

    changed = {**_COMMANDE, "doc": "Version 2."}
    (work / "schemas/commande.avsc").write_text(json.dumps(changed), encoding="utf-8")
    _push(work)
    await _collect(collector, space, url)
    assert "Version 2." in await content(exposed)
    async with collector._pool.acquire() as conn:
        raw = await db_raw_contracts(conn, space.id)
    assert read_contracts(root, raw).problems == []
    assert not (root / "sources/api/raw").exists()


# --- API -------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/contrats{rest}"


async def test_api_contrat_avro_depot_et_texte_brut(space: ApiSpace) -> None:
    """Critère 6 (écran) : créé au format `avro`, une version par dépôt d'un `.avsc`,
    affichée en texte brut ; un `.json` est refusé."""
    listed = (await space.client.get(_url(space))).json()
    assert "avro" in listed["formats"]
    created = await space.client.post(
        _url(space),
        json={"key": "CTR-EVT", "name": "Évènements", "format": "avro", "domain": "ventes"},
    )
    assert created.status_code == 201, created.text
    analysis = await space.client.post(
        _url(space, "/CTR-EVT/versions/analyser"),
        json={"filename": "commande.avsc", "content": _COMMANDE_AVSC},
    )
    body = analysis.json()
    assert (body["valid"], body["detected_format"], body["suggested_name"]) == (True, "avro", "v1")
    deposited = await space.client.put(
        _url(space, "/CTR-EVT/versions/v1"),
        json={"filename": "commande.avsc", "content": _COMMANDE_AVSC},
    )
    assert deposited.status_code == 200, deposited.text
    shown = (await space.client.get(_url(space, "/CTR-EVT/versions/v1"))).json()
    assert (shown["format"], shown["text"], shown["readable"]) == ("avro", _COMMANDE_AVSC, None)
    assert shown["file"] == "contrats/ventes.ctr-evt.v1.version.avsc"
    refused = await space.client.put(
        _url(space, "/CTR-EVT/versions/v2"),
        json={"filename": "commande.json", "content": _COMMANDE_AVSC},
    )
    assert (refused.status_code, refused.json()["error"]) == (
        422,
        "contract_version_format_mismatch",
    )
