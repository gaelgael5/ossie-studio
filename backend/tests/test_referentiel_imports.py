"""Onglet Imports côté serveur (ticket cda9c43a) : déclarer un import, déposer un
fichier d'exemple (CSV, JSON), aperçu et chemins détectés, essayer un template
JSLT (moteur urban-json repris de Miles), enregistrer le template ; aucune valeur
du référentiel n'est modifiée."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.imports.jslt_engine import function_registry
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import model_path, values_path
from ossie_studio.referentiels.values import dump_values
from ossie_studio.spaces.branch_service import KIND_CHILD, db_create_branch
from tests.space_fixture import ApiSpace, admin_workdir, forge_edit, make_api_space

MODEL: dict[str, Any] = {
    "title": "Dégressifs",
    "type": "object",
    "x-key": ["pays", "canal"],
    "required": ["pays", "canal"],
    "properties": {
        "pays": {"type": "string"},
        "canal": {"type": "string"},
        "reduction": {"type": "integer"},
    },
}
VALUES = [
    {"pays": "FR", "canal": "web", "reduction": 1},
    {"pays": "BE", "canal": "web", "reduction": 3},
]
CSV = "Pays;Canal;Reduction\nFR;web;2\nBE;web;3\nDE;magasin;x\nIT;web;5\n"
TEMPLATE = '{"pays": $.Pays, "canal": $.Canal, "reduction": $.Reduction#integer}\n'


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            model_path("degressifs"): dump_model(MODEL),
            values_path("degressifs"): dump_values(MODEL, VALUES),
        },
    )
    return api_space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/referentiels/degressifs/imports{rest}"


async def _csv_import(space: ApiSpace) -> None:
    created = await space.client.post(
        _url(space), json={"label": "Fournisseur", "slug": "fournisseur", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    uploaded = await space.client.put(
        _url(space, "/fournisseur/exemple"), files={"file": ("t.csv", CSV.encode(), "text/csv")}
    )
    assert uploaded.status_code == 200, uploaded.text
    reading = await space.client.put(
        _url(space, "/fournisseur/lecture"),
        json={"separator": ";", "encoding": "utf-8", "header": True},
    )
    assert reading.status_code == 200, reading.text


# --- Critère 1 : déclarer un import CSV -------------------------------------------------------


async def test_ajouter_un_import_csv(space: ApiSpace) -> None:
    created = await space.client.post(
        _url(space), json={"label": "Fournisseur", "slug": "fournisseur", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    assert created.json()["paths"] == [
        "referentiels/degressifs/imports/fournisseur.yaml",
        "referentiels/degressifs/imports/fournisseur.jslt",
        "referentiels/degressifs/imports/fournisseur.exemple.csv",
    ]
    listing = (await space.client.get(_url(space))).json()["imports"]
    assert [(i["slug"], i["label"], i["format"], i["last_import"]) for i in listing] == [
        ("fournisseur", "Fournisseur", "csv", None)
    ]
    taken = await space.client.post(
        _url(space), json={"label": "Autre", "slug": "fournisseur", "format": "json"}
    )
    assert taken.status_code == 409
    assert taken.json()["error"] == "import_slug_taken"


async def test_renommer_puis_supprimer(space: ApiSpace) -> None:
    await _csv_import(space)
    renamed = await space.client.patch(_url(space, "/fournisseur"), json={"label": "Globex Achats"})
    assert renamed.json()["label"] == "Globex Achats"
    assert renamed.json()["slug"] == "fournisseur"
    assert (await space.client.delete(_url(space, "/fournisseur"))).status_code == 204
    assert (await space.client.get(_url(space))).json()["imports"] == []
    missing = await space.client.get(_url(space, "/fournisseur"))
    assert missing.status_code == 404
    assert missing.json()["error"] == "import_not_found"


# --- Critère 2 : fichier d'exemple, aperçu, chemins, séparateur ----------------------------


async def test_exemple_csv_apercu_et_chemins(space: ApiSpace) -> None:
    await _csv_import(space)
    view = (await space.client.post(_url(space, "/fournisseur/apercu"))).json()
    assert view["columns"] == ["Pays", "Canal", "Reduction"]
    assert view["rows"][0] == {"Pays": "FR", "Canal": "web", "Reduction": "2"}
    assert view["count"] == 4
    assert [p["path"] for p in view["paths"]] == ["$.Pays", "$.Canal", "$.Reduction"]
    # Un autre séparateur, avant même de l'enregistrer : l'aperçu suit.
    comma = (
        await space.client.post(
            _url(space, "/fournisseur/apercu"),
            json={"separator": ",", "encoding": "utf-8", "header": True},
        )
    ).json()
    assert comma["columns"] == ["Pays;Canal;Reduction"]


async def test_csv_fins_de_ligne_cr_et_separateur_invalide(space: ApiSpace) -> None:
    """Ticket 42aaef3a : un CSV « Macintosh » (CR seuls) et un séparateur invalide
    répondaient 500 ; le premier se lit, le second est un refus nommé."""
    await _csv_import(space)
    mac = CSV.replace("\n", "\r").encode()
    uploaded = await space.client.put(
        _url(space, "/fournisseur/exemple"), files={"file": ("mac.csv", mac, "text/csv")}
    )
    assert uploaded.status_code == 200, uploaded.text
    view = await space.client.post(_url(space, "/fournisseur/apercu"))
    assert view.status_code == 200, view.text
    assert view.json()["columns"] == ["Pays", "Canal", "Reduction"] and view.json()["count"] == 4
    for separator in ("", "\\t", '"', "\n"):
        bad = await space.client.post(
            _url(space, "/fournisseur/apercu"),
            json={"separator": separator, "encoding": "utf-8", "header": True},
        )
        assert (bad.status_code, bad.json()["error"]) == (400, "example_separator"), separator
    # `PUT …/lecture` ne les enregistre plus ; un séparateur valide se pose toujours.
    for separator in ('"', "\n"):
        refused = await space.client.put(
            _url(space, "/fournisseur/lecture"),
            json={"separator": separator, "encoding": "utf-8", "header": True},
        )
        assert refused.status_code == 400, separator
    fixed = await space.client.put(
        _url(space, "/fournisseur/lecture"),
        json={"separator": ";", "encoding": "utf-8", "header": True},
    )
    assert fixed.status_code == 200, fixed.text


async def test_le_nom_d_origine_du_fichier_d_exemple(app: FastAPI, space: ApiSpace) -> None:
    """Bug 41550d7b : la page montre le nom du fichier déposé, pas son nom de rangement ;
    un nouveau dépôt le remplace, sans chemin ; « Nettoyer » l'oublie."""
    created = await space.client.post(
        _url(space), json={"label": "Fournisseur", "slug": "fournisseur", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    assert created.json()["example_name"] == "fournisseur.exemple.csv"

    async def deposit(name: str) -> dict[str, Any]:
        response = await space.client.put(
            _url(space, "/fournisseur/exemple"), files={"file": (name, CSV.encode(), "text/csv")}
        )
        assert response.status_code == 200, response.text
        detail: dict[str, Any] = (await space.client.get(_url(space, "/fournisseur"))).json()
        return detail

    async def declaration() -> str:
        workdir = await admin_workdir(app, space)
        text: str = await workdir.read_branch(
            uuid.UUID(space.space_id),
            "work/principale",
            space.url,
            "x",
            None,
            lambda root: (root / "referentiels/degressifs/imports/fournisseur.yaml").read_text(),
        )
        return text

    assert (await deposit("clients-2026.csv"))["example_name"] == "clients-2026.csv"
    assert "example_file: clients-2026.csv" in await declaration()
    assert (await deposit("C:\\dossier\\autre.csv"))["example_name"] == "autre.csv"
    # Le fichier reste rangé sous son nom fixe.
    paths = (await space.client.get(_url(space, "/fournisseur"))).json()["paths"]
    assert "referentiels/degressifs/imports/fournisseur.exemple.csv" in paths
    renamed = await space.client.patch(_url(space, "/fournisseur"), json={"label": "Globex Achats"})
    assert renamed.json()["example_name"] == "autre.csv"
    cleared = await space.client.delete(_url(space, "/fournisseur/exemple"))
    assert cleared.status_code == 200, cleared.text
    detail = (await space.client.get(_url(space, "/fournisseur"))).json()
    assert (detail["example_name"], detail["example_size"]) == ("fournisseur.exemple.csv", 0)
    assert "example_file" not in await declaration()


async def test_apercu_filtre_texte_colonne_et_numeros(space: ApiSpace) -> None:
    """Ticket 32e41ab7 : le filtre court sur tout le fichier ; numéros réels."""
    await _csv_import(space)
    url = _url(space, "/fournisseur/apercu")

    async def view(**params: str) -> dict[str, object]:
        return dict((await space.client.post(url, params=params)).json())

    found = await view(q="MAGASIN")
    assert found["rows"] == [{"Pays": "DE", "Canal": "magasin", "Reduction": "x"}]
    assert (found["numbers"], found["matched"], found["count"]) == ([3], 1, 4)
    in_column = await view(q="web", colonne="Pays")
    assert in_column["rows"] == [] and in_column["matched"] == 0
    assert (await view(lignes="3"))["numbers"] == [3, 4]
    assert (await view(lignes="2-3"))["numbers"] == [2, 3]
    assert (await view(lignes="1, 4"))["numbers"] == [1, 4]
    assert (await view(lignes="2-4", q="web"))["numbers"] == [2, 4]
    assert (await view(lignes="99"))["rows"] == []
    plain = await view()
    assert plain["numbers"] == [1, 2, 3, 4] and plain["matched"] == 4
    bad = await space.client.post(url, params={"lignes": "5-2"})
    assert bad.status_code == 400
    assert bad.json()["error"] == "import_lines_invalid"


def test_filtre_de_lignes_et_accents() -> None:
    from ossie_studio.imports.engine import Example, Record, line_filter, preview

    keep = line_filter("3, 7, 10-12")
    assert keep is not None
    assert [n for n in range(1, 14) if keep(n)] == [3, 7, 10, 11, 12]
    assert line_filter("") is None
    for bad in ("abc", "5-2", "0"):
        try:
            line_filter(bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    example = Example([Record({"nom": "École"}, "l1"), Record({"nom": "x", "tags": ["ÉTÉ"]}, "l2")])
    assert preview(example, "ecole")["numbers"] == [1]
    assert preview(example, "ete")["numbers"] == [2]
    many = Example([Record({"n": i}, f"l{i}") for i in range(1, 51)])
    far = preview(many, lines="45")
    assert far["numbers"] == [45, 46, 47, 48, 49, 50]
    assert len(preview(many)["rows"]) == 20 and preview(many)["matched"] == 50


async def test_depot_detecte_encodage_et_separateur_cp1252(space: ApiSpace) -> None:
    """Ticket 123631e5 : fichier Excel de Gael (cp1252, « ; », espace insécable) ;
    sans détection, l'import restait en utf-8 / « , » et rien ne se lisait."""
    await space.client.post(
        _url(space), json={"label": "Suppliers", "slug": "suppliers", "format": "csv"}
    )
    raw = "_id;Label\r\nAcme\xa0 Logistics;Acme\xa0 Logistics\r\nGlobex;Globex\r\n".encode("cp1252")
    detail = (
        await space.client.put(
            _url(space, "/suppliers/exemple"), files={"file": ("c.csv", raw, "text/csv")}
        )
    ).json()
    assert (detail["encoding"], detail["separator"]) == ("cp1252", ";")
    view = (await space.client.post(_url(space, "/suppliers/apercu"))).json()
    assert [p["path"] for p in view["paths"]] == ["$._id", "$.Label"]
    assert view["rows"][0]["Label"] == "Acme\xa0 Logistics"


async def test_depot_utf8_bom_virgule_sans_bom_dans_la_colonne(space: ApiSpace) -> None:
    await space.client.post(_url(space), json={"label": "B", "slug": "bom", "format": "csv"})
    raw = "\ufeffcode,nom\nINIT,Initech Freight\n".encode()
    detail = (
        await space.client.put(
            _url(space, "/bom/exemple"), files={"file": ("b.csv", raw, "text/csv")}
        )
    ).json()
    assert (detail["encoding"], detail["separator"]) == ("utf-8", ",")
    view = (await space.client.post(_url(space, "/bom/apercu"))).json()
    assert view["columns"] == ["code", "nom"]


async def test_depot_une_colonne_garde_le_separateur(space: ApiSpace) -> None:
    await _csv_import(space)
    detail = (
        await space.client.put(
            _url(space, "/fournisseur/exemple"),
            files={"file": ("u.csv", b"code\nINIT\nGLOBEX\n", "text/csv")},
        )
    ).json()
    assert (detail["encoding"], detail["separator"]) == ("utf-8", ";")


async def test_depot_json_ne_touche_pas_la_lecture(space: ApiSpace) -> None:
    created = await space.client.post(
        _url(space), json={"label": "J", "slug": "j", "format": "json"}
    )
    before = created.json()
    detail = (
        await space.client.put(
            _url(space, "/j/exemple"), files={"file": ("j.json", b'[{"a";1}]', "application/json")}
        )
    ).json()
    assert (detail["encoding"], detail["separator"]) == (before["encoding"], before["separator"])


# --- Critères 3 et 4 : essayer le template, erreurs rattachées à la ligne -------------------


async def test_essai_du_template_compte_et_liste_les_differences(space: ApiSpace) -> None:
    await _csv_import(space)
    result = (
        await space.client.post(_url(space, "/fournisseur/essai"), json={"template": TEMPLATE})
    ).json()
    assert (result["lines"], result["new"], result["modified"], result["unchanged"]) == (4, 1, 1, 1)
    assert result["errors"] == 1
    [error] = result["error_details"]
    assert error["where"] == "ligne 4"
    assert (error["code"], error["path"], error["expected"]) == (
        "template_conversion",
        "$.Reduction",
        "integer",
    )
    kinds = {(d["key"], d["kind"]) for d in result["differences"]}
    assert kinds == {("FR+web", "modified"), ("IT+web", "new")}
    modified = next(d for d in result["differences"] if d["kind"] == "modified")
    assert modified["changes"] == [{"property": "reduction", "before": 1, "after": 2}]
    assert modified["where"] == "ligne 2"


async def test_valeur_produite_invalide_rattachee_a_sa_ligne(space: ApiSpace) -> None:
    await _csv_import(space)
    no_canal = '{"pays": $.Pays, "reduction": $.Reduction#integer}\n'
    result = (
        await space.client.post(_url(space, "/fournisseur/essai"), json={"template": no_canal})
    ).json()
    wheres = {(e["where"], e["code"], e["field"]) for e in result["error_details"]}
    assert ("ligne 2", "values_invalid", "$.canal") in wheres
    first = next(e for e in result["error_details"] if e["where"] == "ligne 2")
    assert first["message"].endswith("canal est obligatoire.")


# --- Critère 5 : template faux, ligne surlignée ------------------------------------------------


async def test_template_syntaxiquement_faux(space: ApiSpace) -> None:
    await _csv_import(space)
    broken = '{\n  "pays": $.Pays,\n  "canal" $.Canal\n}\n'
    result = (
        await space.client.post(_url(space, "/fournisseur/essai"), json={"template": broken})
    ).json()
    assert result["ok"] is False
    [problem] = result["template_problems"]
    assert problem["code"] == "template_syntax"
    assert problem["line"] == 3
    assert problem["message"]


# --- Critère 6 : enregistrer le template, aucune valeur modifiée ------------------------------


async def test_enregistrer_le_template_sans_toucher_aux_valeurs(space: ApiSpace) -> None:
    await _csv_import(space)
    saved = await space.client.put(
        _url(space, "/fournisseur/template"), json={"template": TEMPLATE}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["template_problems"] == []
    assert (await space.client.get(_url(space, "/fournisseur"))).json()["template"] == TEMPLATE
    values = (await space.client.get(f"{space.base}/referentiels/degressifs/valeurs")).json()
    assert values["count"] == 2


# --- Critère 7 : la même chose en JSON ---------------------------------------------------------


async def test_import_json(space: ApiSpace) -> None:
    created = await space.client.post(
        _url(space), json={"label": "API", "slug": "api", "format": "json"}
    )
    assert created.status_code == 201
    data = [
        {"code": {"pays": "FR", "canal": "web"}, "taux": 2},
        {"code": {"pays": "ES", "canal": "web"}, "taux": 4},
    ]
    await space.client.put(
        _url(space, "/api/exemple"),
        files={"file": ("a.json", json.dumps(data).encode(), "application/json")},
    )
    view = (await space.client.post(_url(space, "/api/apercu"))).json()
    assert {"$.code", "$.code.pays", "$.code.canal", "$.taux"} <= {p["path"] for p in view["paths"]}
    template = '{"pays": $.code.pays, "canal": $.code.canal, "reduction": $.taux}\n'
    result = (
        await space.client.post(_url(space, "/api/essai"), json={"template": template})
    ).json()
    assert (result["new"], result["modified"], result["errors"]) == (1, 1, 0)
    changed = [d for d in result["differences"] if d["kind"] in ("new", "modified")]
    assert {d["where"] for d in changed} == {"élément [0]", "élément [1]"}
    # BE, absent du fichier, reste (stratégie « On garde », ticket 6d36073b).
    assert [(d["key"], d["reason"]) for d in result["differences"] if d["kind"] == "kept"] == [
        ("BE+web", "strategy_keep")
    ]


# --- Critères 8 et 9 : lecture seule, droits, éditeur servi ------------------------------------


async def test_racine_en_lecture_seule(app: FastAPI, space: ApiSpace) -> None:
    async with app.state.pool.acquire() as conn:
        root = await db_create_branch(
            conn, uuid.UUID(space.space_id), "main", "main", KIND_CHILD, git_ref="main"
        )
    url = f"/api/spaces/{space.space_id}/branches/{root.id}/referentiels/degressifs/imports"
    # Bug e7deb2b9 : plus de refus « branche racine » (brouillon de la personne).
    answer = await space.client.post(url, json={"label": "X", "slug": "x", "format": "csv"})
    assert answer.json().get("error") != "branch_root_readonly", answer.text


async def test_editeur_et_catalogue_servis_par_l_application(space: ApiSpace) -> None:
    script = await space.client.get("/api/jslt-editor/jslt-editor.js")
    assert script.status_code == 200
    catalog = (await space.client.get("/api/jslt-functions")).json()
    assert len(catalog["functions"]) > 10
    # Exactement ce qu'accepte le moteur des imports : ni plugin ni fonction écartée.
    names = {f["name"] for f in catalog["functions"]}
    assert names == set(function_registry().names()) and "today" not in names


async def test_ajouter_une_colonne_au_modele_du_referentiel(space: ApiSpace) -> None:
    """Ticket 221d832b, critère 1 : `Réduction (pct)` absent du modèle → ajouté,
    typé entier d'après les valeurs."""
    base = f"{space.base}/referentiels/degressifs/imports"
    created = await space.client.post(
        base, json={"label": "C", "slug": "colonnes", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    await space.client.put(
        f"{base}/colonnes/exemple",
        files={
            "file": (
                "c.csv",
                "Pays;Canal;Réduction (pct)\nFR;web;3\nBE;mobile;5\n".encode(),
                "text/csv",
            )
        },
    )
    preview = (await space.client.post(f"{base}/colonnes/apercu")).json()
    rows = {r["column"]: r["property"] for r in preview["comparison"]}
    assert rows["Pays"] == "pays" and rows["Réduction (pct)"] is None
    added = await space.client.post(
        f"{base}/colonnes/proprietes", json={"column": "Réduction (pct)"}
    )
    assert added.status_code == 200, added.text
    assert (added.json()["property"], added.json()["type"]) == ("reduction_pct", "integer")


async def test_nom_selon_la_regle_unique_et_propriete_nommee_a_l_ancienne(
    space: ApiSpace,
) -> None:
    """Bug e5f34151 (Gael, 6 décembre 2026) : la propriété ajoutée depuis une colonne
    porte le nom de la règle unique (`coeur_de_metier`) ; une propriété créée avant
    sous l'ancien nom (`main_d_uvre`) reste rapprochée de sa colonne et n'est pas
    renommée."""
    legacy = {**MODEL, "properties": {**MODEL["properties"], "main_d_uvre": {"type": "string"}}}
    forge_edit(
        space,
        {
            model_path("degressifs"): dump_model(legacy),
            values_path("degressifs"): dump_values(legacy, VALUES),
        },
    )
    base = f"{space.base}/referentiels/degressifs/imports"
    body = {"label": "OE", "slug": "oe", "format": "csv"}
    assert (await space.client.post(base, json=body)).status_code == 201
    csv = "Pays;Canal;Main d'œuvre;Cœur de métier\nFR;web;2 h;oui\n"
    await space.client.put(
        f"{base}/oe/exemple", files={"file": ("c.csv", csv.encode(), "text/csv")}
    )
    preview = (await space.client.post(f"{base}/oe/apercu")).json()
    assert [(r["column"], r["property"], r["proposed"]) for r in preview["comparison"]] == [
        ("Pays", "pays", "pays"),
        ("Canal", "canal", "canal"),
        ("Main d'œuvre", "main_d_uvre", "main_d_oeuvre"),
        ("Cœur de métier", None, "coeur_de_metier"),
    ]
    added = await space.client.post(f"{base}/oe/proprietes", json={"column": "Cœur de métier"})
    assert added.status_code == 200, added.text
    assert (added.json()["property"], added.json()["type"]) == ("coeur_de_metier", "string")
    again = (await space.client.post(f"{base}/oe/apercu")).json()
    assert again["properties"] == ["pays", "canal", "reduction", "main_d_uvre", "coeur_de_metier"]
    assert {r["column"]: r["property"] for r in again["comparison"]} == {
        "Pays": "pays",
        "Canal": "canal",
        "Main d'œuvre": "main_d_uvre",
        "Cœur de métier": "coeur_de_metier",
    }
    resolved = (await space.client.post(f"{base}/oe/resoudre")).json()["template"]
    assert '"main_d_uvre": $["Main d\'œuvre"]' in resolved
    assert '"coeur_de_metier": $["Cœur de métier"]' in resolved


async def test_resoudre_le_template_du_referentiel(space: ApiSpace) -> None:
    """Ticket 0598c41b, critère 1 : le modèle `degressifs` et le CSV `Pays;Canal;Reduction`."""
    base = f"{space.base}/referentiels/degressifs/imports"
    body = {"label": "R", "slug": "resolu", "format": "csv"}
    assert (await space.client.post(base, json=body)).status_code == 201
    await space.client.put(
        f"{base}/resolu/exemple", files={"file": ("c.csv", CSV.encode(), "text/csv")}
    )
    resolved = await space.client.post(f"{base}/resolu/resoudre")
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["template"] == (
        '{\n  "pays": $.Pays,\n  "canal": $.Canal,\n  "reduction": $.Reduction#integer\n}\n'
    )


async def test_choisir_la_propriete_d_une_colonne(space: ApiSpace) -> None:
    """Ticket 47716786 : le choix est gardé dans l'import et repris par « Résoudre le
    template » ; refus nommés pour une propriété inconnue ou déjà prise."""
    base = f"{space.base}/referentiels/degressifs/imports"
    body = {"label": "M", "slug": "mapping", "format": "csv"}
    assert (await space.client.post(base, json=body)).status_code == 201
    csv = "Pays;Circuit;Durée\nFR;web;2\n"
    await space.client.put(
        f"{base}/mapping/exemple", files={"file": ("c.csv", csv.encode(), "text/csv")}
    )
    url = f"{base}/mapping/correspondances"
    choice = {"Circuit": "canal", "Durée": "reduction", "Pays": ""}
    r = await space.client.put(url, json={"mapping": choice})
    assert r.status_code == 200, r.text
    preview = (await space.client.post(f"{base}/mapping/apercu")).json()
    assert {r["column"]: r["property"] for r in preview["comparison"]} == {
        "Pays": None,
        "Circuit": "canal",
        "Durée": "reduction",
    }
    assert preview["properties"] == ["pays", "canal", "reduction"]
    resolved = (await space.client.post(f"{base}/mapping/resoudre")).json()["template"]
    assert resolved == (
        '{\n  "pays": null,\n  "canal": $.Circuit,\n  "reduction": $["Durée"]#integer\n}\n'
    )
    unknown = await space.client.put(url, json={"mapping": {"Pays": "absente"}})
    assert (unknown.status_code, unknown.json()["error"]) == (400, "import_mapping_unknown")
    taken = await space.client.put(url, json={"mapping": {"Pays": "canal"}})
    assert (taken.status_code, taken.json()["error"]) == (409, "import_mapping_duplicate")
    # Revenir à la correspondance par nom : le choix n'est plus gardé.
    back = await space.client.put(url, json={"mapping": {"Pays": "pays"}})
    assert back.status_code == 200
    again = (await space.client.post(f"{base}/mapping/apercu")).json()["comparison"]
    assert [r["chosen"] for r in again] == [False, True, True]
    # Une colonne ignorée puis ajoutée au modèle va à sa nouvelle propriété.
    await space.client.put(url, json={"mapping": {"Circuit": ""}})
    added = await space.client.post(f"{base}/mapping/proprietes", json={"column": "Circuit"})
    assert added.status_code == 200, added.text
    last = (await space.client.post(f"{base}/mapping/apercu")).json()["comparison"]
    assert {r["column"]: r["property"] for r in last}["Circuit"] == "circuit"
    # Échanger deux propriétés en un seul envoi.
    swap = await space.client.put(url, json={"mapping": {"Circuit": "reduction", "Durée": "canal"}})
    assert swap.status_code == 200, swap.text


async def test_propriete_renommee_au_modele_les_imports_declares_suivent(space: ApiSpace) -> None:
    """Ticket fdc18553 (Gael, 11/12/2026, point 3) : comme ceux d'un type de la
    cartographie, les imports du référentiel suivent un renommage du modèle : la colonne
    choisie pour l'ancienne propriété va à la nouvelle, et la clé du template JSLT suit."""
    base = f"{space.base}/referentiels/degressifs/imports"
    body = {"label": "M", "slug": "mapping", "format": "csv"}
    assert (await space.client.post(base, json=body)).status_code == 201
    csv = "Pays;Circuit;Temps\nFR;web;2\n"
    await space.client.put(
        f"{base}/mapping/exemple", files={"file": ("c.csv", csv.encode(), "text/csv")}
    )
    chosen = await space.client.put(
        f"{base}/mapping/correspondances",
        json={"mapping": {"Circuit": "canal", "Temps": "reduction"}},
    )
    assert chosen.status_code == 200, chosen.text
    template = '{"pays": $.Pays, "canal": $.Circuit, "reduction": $.Temps#integer}\n'
    saved = await space.client.put(f"{base}/mapping/template", json={"template": template})
    assert saved.status_code == 200, saved.text
    properties = {**MODEL["properties"]}
    properties["duree"] = properties.pop("reduction")  # même position, même définition
    renamed = await space.client.put(
        f"{space.base}/referentiels/degressifs/modele",
        json={"model": {**MODEL, "properties": properties}},
    )
    assert renamed.status_code == 200, renamed.text
    preview = (await space.client.post(f"{base}/mapping/apercu")).json()
    assert {r["column"]: r["property"] for r in preview["comparison"]} == {
        "Pays": "pays",
        "Circuit": "canal",
        "Temps": "duree",
    }
    detail = (await space.client.get(f"{base}/mapping")).json()
    assert detail["template"] == '{"pays": $.Pays, "canal": $.Circuit, "duree": $.Temps#integer}\n'
    # Les valeurs, elles, suivaient déjà (ticket a5d937cd).
    values = (await space.client.get(f"{space.base}/referentiels/degressifs/valeurs")).json()
    assert sorted(v["duree"] for v in values["values"]) == [1, 3]
