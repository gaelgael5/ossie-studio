"""Page « Liaisons » de la cartographie (ticket 12fd37ad) : ce que permet ArchiMate entre
les types de l'espace (table d'Archi appliquée au type de base, règle effective pour les
types de relation de l'espace) et ce que la cartographie relie réellement (vue de la
personne, brouillon compris)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.rules import allowed_relations
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

PASSWORD = "motdepasse-solide"

TYPES = {
    "application": ("Application", "ApplicationComponent"),
    "processus-metier": ("Processus métier", "BusinessProcess"),
    "acteur": ("Acteur", "BusinessActor"),
    "flux": ("Flux", "Flow"),
    "sert": ("Sert", "Serving"),
    "composition": ("Composition", "Composition"),
    "association": ("Association", "Association"),
}


def _type(title: str, archimate: str, extra: str = "") -> str:
    return f"title: {title}\nx-archimate: {archimate}\ntype: object\n{extra}"


def _object(type_slug: str, key: str, name: str, **ends: str) -> tuple[str, str]:
    text = f"cle: {key}\ntype: {type_slug}\n"
    if ends:
        text += f"source: {ends['source']}\ncible: {ends['cible']}\n"
    return f"cartographie/objets/{type_slug}/{key.lower()}.yaml", text + f"nom: {name}\n"


def _files(**types_extra: str) -> dict[str, str | None]:
    files: dict[str, str | None] = {
        f"cartographie/types/{slug}.schema.yaml": _type(title, arch, types_extra.get(slug, ""))
        for slug, (title, arch) in TYPES.items()
    }
    objects = [
        _object("application", "APP-CRM", "CRM"),
        _object("application", "APP-ERP", "ERP"),
        _object("processus-metier", "PRC-VENTE", "Vente"),
        _object("acteur", "ACT-CLIENT", "Client"),
    ]
    # Cinq flux entre deux applications.
    for i in range(1, 6):
        objects.append(
            _object(
                "flux",
                f"FLX-{i}",
                f"Flux {i}",
                source="application/APP-CRM",
                cible="application/APP-ERP",
            )
        )
    objects.append(
        _object(
            "sert",
            "SRV-CRM-VENTE",
            "Sert la vente",
            source="application/APP-CRM",
            cible="processus-metier/PRC-VENTE",
        )
    )
    files.update(dict(objects))
    return files


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, _files())
    return space


async def _liaisons(space: ApiSpace, client: AsyncClient | None = None) -> dict[str, Any]:
    answer = await (client or space.client).get(f"{space.base}/cartographie/liaisons")
    assert answer.status_code == 200, answer.text
    data: dict[str, Any] = answer.json()
    return data


def _cell(entries: list[dict[str, Any]], source: str, target: str) -> dict[str, Any] | None:
    found = [e for e in entries if e["source"] == source and e["cible"] == target]
    return found[0] if found else None


async def test_axes_types_d_objet_par_libelle(space: ApiSpace) -> None:
    """Les types d'objet sont les axes (par libellé), avec leur couche ; les types de
    relation n'en sont pas : ils sont rangés sous la relation ArchiMate qu'ils spécialisent."""
    data = await _liaisons(space)
    assert [(t["slug"], t["layer"]) for t in data["types"]] == [
        ("acteur", "business"),
        ("application", "application"),
        ("processus-metier", "business"),
    ]
    relations = {r["name"]: r for r in data["relations"]}
    assert len(relations) == 11
    assert relations["Flow"] == {"name": "Flow", "lettre": "f", "types": ["flux"]}
    assert relations["Serving"]["lettre"] == "v" and relations["Serving"]["types"] == ["sert"]
    assert relations["Access"]["types"] == []
    assert [t["slug"] for t in data["relation_types"]] == [
        "association",
        "composition",
        "flux",
        "sert",
    ]


async def test_permises_application_vers_processus_metier(space: ApiSpace) -> None:
    """Critère 1 : la case Application → Processus métier montre les relations que la
    table ArchiMate permet entre ApplicationComponent et BusinessProcess, rien d'autre."""
    data = await _liaisons(space)
    cell = _cell(data["permises"], "application", "processus-metier")
    assert cell is not None
    assert cell["archimate"] == allowed_relations("ApplicationComponent", "BusinessProcess")
    # La table d'Archi (lettres « fortv ») dans l'ordre du catalogue.
    assert cell["archimate"] == ["Realization", "Serving", "Triggering", "Flow", "Association"]
    assert "Composition" not in cell["archimate"] and "Assignment" not in cell["archimate"]
    # Aucun écart : les types de l'espace qui reposent sur ces relations sont utilisables.
    assert cell["desactives"] == [] and cell["ajoutes"] == []


async def test_permises_couples_desactives_et_ajoutes(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    """Un couple désactivé par le type source reste permis par ArchiMate (`desactives`) ;
    un couple ajouté hors ArchiMate apparaît (`ajoutes`), sans changer les relations
    ArchiMate de la case."""
    space = await make_api_space(client, app, tmp_path)
    relations = (
        "x-relations:\n"
        "  desactivees:\n"
        "  - relation: flux\n    cibles: [processus-metier]\n"
        "  ajoutees:\n"
        "  - relation: composition\n    cibles: [processus-metier]\n"
    )
    forge_edit(space, _files(application=relations))
    cell = _cell((await _liaisons(space))["permises"], "application", "processus-metier")
    assert cell is not None
    assert cell["archimate"] == allowed_relations("ApplicationComponent", "BusinessProcess")
    assert cell["desactives"] == ["flux"]
    assert cell["ajoutes"] == ["composition"]


async def test_reliees_cinq_flux_entre_applications(space: ApiSpace) -> None:
    """Critère 2 : 5 flux entre deux applications → la case Application → Application
    compte « Flux 5 », avec les 5 relations (source, relation, cible)."""
    data = await _liaisons(space)
    cell = _cell(data["reliees"], "application", "application")
    assert cell is not None
    [flux] = cell["types"]
    assert flux["slug"] == "flux" and len(flux["relations"]) == 5
    assert cell["non_permises"] == 0
    first = flux["relations"][0]
    assert first["source"] == {
        "ref": "application/APP-CRM",
        "key": "APP-CRM",
        "name": "CRM",
        "type": "application",
    }
    assert first["cible"]["ref"] == "application/APP-ERP"
    assert first["permise"] is True
    assert sorted(r["key"] for r in flux["relations"]) == [f"FLX-{i}" for i in range(1, 6)]
    served = _cell(data["reliees"], "application", "processus-metier")
    assert served is not None and [t["slug"] for t in served["types"]] == ["sert"]
    # Un couple sans relation n'est pas rendu.
    assert _cell(data["reliees"], "acteur", "application") is None


async def test_reliees_relation_non_permise_signalee(space: ApiSpace) -> None:
    """Critère 3 : une relation que les règles ne permettent pas (composition d'un acteur
    vers un processus) est comptée dans sa case, qui la signale."""
    path, text = _object(
        "composition",
        "CMP-X",
        "Composition fautive",
        source="acteur/ACT-CLIENT",
        cible="processus-metier/PRC-VENTE",
    )
    forge_edit(space, {path: text})
    cell = _cell((await _liaisons(space))["reliees"], "acteur", "processus-metier")
    assert cell is not None and cell["non_permises"] == 1
    [composition] = cell["types"]
    assert composition["slug"] == "composition"
    assert composition["relations"][0]["permise"] is False


async def test_reliees_voit_le_brouillon(space: ApiSpace) -> None:
    """La vue courante, brouillon compris : une relation créée dans le brouillon compte."""
    created = await space.client.post(
        f"{space.base}/cartographie/objets",
        json={
            "key": "FLX-6",
            "type": "flux",
            "name": "Flux 6",
            "source": "application/APP-ERP",
            "target": "application/APP-CRM",
        },
    )
    assert created.status_code == 201, created.text
    cell = _cell((await _liaisons(space))["reliees"], "application", "application")
    assert cell is not None and len(cell["types"][0]["relations"]) == 6


async def test_relation_vers_une_relation_hors_matrice(space: ApiSpace) -> None:
    """Une association d'un acteur vers un flux n'a pas de case (un type de relation
    n'est pas un axe) : elle est rendue à part."""
    path, text = _object(
        "association",
        "ASS-X",
        "Suit le flux",
        source="acteur/ACT-CLIENT",
        cible="flux/FLX-1",
    )
    forge_edit(space, {path: text})
    data = await _liaisons(space)
    assert [r["key"] for r in data["hors_matrice"]] == ["ASS-X"]
    assert data["hors_matrice"][0]["cible"]["type"] == "flux"


async def test_espace_sans_type(app: FastAPI, client: AsyncClient, tmp_path: Path) -> None:
    space = await make_api_space(client, app, tmp_path)
    data = await _liaisons(space)
    assert data["types"] == [] and data["permises"] == [] and data["reliees"] == []
    assert len(data["relations"]) == 11


async def test_lecture_avec_cartographie_lire(app: FastAPI, space: ApiSpace) -> None:
    """Critère : la page se lit avec « Cartographie : lire », pas sans."""
    await create_plain_user(app, "ana@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur-carto', '{spaces:read,cartographie:read}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, reader)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ana:
        await login(ana, "ana@example.org", PASSWORD)
        data = await _liaisons(space, ana)
        assert len(data["types"]) == 3
        async with app.state.pool.acquire() as conn:
            await conn.execute(
                "UPDATE profiles SET capabilities = '{spaces:read}' WHERE id = $1", reader
            )
        denied = await ana.get(f"{space.base}/cartographie/liaisons")
        assert denied.status_code == 403
