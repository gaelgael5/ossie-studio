"""Fiche d'un contrat de fichiers côté serveur (ticket docflow c568a195) : lire le contenu
d'une version, l'écrire élément par élément dans le brouillon, lecture seule sans
`contrats:write`.

L'exemple est celui du ticket, abstrait et inventé : « Contrat de test », parties « Partie A »
et « Partie B », `FICHIER_A` (3 colonnes) et `FICHIER_B` (6 colonnes)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api import _as, _create, _draft_paths

KEY = "CTR-TEST"
_SHAPE_B = {
    "kind": "separateur", "separator": ",", "encoding": "utf-8", "bom": True,
    "header": True, "quote": '"', "escape": '"',
}  # fmt: skip
_COLUMNS_B = ["Identifiant", "TypeLigne", "Code", "Horodatage", "Attributs", "Commentaire"]


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    created = await sp.client.post(
        f"{sp.base}/contrats",
        json={"key": KEY, "name": "Contrat de test", "format": "fichiers", "domain": "Tests"},
    )
    assert created.status_code == 201, created.text
    return sp


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/contrats/{KEY}{rest}"


def _ok(response: Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


def _refused(response: Response, status: int, code: str) -> dict[str, Any]:
    assert (response.status_code, response.json().get("error")) == (status, code), response.text
    body: dict[str, Any] = response.json()
    return body


async def _version(space: ApiSpace, name: str = "1.0") -> dict[str, Any]:
    return _ok(await space.client.post(_url(space, "/versions"), json={"name": name}), 201)


async def _spec(space: ApiSpace, version: str = "1.0") -> dict[str, Any]:
    return _ok(await space.client.get(_url(space, f"/versions/{version}/specification")))


async def _put(space: ApiSpace, rest: str, body: dict[str, Any], version: str = "1.0") -> Response:
    return await space.client.put(_url(space, f"/versions/{version}{rest}"), json=body)


async def _column(
    space: ApiSpace, name: str, *, previous: str = "", position: int | None = None, **fields: Any
) -> Response:
    body: dict[str, Any] = {"column": {"name": name, **fields}, "previous": previous}
    if position is not None:
        body["position"] = position
    return await _put(space, "/fichiers/fichier-b/colonnes", body)


async def _names(space: ApiSpace, file_key: str = "fichier-b") -> list[str]:
    files = (await _spec(space))["spec"]["files"]
    data_file = next(f for f in files if f["key"] == file_key)
    return [c["name"] for c in data_file["columns"]]


async def _example(space: ApiSpace) -> None:
    """Parties, `FICHIER_A` et `FICHIER_B` (forme et modèle de nom de l'exemple)."""
    await _version(space)
    for key, name in (("partie-a", "Partie A"), ("partie-b", "Partie B")):
        _ok(await _put(space, f"/parties/{key}", {"name": name, "create": True}))
    _ok(await _put(space, "/fichiers/fichier-a", {"name": "FICHIER_A", "create": True,
        "emitters": ["partie-a"]}))  # fmt: skip
    _ok(
        await _put(
            space,
            "/fichiers/fichier-b",
            {
                "name": "FICHIER_B",
                "description": "Les lignes échangées.",
                "emitters": ["partie-a", "partie-b"],
                "name_pattern": "FICHIER_B_<AAAAMMJJ>_<NNN>.csv",
                "shape": _SHAPE_B,
                "create": True,
            },
        )
    )


# --- Critère 1 : créé au format Fichiers, sans dépôt ------------------------------------------


async def test_creer_un_contrat_de_fichiers_dans_un_domaine(space: ApiSpace) -> None:
    listed = _ok(await space.client.get(f"{space.base}/contrats"))
    [summary] = [c for c in listed["contracts"] if c["key"] == KEY]
    assert (summary["format"], summary["domain"]) == ("fichiers", "tests")
    detail = _ok(await space.client.get(_url(space)))
    assert (detail["versions"], detail["next_version"]) == ([], "v1")
    # Aucun fichier à déposer : le dépôt est refusé, côté serveur aussi.
    _refused(
        await space.client.put(_url(space, "/versions/v1"),
                               json={"filename": "a.yaml", "content": "openapi: 3.0.0\n"}),
        422, "contract_version_not_depositable",
    )  # fmt: skip


async def test_premiere_version_vide_puis_la_suivante(space: ApiSpace) -> None:
    created = await _version(space, "1.0")
    [version] = created["versions"]
    assert (version["name"], version["origin"], version["available"]) == ("1.0", "written", True)
    assert created["versions_written"] == 1 and created["next_version"] == "1.1"
    spec = created["specification"]
    assert (spec["version"], spec["frozen"], spec["problems"]) == ("1.0", False, [])
    assert spec["spec"] == {"parties": [], "files": [], "lists": []}
    assert spec["column_types"] == ["texte", "entier", "decimal", "date", "date-heure", "booleen"]
    assert spec["obligations"] == ["obligatoire", "facultative", "vide"]
    _refused(
        await space.client.post(_url(space, "/versions"), json={"name": "1.0"}),
        409, "contract_version_taken",
    )  # fmt: skip
    _refused(
        await space.client.post(_url(space, "/versions"), json={"name": "un nom"}),
        422, "contract_version_name_invalid",
    )  # fmt: skip


# --- Critère 2 : fichiers, forme et modèle de nom relus à l'identique ------------------------


async def test_fichiers_et_forme_relus_a_l_identique(space: ApiSpace) -> None:
    await _example(space)
    spec = await _spec(space)
    assert spec["spec"]["parties"] == [
        {"key": "partie-a", "name": "Partie A"}, {"key": "partie-b", "name": "Partie B"},
    ]  # fmt: skip
    file_a, file_b = spec["spec"]["files"]
    assert (file_a["key"], file_a["name"], file_a["emitters"]) == (
        "fichier-a", "FICHIER_A", ["partie-a"],
    )  # fmt: skip
    assert file_b["shape"] == _SHAPE_B
    assert file_b["name_pattern"] == "FICHIER_B_<AAAAMMJJ>_<NNN>.csv"
    assert file_b["description"] == "Les lignes échangées."
    # Un fichier sans colonne est permis, et signalé.
    assert {(p["code"], p["where"]) for p in spec["problems"]} == {
        ("contract_files_file_no_column", "fichiers[0].colonnes"),
        ("contract_files_file_no_column", "fichiers[1].colonnes"),
    }


async def test_changer_l_en_tete_garde_les_colonnes(space: ApiSpace) -> None:
    await _example(space)
    _ok(await _column(space, "Identifiant", obligation="obligatoire"))
    changed = _ok(await _put(space, "/fichiers/fichier-b", {"name": "FICHIER_B2", "shape": _SHAPE_B,
                  "emitters": ["partie-b"]}))  # fmt: skip
    file_b = changed["specification"]["spec"]["files"][1]
    assert (file_b["name"], file_b["emitters"]) == ("FICHIER_B2", ["partie-b"])
    assert [c["name"] for c in file_b["columns"]] == ["Identifiant"]


# --- Critère 3 : colonnes dans l'ordre ---------------------------------------------------------


async def test_colonnes_saisies_deplacees_retirees_l_ordre_suit(space: ApiSpace) -> None:
    await _example(space)
    for name in _COLUMNS_B:
        _ok(await _column(space, name))
    assert await _names(space) == _COLUMNS_B
    move = _url(space, "/versions/1.0/fichiers/fichier-b/colonnes/deplacer")
    _ok(await space.client.post(move, json={"column": "Attributs", "position": 0}))
    assert (await _names(space))[0] == "Attributs"
    _ok(await space.client.post(move, json={"column": "Attributs", "position": 4}))
    assert await _names(space) == _COLUMNS_B
    removed = await space.client.delete(
        _url(space, "/versions/1.0/fichiers/fichier-b/colonnes"), params={"colonne": "Commentaire"}
    )
    _ok(removed)
    assert await _names(space) == _COLUMNS_B[:5]
    _ok(await _column(space, "Commentaire", length=100))
    assert await _names(space) == _COLUMNS_B
    # Inséré à un rang donné, puis renommé.
    _ok(await _column(space, "Avant", position=0))
    _ok(await _column(space, "Premier", previous="Avant", type="entier", length=3))
    columns = (await _spec(space))["spec"]["files"][1]["columns"]
    assert (columns[0]["name"], columns[0]["type"], columns[0]["length"]) == (
        "Premier",
        "entier",
        3,
    )


async def _add_columns(
    space: ApiSpace, columns: list[dict[str, Any]], version: str = "1.0"
) -> Response:
    url = _url(space, f"/versions/{version}/fichiers/fichier-b/colonnes/ajouter")
    return await space.client.post(url, json={"columns": columns})


async def test_coller_des_colonnes_les_ajoute_toutes_a_la_fin(space: ApiSpace) -> None:
    """Coller depuis un tableur : plusieurs colonnes, dans l'ordre, en une écriture."""
    await _example(space)
    _ok(await _column(space, "Identifiant"))
    written = _ok(
        await _add_columns(
            space,
            [
                {"name": name, "type": "entier" if name == "Code" else "texte"}
                for name in _COLUMNS_B[1:]
            ],
        )
    )
    columns = written["specification"]["spec"]["files"][1]["columns"]
    assert [c["name"] for c in columns] == _COLUMNS_B
    assert columns[2]["type"] == "entier"


async def test_coller_des_colonnes_toutes_ou_aucune(space: ApiSpace) -> None:
    await _example(space)
    _ok(await _column(space, "Code"))
    before = await _spec(space)
    # Un nom déjà pris, ou deux fois dans le collage : rien n'est ajouté.
    _refused(await _add_columns(space, [{"name": "Neuve"}, {"name": "Code"}]),
             422, "contract_files_duplicate")  # fmt: skip
    _refused(await _add_columns(space, [{"name": "X"}, {"name": "X"}]),
             422, "contract_files_duplicate")  # fmt: skip
    _refused(await _add_columns(space, [{"name": "Y", "type": "chaine"}]),
             422, "contract_files_column_type_unknown")  # fmt: skip
    assert (await _add_columns(space, [])).status_code == 422
    assert await _spec(space) == before
    await _version(space, "1.1")
    _refused(await _add_columns(space, [{"name": "Z"}]), 409, "contract_version_frozen")


async def test_importer_un_schema_cree_les_listes_des_enum(space: ApiSpace) -> None:
    """Importer depuis un schéma (Gael, 14/12/2026) : les listes de valeurs des `enum` sont
    créées dans la même écriture que les colonnes qui les citent ; toutes ou aucune."""
    await _example(space)
    url = _url(space, "/versions/1.0/fichiers/fichier-b/colonnes/ajouter")
    values = [{"value": "neuf"}, {"value": "occasion"}]
    body = {
        "columns": [{"name": "Etat", "list_key": "etat"}, {"name": "Note"}],
        "lists": [{"key": "etat", "name": "Etat", "values": values}],
    }
    written = _ok(await space.client.post(url, json=body))["specification"]["spec"]
    assert [c["name"] for c in written["files"][1]["columns"]] == ["Etat", "Note"]
    assert written["files"][1]["columns"][0]["list_key"] == "etat"
    created = next(v for v in written["lists"] if v["key"] == "etat")
    assert [v["value"] for v in created["values"]] == ["neuf", "occasion"]
    before = await _spec(space)
    # Une clé de liste déjà prise, une clé invalide, une valeur en double : rien n'est écrit.
    taken = {"columns": [{"name": "Autre", "list_key": "etat"}], "lists": [body["lists"][0]]}
    _refused(await space.client.post(url, json=taken), 422, "contract_files_duplicate")
    bad_key = {"columns": [{"name": "Autre", "list_key": "Mauvaise Cle"}],
               "lists": [{"key": "Mauvaise Cle", "values": [{"value": "a"}]}]}  # fmt: skip
    _refused(await space.client.post(url, json=bad_key), 422, "contract_files_key_invalid")
    twice = {"columns": [{"name": "Autre", "list_key": "sens"}],
             "lists": [{"key": "sens", "values": [{"value": "a"}, {"value": "a"}]}]}  # fmt: skip
    _refused(await space.client.post(url, json=twice), 422, "contract_files_duplicate")
    assert await _spec(space) == before


# --- Critères 4 et 5 : colonne qui contient une liste, listes de valeurs ---------------------


async def test_colonne_de_paires_et_listes_de_valeurs(space: ApiSpace) -> None:
    await _example(space)
    for name in _COLUMNS_B:
        _ok(await _column(space, name))
    _ok(await _put(space, "/listes/valeurs-a", {"name": "Valeurs de CLE_A", "create": True,
        "values": [{"value": "X"}, {"value": "Y"}]}))  # fmt: skip
    attributes = {
        "separator": "|",
        "pair": "=",
        "keys": [
            {"key": "CLE_A", "list_key": "valeurs-a", "description": "Valeur fermée"},
            {"key": "CLE_B", "type": "decimal", "format": "12.5"},
            {"key": "CLE_C", "format": "[A-Z]{2}[0-9]{4}"},
        ],
    }
    _ok(await _column(space, "Attributs", previous="Attributs", length=255, multiple=attributes))
    codes = {"name": "Codes", "create": True, "values": [
        {"value": "C1", "description": "Premier code"},
        {"value": "C2", "description": "Deuxième code"},
        {"value": "C3", "description": "Troisième code"},
    ]}  # fmt: skip
    _ok(await _put(space, "/listes/codes", codes))
    written = _ok(await _column(space, "Code", previous="Code", list_key="codes"))
    spec = written["specification"]
    # Seul `FICHIER_A`, encore sans colonne, est signalé.
    assert [p["where"] for p in spec["problems"]] == ["fichiers[0].colonnes"]
    columns = {c["name"]: c for c in spec["spec"]["files"][1]["columns"]}
    assert columns["Code"]["list_key"] == "codes"
    assert columns["Attributs"]["multiple"] == {
        "separator": "|",
        "pair": "=",
        "keys": [
            {"key": "CLE_A", "type": "texte", "format": "", "list_key": "valeurs-a",
             "description": "Valeur fermée"},
            {"key": "CLE_B", "type": "decimal", "format": "12.5", "list_key": "",
             "description": ""},
            {"key": "CLE_C", "type": "texte", "format": "[A-Z]{2}[0-9]{4}", "list_key": "",
             "description": ""},
        ],
    }  # fmt: skip
    lists = {v["key"]: v for v in spec["spec"]["lists"]}
    assert [(v["value"], v["description"]) for v in lists["codes"]["values"]] == [
        ("C1", "Premier code"), ("C2", "Deuxième code"), ("C3", "Troisième code"),
    ]  # fmt: skip
    # Une liste citée ne se retire pas ; une liste nouvelle ne remplace pas l'existante.
    _refused(await space.client.delete(_url(space, "/versions/1.0/listes/codes")),
             422, "contract_files_list_unknown")  # fmt: skip
    _refused(await _put(space, "/listes/codes", {"name": "Autre", "create": True}),
             422, "contract_files_duplicate")  # fmt: skip


# --- Critère 6 : erreurs refusées avec le message, rien n'est écrit ---------------------------


async def test_erreurs_refusees_rien_n_est_ecrit(space: ApiSpace) -> None:
    await _example(space)
    _ok(await _column(space, "Code"))
    before = await _spec(space)
    _refused(await _column(space, "Code"), 422, "contract_files_duplicate")
    refused = _refused(await _column(space, ""), 422, "contract_files_name_missing")
    assert refused["error_args"]["detail"].startswith("1.0 · ")
    _refused(await _put(space, "/fichiers/Fichier C", {"name": "C", "create": True}),
             422, "contract_files_key_invalid")  # fmt: skip
    _refused(await _put(space, "/fichiers/fichier-a", {"name": "A", "create": True}),
             422, "contract_files_duplicate")  # fmt: skip
    _refused(await _put(space, "/parties/partie-a", {"name": "A", "create": True}),
             422, "contract_files_duplicate")  # fmt: skip
    _refused(await space.client.delete(_url(space, "/versions/1.0/parties/partie-a")),
             422, "contract_files_party_unknown")  # fmt: skip
    _refused(await _column(space, "Type", type="chaine"), 422, "contract_files_column_type_unknown")
    _refused(
        await space.client.delete(_url(space, "/versions/1.0/fichiers/fichier-b/colonnes"),
                                  params={"colonne": "Absente"}),
        404, "contract_files_item_not_found",
    )  # fmt: skip
    no_separator = {"name": "FICHIER_B", "shape": {"separator": ""}}
    _refused(await _put(space, "/fichiers/fichier-b", no_separator),
             422, "contract_files_separator_missing")  # fmt: skip
    assert await _spec(space) == before


async def test_une_ancienne_version_est_figee(space: ApiSpace) -> None:
    await _example(space)
    created = await _version(space, "1.1")
    assert created["specification"]["spec"]["files"][1]["name"] == "FICHIER_B"
    assert (await _spec(space, "1.0"))["frozen"] is True
    _refused(await _put(space, "/parties/partie-c", {"name": "C", "create": True}),
             409, "contract_version_frozen")  # fmt: skip
    _ok(await _put(space, "/parties/partie-c", {"name": "C", "create": True}, version="1.1"))


async def test_note_de_version_et_mise_a_jour_le(space: ApiSpace) -> None:
    """Ticket 7a284a06, critères 4 et 5 : la note de la dernière version se pose et se
    relit ; une écriture date la dernière version, pas l'ancienne, figée, dont la note ne
    se change plus. La même note ne réécrit rien."""
    await _example(space)
    await _version(space, "1.1")
    before = await _spec(space, "1.0")
    noted = _ok(await _put(space, "/note", {"note": "  Ajout de CLE_C.  "}, version="1.1"))
    assert noted["specification"]["note"] == "Ajout de CLE_C."
    [old, new] = noted["versions"]
    assert (old["name"], old["note"], new["name"], new["note"]) == (
        "1.0",
        "",
        "1.1",
        "Ajout de CLE_C.",
    )
    stamped = new["updated_at"]
    again = _ok(await _put(space, "/note", {"note": "Ajout de CLE_C."}, version="1.1"))
    assert again["versions"][1]["updated_at"] == stamped
    _ok(await _put(space, "/parties/partie-c", {"name": "C", "create": True}, version="1.1"))
    after = await _spec(space, "1.0")
    assert after["updated_at"] == before["updated_at"]
    _refused(await _put(space, "/note", {"note": "trop tard"}), 409, "contract_version_frozen")


async def test_retirer_la_derniere_version_rend_l_avant_derniere_modifiable(
    space: ApiSpace,
) -> None:
    """Ticket 7a284a06, critère 8 (Gael, 9 décembre 2026) : la dernière version, créée par
    erreur, se retire ; l'avant-dernière redevient la dernière et se modifie. Une version
    figée ne se retire pas."""
    await _example(space)
    await _version(space, "1.1")
    _refused(await space.client.delete(_url(space, "/versions/1.0")),
             409, "contract_version_frozen")  # fmt: skip
    removed = _ok(await space.client.delete(_url(space, "/versions/1.1")))
    assert [v["name"] for v in removed["versions"]] == ["1.0"]
    assert (await space.client.get(_url(space, "/versions/1.1/specification"))).status_code == 404
    assert (await _spec(space, "1.0"))["frozen"] is False
    _ok(await _put(space, "/parties/partie-c", {"name": "C", "create": True}))


# --- Colonne qui commande et règles par valeur (ticket ec7c80e2) -----------------------------


_CODES: dict[str, Any] = {"name": "Codes", "values": [{"value": c} for c in ("C1", "C2", "C3")]}
_TYPES: dict[str, Any] = {
    "name": "Type de ligne",
    "values": [{"value": f"TYPE_{n}"} for n in range(1, 5)],
}


async def _with_rules_example(space: ApiSpace) -> None:
    """`FICHIER_B` de l'exemple du ticket : 6 colonnes, `TypeLigne` et `Code` avec leur liste,
    `Attributs` à paires `CLE=VALEUR` (clés `CLE_A`, `CLE_B`, `CLE_C`)."""
    await _example(space)
    _ok(await _put(space, "/listes/type-ligne", {**_TYPES, "create": True}))
    _ok(await _put(space, "/listes/codes", {**_CODES, "create": True}))
    pairs = {
        "separator": "|",
        "pair": "=",
        "keys": [{"key": k} for k in ("CLE_A", "CLE_B", "CLE_C")],
    }
    columns: list[dict[str, Any]] = [
        {"name": "Identifiant", "obligation": "obligatoire"},
        {"name": "TypeLigne", "obligation": "obligatoire", "list_key": "type-ligne"},
        {"name": "Code", "list_key": "codes"},
        {"name": "Horodatage", "type": "date-heure"},
        {"name": "Attributs", "multiple": pairs},
        {"name": "Commentaire"},
    ]
    _ok(await _add_columns(space, columns))


def _file_b(body: dict[str, Any]) -> dict[str, Any]:
    spec = body.get("specification", body)["spec"]
    found: dict[str, Any] = next(f for f in spec["files"] if f["key"] == "fichier-b")
    return found


async def _control(space: ApiSpace, column: str, version: str = "1.0") -> Response:
    return await _put(space, "/fichiers/fichier-b/commande", {"column": column}, version)


async def _rule(space: ApiSpace, body: dict[str, Any], version: str = "1.0") -> Response:
    return await _put(space, "/fichiers/fichier-b/regles", body, version)


_TYPE_2 = {
    "value": "TYPE_2",
    "emitter": "partie-a",
    "cells": [
        {"column": "Code", "obligation": "vide"},
        {"column": "Attributs", "obligation": "facultative", "keys": ["CLE_A", "CLE_B"]},
        {"column": "Commentaire", "obligation": "facultative"},
    ],
}


def _cells(file_b: dict[str, Any], value: str) -> dict[str, dict[str, Any]]:
    rule = next(r for r in file_b["rules"] if r["value"] == value)
    return {c["column"]: c for c in rule["cells"]}


async def test_regles_par_valeur_reglees_relues_copiees(space: ApiSpace) -> None:
    """Critères 1 à 4 : la colonne qui commande, deux valeurs réglées, une copie
    indépendante ensuite."""
    await _with_rules_example(space)
    assert _file_b(_ok(await _control(space, "TypeLigne")))["controlled_by"] == "TypeLigne"
    _ok(await _rule(space, _TYPE_2))
    type_4 = {
        "value": "TYPE_4",
        "emitter": "partie-b",
        "cells": [
            {"column": "Code", "obligation": "obligatoire", "values": ["C1", "C2", "C1"]},
            {"column": "Attributs", "obligation": "vide"},
            # Une case sans rien de réglé n'est pas gardée.
            {"column": "Horodatage"},
        ],
    }
    _ok(await _rule(space, type_4))
    file_b = _file_b(await _spec(space))
    assert [(r["value"], r["emitter"]) for r in file_b["rules"]] == [
        ("TYPE_2", "partie-a"),
        ("TYPE_4", "partie-b"),
    ]
    assert _cells(file_b, "TYPE_2")["Attributs"]["keys"] == ["CLE_A", "CLE_B"]
    four = _cells(file_b, "TYPE_4")
    assert set(four) == {"Code", "Attributs"}
    assert (four["Code"]["obligation"], four["Code"]["values"]) == ("obligatoire", ["C1", "C2"])

    # Copier TYPE_2 vers TYPE_3 (et vers lui-même, ignoré), puis changer TYPE_3 seul.
    copy = _url(space, "/versions/1.0/fichiers/fichier-b/regles/copier")
    _ok(await space.client.post(copy, json={"source": "TYPE_2", "targets": ["TYPE_3", "TYPE_2"]}))
    three = next(r for r in _file_b(await _spec(space))["rules"] if r["value"] == "TYPE_3")
    assert three["cells"] == next(r for r in file_b["rules"] if r["value"] == "TYPE_2")["cells"]
    assert three["emitter"] == ""
    changed = {**three, "cells": [{"column": "Code", "obligation": "obligatoire"}]}
    _ok(await _rule(space, changed))
    after = _file_b(await _spec(space))
    assert _cells(after, "TYPE_2") == _cells(file_b, "TYPE_2")
    assert _cells(after, "TYPE_3") == {
        "Code": {
            "column": "Code",
            "obligation": "obligatoire",
            "values": [],
            "keys": [],
            "note": "",
        }
    }


async def test_les_regles_suivent_la_liste_et_la_colonne_qui_commande(space: ApiSpace) -> None:
    """Critères 5 à 7 : une valeur ajoutée n'a pas de règle ; une valeur retirée de la liste
    perd ses règles ; retirer la colonne qui commande supprime toutes les règles."""
    await _with_rules_example(space)
    _ok(await _control(space, "TypeLigne"))
    _ok(await _rule(space, _TYPE_2))
    more = {**_TYPES, "values": [*_TYPES["values"], {"value": "TYPE_5"}]}
    file_b = _file_b(_ok(await _put(space, "/listes/type-ligne", more)))
    assert [r["value"] for r in file_b["rules"]] == ["TYPE_2"]
    fewer = {**_TYPES, "values": [v for v in _TYPES["values"] if v["value"] != "TYPE_2"]}
    assert _file_b(_ok(await _put(space, "/listes/type-ligne", fewer)))["rules"] == []
    _ok(await _rule(space, {**_TYPE_2, "value": "TYPE_3"}))
    removed = _file_b(_ok(await _control(space, "")))
    assert (removed["controlled_by"], removed["rules"]) == ("", [])
    # Effacer les règles d'une valeur la ramène aux défauts.
    _ok(await _control(space, "TypeLigne"))
    _ok(await _rule(space, {**_TYPE_2, "value": "TYPE_3"}))
    drop = _url(space, "/versions/1.0/fichiers/fichier-b/regles")
    assert _file_b(_ok(await space.client.delete(drop, params={"valeur": "TYPE_3"})))["rules"] == []
    _refused(await space.client.delete(drop, params={"valeur": "TYPE_3"}),
             404, "contract_files_item_not_found")  # fmt: skip


def _list_of(values: list[str], base: dict[str, Any], renames: dict[str, str]) -> dict[str, Any]:
    return {
        **base,
        "values": [{"value": v} for v in values],
        "renames": [{"old": o, "new": n} for o, n in renames.items()],
    }


async def test_renommer_une_valeur_de_liste_garde_ses_regles(space: ApiSpace) -> None:
    """Ticket a7bf1580, critères 1 à 4 : la règle d'une valeur renommée et ses valeurs
    permises suivent le nouveau nom, à la même place ; un échange de noms aussi ; un retrait
    dans la même écriture garde son effet."""
    await _with_rules_example(space)
    _ok(await _control(space, "TypeLigne"))
    _ok(await _rule(space, _TYPE_2))
    type_4 = {"value": "TYPE_4", "cells": [{"column": "Code", "values": ["C1", "C2"]}]}
    _ok(await _rule(space, type_4))
    before = _file_b(await _spec(space))
    types = ["TYPE_1", "TYPE_20", "TYPE_3", "TYPE_4"]
    renamed = _file_b(
        _ok(await _put(space, "/listes/type-ligne", _list_of(types, _TYPES, {"TYPE_2": "TYPE_20"})))
    )
    assert renamed["rules"][0] == {**before["rules"][0], "value": "TYPE_20"}
    codes = _file_b(
        _ok(
            await _put(space, "/listes/codes", _list_of(["C10", "C2", "C3"], _CODES, {"C1": "C10"}))
        )
    )
    assert _cells(codes, "TYPE_4")["Code"]["values"] == ["C10", "C2"]
    swapped = _list_of(
        ["TYPE_3", "TYPE_20", "TYPE_1", "TYPE_4"], _TYPES, {"TYPE_1": "TYPE_3", "TYPE_3": "TYPE_1"}
    )
    _ok(await _rule(space, {"value": "TYPE_1", "emitter": "partie-b"}))
    file_b = _file_b(_ok(await _put(space, "/listes/type-ligne", swapped)))
    assert {r["value"]: r["emitter"] for r in file_b["rules"]} == {
        "TYPE_20": "partie-a",
        "TYPE_4": "",
        "TYPE_3": "partie-b",
    }
    # Renommer TYPE_20 et retirer TYPE_4 dans la même écriture.
    mixed = _list_of(["TYPE_3", "TYPE_2", "TYPE_1"], _TYPES, {"TYPE_20": "TYPE_2"})
    file_b = _file_b(_ok(await _put(space, "/listes/type-ligne", mixed)))
    assert sorted(r["value"] for r in file_b["rules"]) == ["TYPE_2", "TYPE_3"]


async def test_renommage_refuse_rien_n_est_ecrit(space: ApiSpace) -> None:
    """Ticket a7bf1580, critères 5 et 6 : vers un nom déjà pris (doublon), depuis un nom
    absent de la liste actuelle, vers un nom absent de la liste écrite, ou deux fois le
    même ancien nom."""
    await _with_rules_example(space)
    _ok(await _control(space, "TypeLigne"))
    _ok(await _rule(space, _TYPE_2))
    before = await _spec(space)
    url = "/listes/type-ligne"
    taken = _list_of(["TYPE_1", "TYPE_3", "TYPE_3", "TYPE_4"], _TYPES, {"TYPE_2": "TYPE_3"})
    _refused(await _put(space, url, taken), 422, "contract_files_duplicate")
    unknown = _list_of(["TYPE_1", "TYPE_2", "TYPE_3", "TYPE_9"], _TYPES, {"TYPE_8": "TYPE_9"})
    _refused(await _put(space, url, unknown), 422, "contract_files_rename_invalid")
    absent = _list_of(["TYPE_1", "TYPE_3", "TYPE_4"], _TYPES, {"TYPE_2": "TYPE_20"})
    _refused(await _put(space, url, absent), 422, "contract_files_rename_invalid")
    twice = _list_of(["TYPE_1", "TYPE_20", "TYPE_21", "TYPE_3", "TYPE_4"], _TYPES, {})
    twice["renames"] = [{"old": "TYPE_2", "new": "TYPE_20"}, {"old": "TYPE_2", "new": "TYPE_21"}]
    _refused(await _put(space, url, twice), 422, "contract_files_rename_invalid")
    assert await _spec(space) == before


async def test_regles_refusees_rien_n_est_ecrit(space: ApiSpace) -> None:
    """Critère 9 et contrôles : une valeur hors de la liste de sa colonne, une clé hors du
    catalogue, une valeur qui n'est pas dans la liste de la colonne qui commande, une
    colonne qui commande sans liste."""
    await _with_rules_example(space)
    _ok(await _control(space, "TypeLigne"))
    before = await _spec(space)
    code = {"column": "Code", "values": ["C9"]}
    _refused(await _rule(space, {"value": "TYPE_1", "cells": [code]}),
             422, "contract_files_value_not_allowed")  # fmt: skip
    keys = {"column": "Attributs", "keys": ["CLE_Z"]}
    _refused(await _rule(space, {"value": "TYPE_1", "cells": [keys]}),
             422, "contract_files_key_not_allowed")  # fmt: skip
    _refused(await _rule(space, {"value": "TYPE_9"}), 422, "contract_files_rule_value_unknown")
    _refused(await _rule(space, {"value": "TYPE_1", "emitter": "partie-z"}),
             422, "contract_files_party_unknown")  # fmt: skip
    _refused(await _control(space, "Commentaire"), 422, "contract_files_control_column_no_list")
    _refused(await _control(space, "Absente"), 422, "contract_files_control_column_unknown")
    copy = _url(space, "/versions/1.0/fichiers/fichier-b/regles/copier")
    _refused(await space.client.post(copy, json={"source": "TYPE_1", "targets": ["TYPE_2"]}),
             404, "contract_files_item_not_found")  # fmt: skip
    assert await _spec(space) == before
    await _version(space, "1.1")
    _refused(await _rule(space, {"value": "TYPE_1"}), 409, "contract_version_frozen")


# --- Critères 7, 8, 9 : lecture seule, contrats d'API, brouillon ------------------------------


_MANIFEST = """cle: CTR-PUBLIE
nom: Publié
format: fichiers
versions:
- version: '1.0'
  contenu: fichiers/1.0.yaml
"""
_CONTENT = """parties:
- cle: partie-a
  nom: Partie A
fichiers:
- cle: fichier-a
  nom: FICHIER_A
  emetteurs:
  - partie-a
  forme:
    type: separateur
    separateur: ;
    encodage: utf-8
  colonnes:
  - nom: Identifiant
    type: texte
    obligation: obligatoire
"""


async def test_lecture_seule_sans_contrats_write(app: FastAPI, space: ApiSpace) -> None:
    forge_edit(
        space,
        {
            "contrats/tests.ctr-publie.contrat.yaml": _MANIFEST,
            "contrats/tests.ctr-publie.1.0.fichiers.yaml": _CONTENT,
        },
    )
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read"])
    base = f"{space.base}/contrats/CTR-PUBLIE"
    try:
        shown = _ok(await reader.get(f"{base}/versions/1.0/specification"))
        assert shown["spec"]["files"][0]["columns"][0]["name"] == "Identifiant"
        assert shown["problems"] == []
        for response in (
            await reader.post(f"{base}/versions", json={"name": "1.1"}),
            await reader.put(f"{base}/versions/1.0/note", json={"note": "N"}),
            await reader.put(f"{base}/versions/1.0/parties/partie-b", json={"name": "B"}),
            await reader.delete(f"{base}/versions/1.0/fichiers/fichier-a"),
            await reader.put(f"{base}/versions/1.0/fichiers/fichier-a/colonnes",
                             json={"column": {"name": "X"}}),
            await reader.post(f"{base}/versions/1.0/fichiers/fichier-a/colonnes/deplacer",
                              json={"column": "Identifiant", "position": 0}),
            await reader.post(f"{base}/versions/1.0/fichiers/fichier-a/colonnes/ajouter",
                              json={"columns": [{"name": "X"}]}),
            await reader.put(f"{base}/versions/1.0/fichiers/fichier-a/commande",
                             json={"column": ""}),
            await reader.put(f"{base}/versions/1.0/fichiers/fichier-a/regles",
                             json={"value": "X"}),
            await reader.delete(f"{base}/versions/1.0/fichiers/fichier-a/regles",
                                params={"valeur": "X"}),
            await reader.post(f"{base}/versions/1.0/fichiers/fichier-a/regles/copier",
                              json={"source": "X", "targets": ["Y"]}),
            await reader.put(f"{base}/versions/1.0/listes/codes", json={"name": "Codes"}),
        ):  # fmt: skip
            assert response.status_code == 403, response.text
    finally:
        await reader.aclose()


async def test_les_contrats_d_api_ne_changent_pas(space: ApiSpace) -> None:
    await _create(space, "CTR-API", "openapi")
    detail = _ok(await space.client.get(f"{space.base}/contrats/CTR-API"))
    assert (detail["versions_written"], detail["next_version"]) == (0, "v1")
    _refused(
        await space.client.post(f"{space.base}/contrats/CTR-API/versions", json={"name": "v1"}),
        422, "contract_files_format_required",
    )  # fmt: skip
    _refused(
        await space.client.get(f"{space.base}/contrats/CTR-API/versions/v1/specification"),
        422, "contract_files_format_required",
    )  # fmt: skip


async def test_les_ecritures_vont_dans_le_brouillon(space: ApiSpace) -> None:
    await _example(space)
    written = _ok(await _column(space, "Identifiant"))
    assert written["state"] == "created" and written["revision"]
    assert {
        "contrats/tests.ctr-test.contrat.yaml",
        "contrats/tests.ctr-test.1.0.fichiers.yaml",
    } <= await _draft_paths(space)
