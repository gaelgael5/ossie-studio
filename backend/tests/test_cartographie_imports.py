"""Imports d'un type de cartographie (ticket 49952be0) : une ligne = un objet du
type, comparaison par la clé, fusion seulement, validation par le service de la
cartographie, import partiel, journal ; même module que les référentiels."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

TYPES = {
    "application": (
        "Application",
        "ApplicationComponent",
        "properties:\n  criticite:\n    type: string\n    enum: [haute, basse]\n",
    ),
    "processus": ("Processus", "BusinessProcess", ""),
    "document": ("Document", "BusinessObject", ""),
    "acces": ("Accès", "Access", ""),
    "composition": ("Composition", "Composition", ""),
}
PASSWORD = "motdepasse-solide"
APP_TEMPLATE = '{"cle": $.cle, "nom": $.nom, "proprietes": {"criticite": $.criticite}}'
REL_TEMPLATE = '{"cle": $.cle, "nom": $.nom, "source": $.source, "cible": $.cible}'


def _apps(count: int = 10, rename: dict[int, str] | None = None) -> bytes:
    lines = ["cle;nom;criticite"]
    for i in range(1, count + 1):
        name = (rename or {}).get(i, f"Application {i}")
        lines.append(f"APP-{i:02d};{name};haute")
    return ("\n".join(lines) + "\n").encode()


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    files: dict[str, str | None] = {
        f"cartographie/types/{slug}.schema.yaml": (
            f"title: {title}\nx-archimate: {arch}\ntype: object\n{extra}"
        )
        for slug, (title, arch, extra) in TYPES.items()
    }
    for key, ctype in (("APP-OLD", "application"), ("PRC-X", "processus"), ("DOC-Y", "document")):
        files[f"cartographie/objets/{ctype}/{key.lower()}.yaml"] = (
            f"cle: {key}\ntype: {ctype}\nnom: {key}\n"
        )
    forge_edit(space, files)
    return space


def _url(space: ApiSpace, type_slug: str, rest: str = "") -> str:
    return f"{space.base}/cartographie/types/{type_slug}/imports{rest}"


async def _declare(space: ApiSpace, type_slug: str, template: str) -> None:
    created = await space.client.post(
        _url(space, type_slug), json={"label": "Fichier", "slug": "fichier", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    assert created.json()["paths"][0] == f"cartographie/imports/{type_slug}/fichier.yaml"
    await space.client.put(
        _url(space, type_slug, "/fichier/lecture"),
        json={"separator": ";", "encoding": "utf-8", "header": True},
    )
    saved = await space.client.put(
        _url(space, type_slug, "/fichier/template"), json={"template": template}
    )
    assert saved.json()["template_problems"] == []


async def _import(space: ApiSpace, type_slug: str, content: bytes, mode: str = "merge") -> Any:
    return await space.client.post(
        _url(space, type_slug, "/fichier/import"),
        data={"mode": mode},
        files={"file": ("f.csv", content, "text/csv")},
    )


async def _object(space: ApiSpace, ref: str) -> dict[str, Any] | None:
    """La fiche d'un objet, désigné par `type/CLÉ` (ticket 421832ee)."""
    answer = await space.client.get(f"{space.base}/cartographie/objets/{ref}")
    return answer.json() if answer.status_code == 200 else None


async def test_importer_dix_applications_puis_reimporter(space: ApiSpace) -> None:
    """Critères 1, 2, 3 et 6."""
    await _declare(space, "application", APP_TEMPLATE)
    first = await _import(space, "application", _apps())
    assert first.status_code == 200, first.text
    body = first.json()
    assert (body["new"], body["modified"], body["unchanged"]) == (10, 0, 0)
    assert body["revision"].startswith("draft:") and body["last_import"]
    app_03 = await _object(space, "application/APP-03")
    assert app_03 is not None and app_03["type"] == "application"
    again = (await _import(space, "application", _apps())).json()
    assert (again["new"], again["unchanged"], again["revision"]) == (0, 10, None)
    renamed = (await _import(space, "application", _apps(rename={4: "Quatre"}))).json()
    assert (renamed["modified"], renamed["new"]) == (1, 0)
    app_04 = await _object(space, "application/APP-04") or {}
    assert (app_04["name"], app_04["key"], app_04["type"]) == ("Quatre", "APP-04", "application")
    assert await _object(space, "application/APP-OLD") is not None  # absent du fichier : inchangé


async def test_une_propriete_invalide_ecarte_sa_ligne(space: ApiSpace) -> None:
    """Critère 4 : la ligne et la propriété nommées ; les autres lignes s'écrivent
    (import partiel, ticket e55c6b19)."""
    await _declare(space, "application", APP_TEMPLATE)
    content = _apps(3).replace(b"APP-02;Application 2;haute", b"APP-02;Application 2;moyenne")
    answer = await _import(space, "application", content)
    assert answer.status_code == 200, answer.text
    report = answer.json()
    assert (report["partial"], report["new"], report["errors"]) == (True, 2, 1)
    [error] = report["error_details"]
    assert (error["where"], error["key"]) == ("ligne 3", "APP-02")
    # Même code, même champ et même message que par write_documents (ticket 1612cce4).
    assert (error["code"], error["field"]) == ("carto_object_invalid", "$.proprietes.criticite")
    assert error["message"].startswith("criticite doit être")
    assert await _object(space, "application/APP-01") is not None
    assert await _object(space, "application/APP-02") is None


async def test_importer_des_relations(space: ApiSpace) -> None:
    """Critère 5 : une relation par ligne ; source inexistante ou relation non
    permise : refus qui nomme la ligne."""
    await _declare(space, "acces", REL_TEMPLATE)
    ok = await _import(space, "acces", b"cle;nom;source;cible\nREL-1;Lit;PRC-X;DOC-Y\n")
    assert ok.status_code == 200, ok.text
    relation = await _object(space, "acces/REL-1") or {}
    # Écrites en clés seules dans le fichier, les extrémités sont enregistrées `type/CLÉ`.
    assert (relation["source"], relation["target"]) == ("processus/PRC-X", "document/DOC-Y")
    again = await _import(space, "acces", b"cle;nom;source;cible\nREL-1;Lit;PRC-X;DOC-Y\n")
    assert again.json()["unchanged"] == 1  # même relation : rien n'est réécrit
    missing = await _import(space, "acces", b"cle;nom;source;cible\nREL-2;Lit;PRC-ABSENT;DOC-Y\n")
    assert missing.status_code == 422
    [error] = missing.json()["error_args"]["report"]["error_details"]
    assert (error["where"], error["code"], error["field"]) == (
        "ligne 2",
        "carto_object_invalid",
        "$.source",
    )
    assert error["message"] == (
        "La source PRC-ABSENT n'existe ni dans l'espace ni dans la liste envoyée "
        "(désigner un objet par type/CLÉ, ex. application/APP-01)."
    )
    await space.client.delete(_url(space, "acces", "/fichier"))
    await _declare(space, "composition", REL_TEMPLATE)
    refused = await _import(space, "composition", b"cle;nom;source;cible\nREL-3;C;PRC-X;DOC-Y\n")
    assert refused.status_code == 422
    [error] = refused.json()["error_args"]["report"]["error_details"]
    assert (error["where"], error["code"]) == ("ligne 2", "relation_not_allowed")


async def test_type_absent(space: ApiSpace) -> None:
    absent = await space.client.get(_url(space, "inconnu"))
    assert absent.status_code == 404 and absent.json()["error"] == "carto_type_not_found"


async def test_objet_a_supprimer_mais_utilise_est_garde(space: ApiSpace) -> None:
    """Ticket 6d36073b, critères 6 et 7 : un objet absent du fichier, que la stratégie
    supprimerait, mais qu'une relation vise encore, est gardé ; le reste de l'import
    s'applique ; la page de l'exécution l'explique, avec des liens."""
    await _declare(space, "acces", REL_TEMPLATE)
    ok = await _import(space, "acces", b"cle;nom;source;cible\nREL-1;Lit;PRC-X;DOC-Y\n")
    assert ok.status_code == 200, ok.text
    await space.client.delete(_url(space, "acces", "/fichier"))
    await _declare(space, "document", '{"cle": $.cle, "nom": $.nom}')
    strategy = await space.client.put(
        _url(space, "document", "/fichier/suppression"), json={"deletion": "all"}
    )
    assert strategy.json()["deletion"] == "all"
    content = b"cle;nom\nDOC-NEUF;Nouveau\n"
    trial = await space.client.post(
        _url(space, "document", "/fichier/essai"),
        json={"template": '{"cle": $.cle, "nom": $.nom}'},
    )
    # Critère 9 : l'essai annonce l'objet gardé car utilisé, sans rien écrire.
    assert (trial.json()["deleted"], trial.json()["kept_in_use"]) == (0, 1)
    done = await _import(space, "document", content)
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["new"], body["deleted"], body["kept_in_use"]) == (1, 0, 1)
    [kept] = [d for d in body["differences"] if d["kind"] == "kept"]
    assert (kept["key"], kept["ref"], kept["reason"]) == ("DOC-Y", "document/DOC-Y", "in_use")
    assert await _object(space, "document/DOC-Y") is not None
    assert await _object(space, "document/DOC-NEUF") is not None
    run = await space.client.get(_url(space, "document", f"/fichier/executions/{body['run_id']}"))
    assert run.status_code == 200, run.text
    page = run.json()
    assert (page["label"], page["file"], page["deletion"]) == ("Fichier", "f.csv", "all")
    assert page["deletion_label"] == "On supprime tous les éléments absents"
    [item] = page["kept_in_use"]
    assert (item["key"], item["ref"]) == ("DOC-Y", "document/DOC-Y")
    [usage] = item["usages"]
    assert (usage["ref"], usage["type_title"], usage["role"]) == ("acces/REL-1", "Accès", "target")
    assert (usage["other"]["ref"], usage["other"]["name"]) == ("processus/PRC-X", "PRC-X")
    # Une autre exécution, ou un autre import, n'a pas cette page.
    missing = await space.client.get(_url(space, "document", "/fichier/executions/999999"))
    assert (missing.status_code, missing.json()["error"]) == (404, "import_run_not_found")


def test_relation_supprimee_dans_le_meme_import_ne_retient_rien(tmp_path: Path) -> None:
    """Critère 8 : l'état final compte. Une association visée par une autre association
    part si celle-ci part aussi ; gardée si celle-ci reste."""
    from ossie_studio.cartographie import import_target as carto_import
    from ossie_studio.cartographie import space as carto_space
    from ossie_studio.imports.declaration import ALL
    from ossie_studio.imports.engine import Example, Record, deletion_plan, transform

    root = _carto_root(tmp_path)
    files = {
        "cartographie/types/association.schema.yaml": (
            "title: Association\nx-archimate: Association\ntype: object\n"
        ),
        "cartographie/objets/association/rel-b.yaml": (
            "cle: REL-B\ntype: association\nsource: processus/PRC-X\n"
            "cible: document/DOC-Y\nnom: B\n"
        ),
        "cartographie/objets/association/rel-a.yaml": (
            "cle: REL-A\ntype: association\nsource: document/DOC-Y\n"
            "cible: association/REL-B\nnom: A\n"
        ),
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    target = carto_import.target_of(carto_space.read_cartographie(root), "association")
    template = '{"cle": $.cle, "nom": $.nom, "source": $.source, "cible": $.cible}'
    nothing = transform(target, template, Example([]))
    gone = deletion_plan(target, target.current(), nothing, ALL)
    assert sorted(a.ref or "" for a in gone.deleted) == ["association/REL-A", "association/REL-B"]
    row = {"cle": "REL-A", "nom": "A", "source": "DOC-Y", "cible": "association/REL-B"}
    keep_a = transform(target, template, Example([Record(row, "ligne 2")]))
    plan = deletion_plan(target, target.current(), keep_a, ALL)
    assert not plan.deleted and [a.ref for a in plan.in_use] == ["association/REL-B"]


async def test_sans_le_droit_de_modifier(app: FastAPI, space: ApiSpace) -> None:
    """Critère 7 : la liste se lit, aucun import n'est possible."""
    await _declare(space, "application", APP_TEMPLATE)
    await create_plain_user(app, "lea@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'lea@example.org'")
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur-imports', '{spaces:read,cartographie:read}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, reader)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as lea:
        await login(lea, "lea@example.org", PASSWORD)
        assert (await lea.get(_url(space, "application"))).status_code == 200
        denied = await lea.post(
            _url(space, "application", "/fichier/import"),
            data={"mode": "merge"},
            files={"file": ("f.csv", _apps(1), "text/csv")},
        )
        assert denied.status_code == 403


async def test_journal(space: ApiSpace) -> None:
    await _declare(space, "application", APP_TEMPLATE)
    await _import(space, "application", _apps(2))
    answer = await space.client.get("/api/audit", params={"type": "carto_import"})
    assert answer.status_code == 200, answer.text
    [event] = answer.json()["events"]
    assert event["object_id"].endswith("/application/fichier")


async def test_relation_source_et_cible_dans_les_correspondances(space: ApiSpace) -> None:
    """Bug b5a86f55 : un type de relation propose `source` et `cible` aux colonnes du
    fichier ; un élément ne les propose pas."""
    await _declare(space, "acces", REL_TEMPLATE)
    await space.client.put(
        _url(space, "acces", "/fichier/exemple"),
        files={"file": ("e.csv", b"cle;nom;Source;cible\nREL-1;Un;PRC-X;DOC-Y\n", "text/csv")},
    )
    preview = await space.client.post(_url(space, "acces", "/fichier/apercu"))
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert {"source", "cible"} <= set(body["properties"])
    rows = {r["column"]: r["property"] for r in body["comparison"]}
    assert (rows["Source"], rows["cible"]) == ("source", "cible")
    await _declare(space, "application", APP_TEMPLATE)
    await space.client.put(
        _url(space, "application", "/fichier/exemple"),
        files={"file": ("e.csv", b"cle;nom\nAPP-1;Un\n", "text/csv")},
    )
    element = await space.client.post(_url(space, "application", "/fichier/apercu"))
    assert not {"source", "cible"} & set(element.json()["properties"])


async def test_colonnes_et_ajout_au_modele(space: ApiSpace) -> None:
    """Ticket 221d832b, critère 2 : la base et les propriétés du type correspondent,
    une colonne sans propriété s'ajoute au type."""
    await _declare(space, "application", APP_TEMPLATE)
    await space.client.put(
        _url(space, "application", "/fichier/exemple"),
        files={"file": ("e.csv", b"cle;Nom;criticite;Equipe\nAPP-1;Un;haute;Ventes\n", "text/csv")},
    )
    preview = await space.client.post(_url(space, "application", "/fichier/apercu"))
    assert preview.status_code == 200, preview.text
    rows = {r["column"]: r["property"] for r in preview.json()["comparison"]}
    assert rows == {"cle": "cle", "Nom": "nom", "criticite": "criticite", "Equipe": None}
    added = await space.client.post(
        _url(space, "application", "/fichier/proprietes"), json={"column": "Equipe"}
    )
    assert added.status_code == 200, added.text
    assert (added.json()["property"], added.json()["type"]) == ("equipe", "string")
    again = await space.client.post(_url(space, "application", "/fichier/apercu"))
    assert {r["column"]: r["property"] for r in again.json()["comparison"]}["Equipe"] == "equipe"
    twice = await space.client.post(
        _url(space, "application", "/fichier/proprietes"), json={"column": "Equipe"}
    )
    assert twice.status_code == 409


async def test_import_xlsx_d_un_type(space: ApiSpace) -> None:
    """Ticket 6f6066e9 : déclarer un import xlsx, choisir la feuille, importer."""
    from tests.test_imports_common import _xlsx

    created = await space.client.post(
        _url(space, "application"), json={"label": "Excel", "slug": "excel", "format": "xlsx"}
    )
    assert created.status_code == 201, created.text
    await space.client.put(
        _url(space, "application", "/excel/template"), json={"template": APP_TEMPLATE}
    )
    raw = _xlsx(
        {
            "Notes": [["rien"]],
            "Apps": [["cle", "nom", "criticite"], ["APP-X1", "X1", "basse"]],
        }
    )
    await space.client.put(
        _url(space, "application", "/excel/exemple"),
        files={"file": ("a.xlsx", raw, "application/octet-stream")},
    )
    preview = (await space.client.post(_url(space, "application", "/excel/apercu"))).json()
    assert preview["sheet_required"] is True and preview["sheets"] == ["Notes", "Apps"]
    chosen = await space.client.put(
        _url(space, "application", "/excel/lecture"), json={"header": True, "sheet": "Apps"}
    )
    assert chosen.status_code == 200, chosen.text
    preview = (await space.client.post(_url(space, "application", "/excel/apercu"))).json()
    assert preview["columns"] == ["cle", "nom", "criticite"] and preview["count"] == 1
    run = await space.client.post(
        _url(space, "application", "/excel/import"), data={"mode": "merge"}
    )
    assert run.status_code == 200, run.text
    assert run.json()["new"] == 1


async def test_resoudre_le_template_d_un_type(space: ApiSpace) -> None:
    """Ticket 0598c41b, critère 2."""
    await _declare(space, "application", APP_TEMPLATE)
    await space.client.put(
        _url(space, "application", "/fichier/exemple"),
        files={"file": ("e.csv", b"cle;Nom\nAPP-1;Un\n", "text/csv")},
    )
    resolved = await space.client.post(_url(space, "application", "/fichier/resoudre"))
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["template"] == (
        "{\n"
        '  "cle": $.cle,\n'
        '  "nom": $.Nom,\n'
        '  "documentation": null,\n'
        '  "proprietes": {\n'
        '    "criticite": null\n'
        "  }\n"
        "}\n"
    )


async def test_renommer_une_propriete_suit_imports_et_objets(space: ApiSpace) -> None:
    """Ticket 859579bb : deux propriétés renommées en un enregistrement ; les
    correspondances (par nom et par choix), le template et les objets suivent,
    une colonne ignorée le reste."""
    await _declare(space, "application", APP_TEMPLATE)
    assert (await _import(space, "application", _apps(2))).status_code == 200
    await space.client.put(
        _url(space, "application", "/fichier/exemple"),
        files={
            "file": ("e.csv", b"cle;Nom;criticite;Equipe;Chef\nAPP-1;Un;haute;V;X\n", "text/csv")
        },
    )
    added = await space.client.post(
        _url(space, "application", "/fichier/proprietes"), json={"column": "Equipe"}
    )
    assert added.status_code == 200, added.text
    chosen = await space.client.put(
        _url(space, "application", "/fichier/correspondances"),
        json={"mapping": {"criticite": "", "Chef": "criticite"}},
    )
    assert chosen.status_code == 200, chosen.text
    url = f"{space.base}/cartographie/types/application"
    schema = (await space.client.get(url)).json()["document"]
    props = schema["properties"]
    schema["properties"] = {"niveau": props["criticite"], "groupe": props["equipe"]}
    saved = await space.client.put(url, json={"schema": schema})
    assert saved.status_code == 200, saved.text
    preview = (await space.client.post(_url(space, "application", "/fichier/apercu"))).json()
    rows = {r["column"]: r["property"] for r in preview["comparison"]}
    assert rows == {
        "cle": "cle",
        "Nom": "nom",
        "criticite": None,
        "Equipe": "groupe",
        "Chef": "niveau",
    }
    detail = (await space.client.get(_url(space, "application", "/fichier"))).json()
    assert '"niveau": $.criticite' in detail["template"]
    assert '"criticite":' not in detail["template"]
    app_01 = await _object(space, "application/APP-01") or {}
    assert app_01["properties"] == {"niveau": "haute"}


def test_reconnaitre_un_renommage() -> None:
    """Ticket 859579bb : même position et même définition ; ni une suppression
    suivie d'un ajout ailleurs, ni un changement de définition."""
    from ossie_studio.cartographie.model import CartoType, property_renames

    def t(props: dict[str, Any]) -> CartoType:
        return CartoType(slug="a", title="A", archimate="ApplicationComponent", properties=props)

    s, n = {"type": "string"}, {"type": "number"}
    before = t({"a": s, "b": n, "c": s})
    assert property_renames(before, t({"a": s, "bb": n, "c": s})) == {"b": "bb"}
    assert property_renames(before, t({"x": s, "b": n, "y": s})) == {"a": "x", "c": "y"}
    described = {"type": "number", "description": ""}  # ajouté par l'éditeur visuel
    assert property_renames(before, t({"a": s, "bb": described, "c": s})) == {"b": "bb"}
    assert property_renames(before, t({"a": s, "bb": s, "c": s})) == {}  # définition changée
    assert property_renames(before, t({"a": s, "c": s, "d": n})) == {}  # retrait + ajout ailleurs
    assert property_renames(before, t({"a": s, "b": n})) == {}  # retrait seul


async def test_nettoyer_retire_le_fichier_d_exemple(space: ApiSpace) -> None:
    """Ticket 34fa9248 : « Nettoyer » vide le fichier d'exemple ; le template reste."""
    await _declare(space, "application", APP_TEMPLATE)
    await space.client.put(
        _url(space, "application", "/fichier/exemple"),
        files={"file": ("e.csv", b"cle;Nom\nAPP-1;Un\n", "text/csv")},
    )
    cleared = await space.client.delete(_url(space, "application", "/fichier/exemple"))
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["example_size"] == 0
    assert cleared.json()["template"] == APP_TEMPLATE
    preview = (await space.client.post(_url(space, "application", "/fichier/apercu"))).json()
    assert preview["rows"] == [] and preview["count"] == 0
    missing = await space.client.delete(_url(space, "application", "/inconnu/exemple"))
    assert missing.status_code == 404


def _carto_root(tmp_path: Path) -> Path:
    """Les types de TYPES et les trois objets du banc, en fichiers."""
    for slug, (title, arch, extra) in TYPES.items():
        file = tmp_path / f"cartographie/types/{slug}.schema.yaml"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"title: {title}\nx-archimate: {arch}\ntype: object\n{extra}")
    for key, ctype in (("APP-OLD", "application"), ("PRC-X", "processus"), ("DOC-Y", "document")):
        file = tmp_path / f"cartographie/objets/{ctype}/{key.lower()}.yaml"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"cle: {key}\ntype: {ctype}\nnom: {key}\n")
    return tmp_path


def test_ecriture_d_un_import_sans_relire_par_objet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket eed2dd0d : l'écriture lit la cartographie une fois, quel que soit le
    nombre d'objets (elle la relisait trois fois par objet : 44 s pour 204
    applications), et écrit les mêmes fichiers que l'écriture objet par objet."""
    from ossie_studio.cartographie import space as carto_space
    from ossie_studio.cartographie.import_target import target_of
    from ossie_studio.mcp_surface import document_type_stores, document_types

    root = _carto_root(tmp_path)
    items = [
        {"cle": f"APP-{i:02d}", "type": "application", "nom": f"App {i}",
         "proprietes": {"criticite": "haute"}}
        for i in range(1, 31)
    ]  # fmt: skip
    items.append({"cle": "APP-OLD", "type": "application", "nom": "Renommée"})
    reads = {"n": 0}
    real = carto_space.read_cartographie

    def counted(*args: Any, **kwargs: Any) -> Any:
        reads["n"] += 1
        return real(*args, **kwargs)

    target = target_of(real(root), "application")
    for module in (carto_space, document_type_stores, document_types):
        monkeypatch.setattr(module, "read_cartographie", counted)
    target.write(root, items)
    assert reads["n"] <= 1
    assert (root / "cartographie/objets/application/app-07.yaml").read_text() == (
        "cle: APP-07\ntype: application\nnom: App 7\nproprietes:\n  criticite: haute\n"
    )
    assert "nom: Renommée" in (root / "cartographie/objets/application/app-old.yaml").read_text()


def test_ecriture_d_un_import_tout_ou_rien(tmp_path: Path) -> None:
    """Un objet refusé à l'écriture (validé contre l'état du disque) : rien n'est
    écrit, et le refus nomme l'objet."""
    from ossie_studio.cartographie.errors import CartographieError
    from ossie_studio.cartographie.import_target import target_of
    from ossie_studio.cartographie.space import read_cartographie

    root = _carto_root(tmp_path)
    target = target_of(read_cartographie(root), "acces")
    items = [
        {"cle": "REL-1", "type": "acces", "nom": "Lit", "source": "PRC-X", "cible": "DOC-Y"},
        {"cle": "REL-2", "type": "acces", "nom": "Lit", "source": "PRC-ABSENT", "cible": "DOC-Y"},
    ]
    with pytest.raises(CartographieError) as refused:
        target.write(root, items)
    assert [p.code for p in refused.value.problems] == ["relation_endpoint_unknown"]
    assert not (root / "cartographie/objets/acces").exists()


async def test_cle_unique_dans_le_type_importe(space: ApiSpace) -> None:
    """Ticket 421832ee : l'unicité d'une clé est contrôlée dans le type importé
    seulement ; les extrémités d'une relation importée se vérifient par (type, clé)."""
    await _declare(space, "processus", '{"cle": $.cle, "nom": $.nom}')
    homonym = await _import(space, "processus", b"cle;nom\nDOC-Y;Traiter le document\n")
    assert homonym.status_code == 200, homonym.text
    assert homonym.json()["new"] == 1
    assert await _object(space, "processus/DOC-Y") is not None
    assert await _object(space, "document/DOC-Y") is not None  # l'autre type n'a pas bougé
    await _declare(space, "acces", REL_TEMPLATE)
    typed = await _import(
        space, "acces", b"cle;nom;source;cible\nREL-T;Lit;processus/DOC-Y;document/DOC-Y\n"
    )
    assert typed.status_code == 200, typed.text
    relation = await _object(space, "acces/REL-T") or {}
    assert (relation["source"], relation["target"]) == ("processus/DOC-Y", "document/DOC-Y")
    ambiguous = await _import(space, "acces", b"cle;nom;source;cible\nREL-U;Lit;PRC-X;DOC-Y\n")
    assert ambiguous.status_code == 422
    [error] = ambiguous.json()["error_args"]["report"]["error_details"]
    assert (error["where"], error["field"]) == ("ligne 2", "$.cible")
    assert "plusieurs types" in error["message"]


async def test_erreurs_regroupees_par_cause_et_par_valeur(space: ApiSpace) -> None:
    """Ticket 6a8b5e78 : sur toutes les erreurs (plus de 200), des groupes par cause
    et champ, avec les valeurs les plus fréquentes et leur première ligne."""
    await _declare(space, "acces", REL_TEMPLATE)
    lines = ["cle;nom;source;cible"]
    for i in range(1, 251):
        lines.append(f"REL-{i};Lit;PRC-X;CIBLE-{i % 3}")
    lines.append("REL-999;Lit;PRC-ABSENT;DOC-Y")
    answer = await _import(space, "acces", ("\n".join(lines) + "\n").encode())
    assert answer.status_code == 422, answer.text
    report = answer.json()["error_args"]["report"]
    assert len(report["error_details"]) == 200  # la liste ligne à ligne reste bornée
    first, second = report["error_groups"]
    assert (first["field"], first["lines"], first["count"], first["distinct"]) == (
        "$.cible",
        250,
        250,
        3,
    )
    assert first["values"][0] == {"value": "CIBLE-1", "count": 84, "where": "ligne 2"}
    assert first["message"] == (
        "La cible … n'existe ni dans l'espace ni dans la liste envoyée "
        "(désigner un objet par type/CLÉ, ex. application/APP-01)."
    )
    # Ticket 94ad0499 : la cible manque sur presque toutes les lignes, diagnostic.
    diagnosis = report["diagnosis"]
    assert (diagnosis["field"], diagnosis["lines"]) == ("cible", 250)
    assert diagnosis["produced"][0] == "CIBLE-1"
    assert {e["type"] for e in diagnosis["existing"]} >= {"application", "processus"}
    assert (second["field"], second["lines"], second["values"]) == (
        "$.source",
        1,
        [{"value": "PRC-ABSENT", "count": 1, "where": "ligne 252"}],
    )


async def test_compte_rendu_des_erreurs_en_csv(space: ApiSpace) -> None:
    """Ticket 941de5c4 : n° de la ligne source, message, puis la ligne source
    complète ; toutes les erreurs ; essai (template donné) ou fichier déposé."""
    import csv
    import io

    await _declare(space, "acces", REL_TEMPLATE)
    example = (
        "cle;nom;source;cible\n"
        'REL-1;"Lit; vite";PRC-ABSENT;DOC-ABSENT\n'
        "REL-2;Ok;PRC-X;DOC-Y\n"
        "REL-3;Écrit;PRC-X;CIBLE-ABSENTE\n"
    ).encode()
    put = await space.client.put(
        _url(space, "acces", "/fichier/exemple"), files={"file": ("e.csv", example, "text/csv")}
    )
    assert put.status_code == 200, put.text
    answer = await space.client.post(
        _url(space, "acces", "/fichier/erreurs.csv"), data={"template": REL_TEMPLATE}
    )
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"].startswith("text/csv")
    assert 'filename="erreurs-fichier.csv"' in answer.headers["content-disposition"]
    text = answer.content.decode("utf-8")
    assert text.startswith("﻿")
    rows = list(csv.reader(io.StringIO(text.removeprefix("﻿")), delimiter=";"))
    assert rows[0] == ["ligne", "message", "cle", "nom", "source", "cible"]
    assert [r[0] for r in rows[1:]] == ["2", "2", "4"]
    assert rows[1][2:] == ["REL-1", "Lit; vite", "PRC-ABSENT", "DOC-ABSENT"]
    assert "PRC-ABSENT n'existe ni dans l'espace" in rows[1][1] + rows[2][1]
    assert rows[3][1].startswith("La cible CIBLE-ABSENTE")
    # Un autre fichier (import refusé) avec le template enregistré.
    other = b"cle;nom;source;cible\nREL-9;N;PRC-X;NULLE-PART\n"
    again = await space.client.post(
        _url(space, "acces", "/fichier/erreurs.csv"),
        files={"file": ("f.csv", other, "text/csv")},
    )
    rows = list(
        csv.reader(io.StringIO(again.content.decode("utf-8").removeprefix("﻿")), delimiter=";")
    )
    assert [r[0] for r in rows[1:]] == ["2"] and rows[1][2:] == [
        "REL-9",
        "N",
        "PRC-X",
        "NULLE-PART",
    ]
    # Template illisible : une ligne par problème.
    broken = await space.client.post(
        _url(space, "acces", "/fichier/erreurs.csv"), data={"template": '{"cle": '}
    )
    rows = list(
        csv.reader(io.StringIO(broken.content.decode("utf-8").removeprefix("﻿")), delimiter=";")
    )
    assert rows[1][0].startswith("template")


async def test_importer_avec_le_contenu_affiche_non_enregistre(space: ApiSpace) -> None:
    """Ticket c8cdafe4 : template, stratégie et lecture de la page, sans les
    enregistrer ; ce qui est enregistré ne change pas."""
    await _declare(space, "application", APP_TEMPLATE)
    shown = '{"cle": $.cle, "nom": "Affiché " + $.nom}'
    answer = await space.client.post(
        _url(space, "application", "/fichier/import"),
        data={
            "template": shown,
            "deletion": "all",
            "reading": '{"separator": ",", "encoding": "utf-8", "header": true}',
        },
        files={"file": ("f.csv", b"cle,nom\nAPP-01,Un\n", "text/csv")},
    )
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert (body["new"], body["deletion"]) == (1, "all")
    app_01 = await _object(space, "application/APP-01") or {}
    assert app_01["name"] == "Affiché Un"
    assert await _object(space, "application/APP-OLD") is None  # stratégie « all » appliquée
    saved = (await space.client.get(_url(space, "application", "/fichier"))).json()
    assert (saved["template"], saved["deletion"], saved["separator"]) == (APP_TEMPLATE, "keep", ";")
    bad = await space.client.post(
        _url(space, "application", "/fichier/import"),
        data={"reading": "{pas du json"},
        files={"file": ("f.csv", b"cle;nom\nAPP-02;Deux\n", "text/csv")},
    )
    assert bad.status_code == 422


async def _relation(space: ApiSpace, key: str, source: str, target: str) -> None:
    created = await space.client.post(
        f"{space.base}/cartographie/objets",
        json={"key": key, "type": "acces", "name": key, "source": source, "target": target},
    )
    assert created.status_code == 201, created.text


async def test_supprimer_les_elements_crees_par_l_import(space: ApiSpace) -> None:
    """Ticket e962319e : seuls les éléments créés par cet import partent ; un élément
    encore utilisé est gardé ; rejouer ne change rien."""
    await _declare(space, "processus", '{"cle": $.cle, "nom": $.nom}')
    done = await _import(space, "processus", b"cle;nom\nPRC-A;A\nPRC-B;B\nPRC-C;C\n")
    assert done.json()["new"] == 3
    await _relation(space, "REL-1", "processus/PRC-A", "document/DOC-Y")
    purge = await space.client.delete(_url(space, "processus", "/fichier/elements-crees"))
    assert purge.status_code == 200, purge.text
    body = purge.json()
    assert (body["deleted"], body["kept_in_use"]) == (2, 1)
    assert body["revision"]
    assert await _object(space, "processus/PRC-B") is None
    assert await _object(space, "processus/PRC-A") is not None  # relié : gardé
    assert await _object(space, "processus/PRC-X") is not None  # pas créé par l'import
    again = (await space.client.delete(_url(space, "processus", "/fichier/elements-crees"))).json()
    assert (again["deleted"], again["revision"]) == (0, None)


async def test_suppression_en_masse_des_objets(space: ApiSpace) -> None:
    """Ticket b37d0fbe : un seul enregistrement ; un objet relié ou introuvable est
    gardé avec sa raison ; une relation supprimée dans le même lot ne retient rien."""
    await _relation(space, "REL-1", "processus/PRC-X", "document/DOC-Y")
    url = f"{space.base}/cartographie/objets/suppression"
    first = await space.client.post(
        url, json={"refs": ["document/DOC-Y", "application/APP-OLD", "application/ABSENT"]}
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["deleted"] == ["application/APP-OLD"]
    kept = {k["ref"]: k for k in body["kept"]}
    assert kept["document/DOC-Y"]["reason"] == "in_use"
    assert kept["document/DOC-Y"]["by"] == ["acces/REL-1"]
    assert kept["application/ABSENT"]["reason"] == "not_found"
    assert await _object(space, "application/APP-OLD") is None
    second = (await space.client.post(url, json={"refs": ["acces/REL-1", "document/DOC-Y"]})).json()
    assert sorted(second["deleted"]) == ["acces/REL-1", "document/DOC-Y"]
    assert second["kept"] == []


# --- Contraintes d'une propriété (ticket 1a0b1abb) -------------------------------------------

APP_WITH_REF = {
    "title": "Application",
    "x-archimate": "ApplicationComponent",
    "type": "object",
    "properties": {
        "criticite": {"type": "string", "enum": ["haute", "basse"]},
        "processus_ref": {"type": "string"},
    },
}


async def _constrain(space: ApiSpace, constraints: list[dict[str, str]]) -> Any:
    return await space.client.put(
        f"{space.base}/cartographie/types/application",
        json={"schema": APP_WITH_REF, "constraints": constraints},
    )


async def test_contrainte_vers_un_type_de_la_cartographie(space: ApiSpace) -> None:
    """Réglée avec le type ; la fiche propose les objets du type ; une clé inconnue est
    refusée à l'écriture et taguée à l'import ; un nombre se compare en texte."""
    saved = await _constrain(
        space, [{"property": "processus_ref", "kind": "type", "target": "processus"}]
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["constraints"] == [
        {"property": "processus_ref", "kind": "type", "target": "processus", "editable": True}
    ]
    choices = (
        await space.client.get(f"{space.base}/cartographie/types/application/referentiels/valeurs")
    ).json()["links"]
    [entry] = [c for c in choices if c.get("kind") == "type"]
    assert (entry["properties"], entry["title"]) == (["processus_ref"], "Processus")
    assert [c["label"] for c in entry["choices"]] == ["PRC-X"]
    url = f"{space.base}/cartographie/objets"
    bad = await space.client.post(
        url,
        json={
            "key": "APP-1",
            "type": "application",
            "name": "A",
            "properties": {"processus_ref": "PRC-NON"},
        },
    )
    assert bad.status_code == 400, bad.text
    [problem] = bad.json()["error_args"]["problems"]
    assert (problem["code"], problem["field"]) == ("property_constraint_unknown", "processus_ref")
    good = await space.client.post(
        url,
        json={
            "key": "APP-1",
            "type": "application",
            "name": "A",
            "properties": {"processus_ref": "PRC-X"},
        },
    )
    assert good.status_code == 201, good.text
    await _declare(
        space, "application", '{"cle": $.cle, "nom": $.nom, "proprietes": {"processus_ref": $.p}}'
    )
    tagged = await _import(space, "application", b"cle;nom;p\nAPP-2;B;PRC-X\nAPP-3;C;INCONNU\n")
    assert tagged.status_code == 409, tagged.text
    [line] = tagged.json()["error_args"]["report"]["tagged_lines"]
    assert line["key"] == "APP-3"
    assert line["tags"][0]["code"] == "property_constraint_unknown"


async def test_contrainte_invalide_refusee_et_lien_compose_garde(space: ApiSpace) -> None:
    """Un type inconnu ou une propriété absente : refus nommé ; enlever la contrainte
    retire la section du fichier d'extension."""
    unknown = await _constrain(
        space, [{"property": "processus_ref", "kind": "type", "target": "inexistant"}]
    )
    assert unknown.status_code == 400, unknown.text
    codes = {p["code"] for p in unknown.json()["error_args"]["problems"]}
    assert "constraint_type_unknown" in codes
    missing = await _constrain(
        space, [{"property": "absente", "kind": "type", "target": "processus"}]
    )
    assert missing.status_code == 400
    await _constrain(space, [{"property": "processus_ref", "kind": "type", "target": "processus"}])
    cleared = await _constrain(space, [])
    assert cleared.json()["constraints"] == []


def test_contrainte_vers_un_domaine_compare_les_noms_de_datasets(tmp_path: Path) -> None:
    """Domaine : la valeur doit être le nom d'un dataset ; un nombre se compare en texte."""
    from ossie_studio.cartographie.constraints import (
        Constraint,
        ConstraintIndex,
        absent_constraint_values,
    )

    index = ConstraintIndex(tmp_path, lambda slug: {"99"} if slug == "processus" else set())
    index._cache[("domaine", "ventes")] = {"commandes", "clients"}
    constraints = [Constraint("ds", "domaine", "ventes"), Constraint("p", "type", "processus")]
    absent = absent_constraint_values({"ds": "factures", "p": 99.0}, constraints, index)
    assert absent == [(constraints[0], "factures")]
    assert absent_constraint_values({"ds": "clients", "p": 99}, constraints, index) == []


async def test_import_avec_champ_calcule_ne_fige_pas_le_serveur(
    space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket ccbb8cdc, critère 1 : pendant l'application d'un import, l'attente du calcul
    des champs calculés (processus isolé, simulé lent) se fait hors de la boucle ; une
    tâche voisine (une autre requête) continue de tourner."""
    from ossie_studio.cartographie import space as carto_space
    from ossie_studio.cartographie.computed import apply_computed_many
    from tests.test_contrats_api import _SLOW, _longest_pause, _slowed

    forge_edit(
        space,
        {
            "cartographie/types/application.extend.yaml": (
                "calculs:\n  documentation:\n    template: '$.nom'\n"
                "    mode: chaque_enregistrement\n"
            )
        },
    )
    await _declare(space, "application", APP_TEMPLATE)
    monkeypatch.setattr(carto_space, "apply_computed_many", _slowed(apply_computed_many))
    answer, pause = await _longest_pause(_import(space, "application", _apps(3)))
    assert answer.status_code == 200, answer.text
    assert answer.json()["new"] == 3
    assert pause < _SLOW / 2, f"boucle prise {pause:.2f} s pendant l'import"
    found = await _object(space, "application/APP-01")
    assert found is not None and found["documentation"] == "Application 1"
