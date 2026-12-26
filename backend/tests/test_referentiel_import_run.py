"""Importer des valeurs depuis un fichier (ticket a909dc66) : appliquer un import
à un fichier déposé (ou au fichier d'exemple), en fusion par clé ou en
remplacement, tout ou rien, dans le brouillon de la personne ; journal de
chaque import et date du dernier import. À l'écran seulement : les API des
référentiels sont en lecture seule (Gael, 24 novembre)."""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.referentiels.model import SEPARATOR, dump_model
from ossie_studio.referentiels.repo import model_path, values_path
from ossie_studio.referentiels.values import dump_values
from ossie_studio.spaces.branch_service import KIND_CHILD, db_create_branch
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_referentiels_read import _key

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
COUNTRIES = ["FR", "BE", "DE", "ES", "IT", "NL", "PT"]
VALUES = [{"pays": p, "canal": "web", "reduction": 1} for p in COUNTRIES]
TEMPLATE = '{"pays": $.Pays, "canal": $.Canal, "reduction": $.Reduction#integer}\n'


def _csv(rows: list[tuple[str, str, str]]) -> bytes:
    return ("Pays;Canal;Reduction\n" + "".join(f"{p};{m};{d}\n" for p, m, d in rows)).encode()


# Dix lignes : cinq inchangées, deux modifiées (FR, BE), trois nouvelles.
TEN = _csv(
    [
        ("FR", "web", "2"),
        ("BE", "web", "4"),
        ("DE", "web", "1"),
        ("ES", "web", "1"),
        ("IT", "web", "1"),
        ("NL", "web", "1"),
        ("PT", "web", "1"),
        ("FR", "magasin", "3"),
        ("BE", "magasin", "5"),
        ("LU", "web", "2"),
    ]
)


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
    created = await api_space.client.post(
        _url(api_space), json={"label": "Fournisseur", "slug": "fournisseur", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    await api_space.client.put(
        _url(api_space, "/fournisseur/lecture"),
        json={"separator": ";", "encoding": "utf-8", "header": True},
    )
    await api_space.client.put(
        _url(api_space, "/fournisseur/template"), json={"template": TEMPLATE}
    )
    return api_space


@pytest.fixture
async def anonymous(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/referentiels/degressifs/imports{rest}"


async def _import(space: ApiSpace, content: bytes | None, name: str = "t.csv") -> Any:
    files = {"file": (name, content, "text/csv")} if content is not None else None
    return await space.client.post(_url(space, "/fournisseur/import"), files=files)


async def _strategy(space: ApiSpace, deletion: str) -> None:
    answer = await space.client.put(
        _url(space, "/fournisseur/suppression"), json={"deletion": deletion}
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["deletion"] == deletion


async def _values(space: ApiSpace) -> list[dict[str, Any]]:
    body = (await space.client.get(f"{space.base}/referentiels/degressifs/valeurs")).json()
    values: list[dict[str, Any]] = body["values"]
    return values


async def _journal(app: FastAPI) -> list[Any]:
    async with app.state.pool.acquire() as conn:
        return list(
            await conn.fetch(
                "SELECT actor_label, object_label, detail FROM audit_log "
                "WHERE object_type = 'referentiel_import' ORDER BY id"
            )
        )


# --- Critère 1 : fusion par clé ------------------------------------------------------------


async def test_fusion_ajoute_et_met_a_jour_le_reste_inchange(space: ApiSpace) -> None:
    done = await _import(space, TEN)
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["new"], body["modified"], body["unchanged"], body["deleted"]) == (3, 2, 5, 0)
    assert body["revision"]
    assert body["deletion"] == "keep" and body["kept"] == 0
    assert body["file"] == "t.csv"
    values = {(v["pays"], v["canal"]): v["reduction"] for v in await _values(space)}
    assert len(values) == 10
    assert values[("FR", "web")] == 2
    assert values[("BE", "magasin")] == 5
    assert values[("DE", "web")] == 1


async def test_sans_fichier_l_import_porte_sur_le_fichier_d_exemple(space: ApiSpace) -> None:
    await space.client.put(
        _url(space, "/fournisseur/exemple"), files={"file": ("e.csv", TEN, "text/csv")}
    )
    body = (await _import(space, None)).json()
    # Le nom d'origine du fichier d'exemple, pas son nom de rangement (bug 41550d7b).
    assert body["file"] == "e.csv"
    assert body["new"] == 3


# --- Ticket 6d36073b : stratégies de suppression (l'ancien « remplacement ») ---------------


async def test_supprimer_tous_les_absents_donne_exactement_le_fichier(space: ApiSpace) -> None:
    """« On supprime tous les éléments absents » : ce que faisait le remplacement."""
    two = _csv([("FR", "web", "9"), ("LU", "web", "2")])
    await space.client.put(
        _url(space, "/fournisseur/exemple"), files={"file": ("e.csv", two, "text/csv")}
    )
    # « On garde » (par défaut) : l'essai liste les absents gardés, rien n'est supprimé.
    kept = (
        await space.client.post(_url(space, "/fournisseur/essai"), json={"template": TEMPLATE})
    ).json()
    assert (kept["deleted"], kept["kept"]) == (0, 6)
    # L'essai suit la stratégie demandée, puis celle enregistrée.
    asked = await space.client.post(
        _url(space, "/fournisseur/essai"), json={"template": TEMPLATE, "deletion": "all"}
    )
    assert asked.json()["deleted"] == 6
    await _strategy(space, "all")
    trial = await space.client.post(_url(space, "/fournisseur/essai"), json={"template": TEMPLATE})
    assert trial.json()["deleted"] == 6
    body = (await _import(space, two)).json()
    assert (body["new"], body["modified"], body["deleted"]) == (1, 1, 6)
    assert {d["kind"] for d in body["differences"]} == {"new", "modified", "deleted"}
    assert await _values(space) == [
        {"reduction": 9, "canal": "web", "pays": "FR"},
        {"reduction": 2, "canal": "web", "pays": "LU"},
    ]


async def test_supprimer_ce_que_cet_import_a_cree(space: ApiSpace) -> None:
    """« On supprime les éléments absents que cet import a créés » : seul ce qui vient
    de cet import part ; ce qui existait, ou vient d'un autre import, reste."""
    base = [("FR", "web", "1"), ("BE", "web", "1"), ("DE", "web", "1"), ("ES", "web", "1")]
    rest = [("IT", "web", "1"), ("NL", "web", "1"), ("PT", "web", "1")]
    await _strategy(space, "created")
    first = (await _import(space, _csv([*base, *rest, ("LU", "web", "2")]))).json()
    assert first["new"] == 1
    # Un autre import (B) crée MC.
    other = _url(space, "/autre")
    created = await space.client.post(
        _url(space), json={"label": "Autre", "slug": "autre", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    await space.client.put(
        f"{other}/lecture", json={"separator": ";", "encoding": "utf-8", "header": True}
    )
    await space.client.put(f"{other}/template", json={"template": TEMPLATE})
    files = {"file": ("b.csv", _csv([("MC", "web", "3")]), "text/csv")}
    assert (await space.client.post(f"{other}/import", files=files)).status_code == 200
    # Le fichier suivant de A n'a ni LU (créé par A), ni MC (créé par B), ni PT (d'avant).
    body = (await _import(space, _csv([*base, ("IT", "web", "1"), ("NL", "web", "1")]))).json()
    assert body["deleted"] == 1
    reasons = {d["key"]: d.get("reason") for d in body["differences"] if d["kind"] != "new"}
    assert reasons == {"LU+web": None, "MC+web": "not_created", "PT+web": "not_created"}
    pays = {v["pays"] for v in await _values(space)}
    assert "LU" not in pays and {"MC", "PT"} <= pays
    # LU n'existe plus : il sort de la provenance de A (le fichier disparaît).
    again = (await _import(space, _csv(base))).json()
    assert again["deleted"] == 0


# --- Critère 3 : import partiel (ticket e55c6b19, était « tout ou rien ») -----------------------


async def test_les_lignes_correctes_s_importent_et_les_erreurs_sont_donnees(
    app: FastAPI, space: ApiSpace
) -> None:
    bad = _csv([("LU", "web", "2"), ("FR", "web", "x"), ("LU", "web", "3")])
    answer = await _import(space, bad)
    assert answer.status_code == 200, answer.text
    report = answer.json()
    assert (report["partial"], report["errors"], report["new"]) == (True, 2, 1)
    wheres = {(e["where"], e["code"]) for e in report["error_details"]}
    assert ("ligne 3", "template_conversion") in wheres
    # La clé LU+web deux fois dans le fichier (même code et message que par MCP).
    assert any(
        e["code"] == "values_invalid" and "est déjà présente" in e["message"]
        for e in report["error_details"]
    )
    # LU (ligne 2) écrit ; FR inchangé (sa ligne est en erreur) ; le doublon écarté.
    values = await _values(space)
    assert len(values) == len(VALUES) + 1
    assert {v["pays"]: v["reduction"] for v in values}["LU"] == 2
    [row] = await _journal(app)
    assert row["detail"]["outcome"] == "imported"


async def test_aucune_ligne_valide_refuse(app: FastAPI, space: ApiSpace) -> None:
    refused = await _import(space, _csv([("FR", "web", "x"), ("BE", "web", "y")]))
    assert refused.status_code == 422
    assert refused.json()["error"] == "import_refused"
    assert len(await _values(space)) == len(VALUES)
    [row] = await _journal(app)
    assert row["detail"]["outcome"] == "refused"


async def test_un_lot_non_evalue_refuse_tout_l_import(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket C1 : 450 lignes, le deuxième lot de 200 échoue ; rien n'est écrit, le refus
    nomme `template_evaluation` et son motif ; relancé, l'import écrit tout le fichier."""
    from ossie_studio import jslt_sandbox

    real = jslt_sandbox.run
    calls: list[str] = []

    def run(name: str, args: tuple[Any, ...], seconds: float) -> Any:
        if name == "records":
            calls.append(name)
            if len(calls) == 2:
                raise jslt_sandbox.SandboxError(jslt_sandbox.BUSY)
        return real(name, args, seconds)

    monkeypatch.setattr(jslt_sandbox, "run", run)
    rows = [(f"P{i}", "web", str(i + 1)) for i in range(450)]
    refused = await _import(space, _csv(rows))
    assert refused.status_code == 422, refused.text
    body = refused.json()
    assert body["error"] == "import_refused"
    assert body["error_args"]["report"]["evaluation_failure"] == jslt_sandbox.BUSY
    assert any(
        e["code"] == "template_evaluation" and e["message"] == jslt_sandbox.BUSY
        for e in body["error_args"]["report"]["error_details"]
    )
    assert len(await _values(space)) == len(VALUES)
    monkeypatch.setattr(jslt_sandbox, "run", real)
    done = await _import(space, _csv(rows))
    assert done.status_code == 200, done.text
    assert len(await _values(space)) == len(VALUES) + 450


async def test_fichier_vide_refuse(space: ApiSpace) -> None:
    empty = await _import(space, b"Pays;Canal;Reduction\n")
    assert empty.status_code == 400
    assert empty.json()["error"] == "import_file_empty"


# --- Critère 4 : même fichier deux fois, pas de second changement ----------------------------


async def test_meme_fichier_deux_fois_pas_de_second_changement(space: ApiSpace) -> None:
    first = (await _import(space, TEN)).json()
    second = (await _import(space, TEN)).json()
    assert first["revision"]
    assert second["revision"] is None
    assert (second["new"], second["modified"], second["unchanged"]) == (0, 0, 10)


# --- Critère 5 : web API, CSV puis JSON, authentification, 404 -------------------------------


async def test_web_api_json_meme_resultat(space: ApiSpace) -> None:
    created = await space.client.post(
        _url(space), json={"label": "API", "slug": "api", "format": "json"}
    )
    assert created.status_code == 201
    await space.client.put(
        _url(space, "/api/template"),
        json={"template": '{"pays": $.code.pays, "canal": $.code.canal, "reduction": $.taux}\n'},
    )
    data = [
        {"code": {"pays": "FR", "canal": "web"}, "taux": 2},
        {"code": {"pays": "LU", "canal": "web"}, "taux": 4},
    ]
    done = await space.client.post(
        _url(space, "/api/import"),
        files={"file": ("a.json", json.dumps(data).encode(), "application/json")},
    )
    assert done.status_code == 200, done.text
    assert (done.json()["new"], done.json()["modified"]) == (1, 1)


async def test_sans_authentification_refus(space: ApiSpace, anonymous: AsyncClient) -> None:
    refused = await anonymous.post(
        _url(space, "/fournisseur/import"), files={"file": ("t.csv", TEN, "text/csv")}
    )
    assert refused.status_code == 401


async def test_une_cle_d_api_ne_peut_pas_importer(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Gael : « Les api sur les référentiels sont en lecture seules » — l'import
    se fait à l'écran, par une personne connectée ; une clé d'API, même dotée de
    toutes les lectures des référentiels, est refusée."""
    key = await _key(
        app,
        space.client,
        ["list_documents", "read_document", "read_schema"],
    )
    refused = await anonymous.post(
        _url(space, "/fournisseur/import"),
        files={"file": ("t.csv", TEN, "text/csv")},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert refused.status_code == 401
    assert len(await _values(space)) == len(VALUES)


async def test_import_ou_referentiel_inconnu_404(space: ApiSpace) -> None:
    missing = await space.client.post(
        _url(space, "/inconnu/import"), files={"file": ("t.csv", TEN, "text/csv")}
    )
    assert missing.status_code == 404
    assert missing.json()["error"] == "import_not_found"
    other = await space.client.post(
        f"{space.base}/referentiels/absent/imports/fournisseur/import",
        files={"file": ("t.csv", TEN, "text/csv")},
    )
    assert other.status_code == 404


# --- Critère 6 : branche racine en lecture seule ---------------------------------------------


async def test_racine_en_lecture_seule(app: FastAPI, space: ApiSpace) -> None:
    async with app.state.pool.acquire() as conn:
        root = await db_create_branch(
            conn, uuid.UUID(space.space_id), "main", "main", KIND_CHILD, git_ref="main"
        )
    url = (
        f"/api/spaces/{space.space_id}/branches/{root.id}"
        "/referentiels/degressifs/imports/fournisseur/import"
    )
    forge_edit(
        space,
        {
            model_path("degressifs"): dump_model(MODEL),
            values_path("degressifs"): dump_values(MODEL, VALUES),
            "referentiels/degressifs/imports/fournisseur.yaml": (
                "label: Fournisseur\nformat: csv\nseparator: ';'\n"
            ),
            "referentiels/degressifs/imports/fournisseur.jslt": TEMPLATE,
        },
        ref="main",
    )
    # Bug e7deb2b9 : plus de refus « branche racine » (brouillon de la personne).
    answer = await space.client.post(url, files={"file": ("t.csv", TEN, "text/csv")})
    assert answer.json().get("error") != "branch_root_readonly", answer.text


# --- Critère 7 : journal et date du dernier import -------------------------------------------


async def test_journal_et_date_du_dernier_import(app: FastAPI, space: ApiSpace) -> None:
    before = (await space.client.get(_url(space))).json()["imports"][0]
    assert before["last_import"] is None
    await _import(space, TEN, name="fournisseur-novembre.csv")
    await _import(space, TEN, name="fournisseur-novembre.csv")
    first, second = await _journal(app)
    assert first["actor_label"].endswith(">") or "@" in first["actor_label"]
    assert first["object_label"] == f"degressifs{SEPARATOR}fournisseur"
    assert first["detail"] == {
        "outcome": "imported",
        "deletion": "keep",
        "file": "fournisseur-novembre.csv",
        "lines": 10,
        "new": 3,
        "modified": 2,
        "unchanged": 5,
        "deleted": 0,
        "kept": 0,
        "kept_in_use": 0,
        "errors": 0,
        "tagged": 0,
        "refused": 0,
        "revision": first["detail"]["revision"],
    }
    assert second["detail"]["outcome"] == "unchanged"
    listing = (await space.client.get(_url(space))).json()["imports"][0]
    assert listing["last_import"]
    assert listing["last_import_by"] == first["actor_label"]
    detail = (await space.client.get(_url(space, "/fournisseur"))).json()
    assert detail["last_import"] == listing["last_import"]
    history = (await space.client.get("/api/audit", params={"type": "referentiel_import"})).json()
    assert len(history["events"]) == 2


# --- Fichier d'exemple en attente d'enregistrement (ticket c7610715) ---------------------------


async def test_exemple_en_attente_lu_sans_etre_enregistre(space: ApiSpace) -> None:
    """Un fichier choisi mais pas enregistré : réglages devinés, aperçu, essai (avec
    la stratégie en attente) le lisent ; l'import enregistré n'a pas changé."""
    pending = b"Pays,Canal,Reduction\nLU,web,2\nMC,web,4\n"
    before = (await space.client.get(_url(space, "/fournisseur"))).json()
    detected = await space.client.post(
        _url(space, "/fournisseur/exemple/detection"),
        files={"file": ("n.csv", pending, "text/csv")},
    )
    assert detected.status_code == 200, detected.text
    reading = detected.json()
    assert (reading["separator"], reading["encoding"]) == (",", "utf-8")
    encoded = base64.b64encode(pending).decode()
    preview = await space.client.post(
        _url(space, "/fournisseur/apercu"), json={**reading, "example": encoded}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["count"] == 2
    trial = await space.client.post(
        _url(space, "/fournisseur/essai"),
        json={"template": TEMPLATE, "deletion": "all", "example": encoded, "reading": reading},
    )
    assert trial.status_code == 200, trial.text
    assert (trial.json()["new"], trial.json()["deleted"]) == (2, len(VALUES))
    after = (await space.client.get(_url(space, "/fournisseur"))).json()
    assert (after["example_size"], after["deletion"], after["separator"]) == (
        before["example_size"],
        before["deletion"],
        before["separator"],
    )
    bad = await space.client.post(_url(space, "/fournisseur/apercu"), json={"example": "!!"})
    assert (bad.status_code, bad.json()["error"]) == (400, "import_example_invalid")
