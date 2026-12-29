"""Styles de couleur (Gael, 28/12/2026) : réglage global, et style d'un espace.

Les cas de lisibilité sont ceux de l'écran (`frontend/src/colorStyleCases.json`, relus par
`frontend/src/colorStyle.test.ts`) : les deux côtés refusent les mêmes styles."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.app_settings import color_styles
from ossie_studio.app_settings.color_styles import ColorStyleError
from tests.conftest import bootstrap_admin, db_fetch
from tests.test_space_user_rights import _as, _grant, _person, _profile, _space

_CASES: list[dict[str, Any]] = json.loads(
    (Path(__file__).resolve().parents[2] / "frontend" / "src" / "colorStyleCases.json").read_text(
        encoding="utf-8"
    )
)["styles"]
_SEEDS = ["Bleu et jaune", "Bleu nuit", "Brique", "Prune"]
STYLES = "/api/settings/color-styles"
SAGE = {"name": "Sauge", "bar": "#22332a", "accent": "#a7d7b8", "button": "#2f6b4a"}


@pytest.mark.parametrize("case", _CASES, ids=[c["name"] or repr(c["name"]) for c in _CASES])
def test_les_cas_partages_avec_l_ecran(case: dict[str, Any]) -> None:
    values = (case["name"], case["bar"], case["accent"], case["button"])
    if case["problems"]:
        with pytest.raises(ColorStyleError) as refused:
            color_styles.check(*values)
        assert sorted(refused.value.fields) == sorted(case["problems"])
    else:
        assert color_styles.check(*values) == values


def test_un_style_est_mis_au_propre() -> None:
    assert color_styles.check("  Bleu   et jaune ", " #003DA6 ", "#FCC900", "#003da6\n") == (
        "Bleu et jaune",
        "#003da6",
        "#fcc900",
        "#003da6",
    )


async def _audit(app: FastAPI, object_type: str) -> list[tuple[str, str, dict[str, Any]]]:
    rows = await db_fetch(
        app,
        "SELECT action, object_label, detail FROM audit_log WHERE object_type = $1 ORDER BY id",
        object_type,
    )
    return [(r["action"], r["object_label"], r["detail"]) for r in rows]


async def _styles(client: AsyncClient) -> dict[str, dict[str, Any]]:
    response = await client.get(STYLES)
    assert response.status_code == 200, response.text
    return {style["name"]: style for style in response.json()["styles"]}


async def _space_style(client: AsyncClient, space_id: uuid.UUID) -> Any:
    spaces = (await client.get("/api/spaces")).json()["spaces"]
    return next(s for s in spaces if s["id"] == str(space_id))["color_style"]


# --- Réglages ---------------------------------------------------------------------------


async def test_les_styles_fournis_sont_des_styles_comme_les_autres(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    styles = await _styles(client)
    assert list(styles) == _SEEDS
    for style in styles.values():  # chacun passe la règle imposée à une saisie
        color_styles.check(style["name"], style["bar"], style["accent"], style["button"])
    assert (await client.delete(f"{STYLES}/{styles['Brique']['id']}")).status_code == 204
    assert list(await _styles(client)) == ["Bleu et jaune", "Bleu nuit", "Prune"]


async def test_creer_modifier_supprimer_et_leur_trace(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    created = await client.post(STYLES, json={**SAGE, "bar": "#22332A"})
    assert created.status_code == 201, created.text
    style_id = created.json()["id"]
    assert created.json() == {**SAGE, "id": style_id}
    renamed = {**SAGE, "name": "Sauge claire", "accent": "#c9ecd5"}
    assert (await client.put(f"{STYLES}/{style_id}", json=renamed)).json() == {
        **renamed,
        "id": style_id,
    }
    # Rien de changé : pas de ligne au journal.
    assert (await client.put(f"{STYLES}/{style_id}", json=renamed)).status_code == 200
    assert (await client.delete(f"{STYLES}/{style_id}")).status_code == 204
    assert "Sauge claire" not in await _styles(client)
    audit = await _audit(app, "color_style")
    assert [(action, label) for action, label, _ in audit] == [
        ("created", "Sauge"),
        ("updated", "Sauge claire"),
        ("deleted", "Sauge claire"),
    ]
    assert audit[1][2] == {
        "colors": ["bar=#22332a", "accent=#c9ecd5", "button=#2f6b4a"],
        "previous": ["bar=#22332a", "accent=#a7d7b8", "button=#2f6b4a"],
        "previous_name": "Sauge",
    }
    listed = await client.get("/api/audit?type=color_style")
    assert listed.status_code == 200, listed.text


async def test_un_style_refuse_n_est_pas_enregistre(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    for body, fields in (
        ({**SAGE, "button": "#fcc900"}, ["button_unreadable"]),
        ({**SAGE, "accent": "#22332a"}, ["accent_unreadable"]),
        ({**SAGE, "bar": "vert"}, ["bar_invalid"]),
        ({**SAGE, "name": " "}, ["name_required"]),
        ({**SAGE, "name": "BLEU nuit"}, ["name_taken"]),
        ({}, ["name_required", "bar_invalid", "accent_invalid", "button_invalid"]),
    ):
        refused = await client.post(STYLES, json=body)
        assert (refused.status_code, refused.json()) == (
            400,
            {"error": "color_style_invalid", "error_args": {"fields": fields}},
        )
    assert list(await _styles(client)) == _SEEDS
    prune = (await _styles(client))["Prune"]
    taken = await client.put(f"{STYLES}/{prune['id']}", json={**SAGE, "name": "brique"})
    assert taken.json()["error_args"]["fields"] == ["name_taken"]
    # Le nom d'un style ne se dispute pas à lui-même.
    kept = await client.put(f"{STYLES}/{prune['id']}", json={**SAGE, "name": "PRUNE"})
    assert kept.status_code == 200, kept.text
    assert [a for a, _, _ in await _audit(app, "color_style")] == ["updated"]


async def test_un_style_absent(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    missing = f"{STYLES}/{uuid.uuid4()}"
    for response in (await client.put(missing, json=SAGE), await client.delete(missing)):
        assert (response.status_code, response.json()["error"]) == (404, "color_style_not_found")
    assert await _audit(app, "color_style") == []


async def test_lire_les_reglages_ne_permet_pas_d_ecrire(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    prune = (await _styles(client))["Prune"]["id"]
    await _person(app, "lea@x.org", await _profile(app, "Lecture", ["settings:read"]))
    await _person(app, "max@x.org", await _profile(app, "Rien", []))
    async with _as(app, "lea@x.org") as lea:
        assert list(await _styles(lea)) == _SEEDS
        for refused in (
            await lea.post(STYLES, json=SAGE),
            await lea.put(f"{STYLES}/{prune}", json=SAGE),
            await lea.delete(f"{STYLES}/{prune}"),
        ):
            assert refused.status_code == 403
    async with _as(app, "max@x.org") as visitor:
        assert (await visitor.get(STYLES)).status_code == 403


# --- Style d'un espace ------------------------------------------------------------------


async def test_l_administrateur_d_un_espace_choisit_et_tout_l_espace_le_voit(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    styles = await _styles(client)
    lecteur = await _profile(app, "Lecteur", ["spaces:read"])
    ana = await _person(app, "ana@x.org", lecteur)
    await _person(app, "bob@x.org", lecteur)
    romans, essais = await _space(app, "romans"), await _space(app, "essais")
    await _grant(app, romans, ana, "spaces:admin")
    chosen = {k: styles["Bleu et jaune"][k] for k in ("id", "name", "bar", "accent", "button")}
    async with _as(app, "ana@x.org") as admin_espace, _as(app, "bob@x.org") as bob:
        # Sans droit de lire les réglages, elle voit les styles à choisir.
        offered = await admin_espace.get(f"/api/spaces/{romans}/color-style")
        assert [s["name"] for s in offered.json()["styles"]] == _SEEDS
        assert offered.json()["style_id"] is None
        put = await admin_espace.put(
            f"/api/spaces/{romans}/color-style", json={"style_id": chosen["id"]}
        )
        assert (put.status_code, put.json()["style_id"]) == (200, chosen["id"])
        assert await _space_style(bob, romans) == chosen
        assert await _space_style(bob, essais) is None
        # Ni l'autre espace, ni une personne qui n'administre pas celui-ci.
        for refused in (
            await admin_espace.put(
                f"/api/spaces/{essais}/color-style", json={"style_id": chosen["id"]}
            ),
            await admin_espace.get(f"/api/spaces/{essais}/color-style"),
            await bob.put(f"/api/spaces/{romans}/color-style", json={"style_id": None}),
            await bob.get(f"/api/spaces/{romans}/color-style"),
        ):
            assert refused.status_code == 403
        # Le même choix ne laisse pas de seconde ligne ; revenir aux couleurs d'Ossie, si.
        for style_id in (chosen["id"], None):
            again = await admin_espace.put(
                f"/api/spaces/{romans}/color-style", json={"style_id": style_id}
            )
            assert again.status_code == 200, again.text
        assert await _space_style(bob, romans) is None
    assert await _audit(app, "space") == [
        ("updated", "romans", {"color_style": "Bleu et jaune", "previous_color_style": ""}),
        ("updated", "romans", {"color_style": "", "previous_color_style": "Bleu et jaune"}),
    ]


async def test_choix_impossible(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    romans = await _space(app, "romans")
    unknown = await client.put(
        f"/api/spaces/{romans}/color-style", json={"style_id": str(uuid.uuid4())}
    )
    assert (unknown.status_code, unknown.json()["error"]) == (404, "color_style_not_found")
    # Un corps sans choix n'efface pas le style en place.
    assert (await client.put(f"/api/spaces/{romans}/color-style", json={})).status_code == 422
    nowhere = f"/api/spaces/{uuid.uuid4()}/color-style"
    for response in (await client.get(nowhere), await client.put(nowhere, json={"style_id": None})):
        assert (response.status_code, response.json()["error"]) == (404, "space_not_found")
    assert await _audit(app, "space") == []


async def test_supprimer_un_style_rend_a_l_espace_les_couleurs_d_ossie(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    prune = (await _styles(client))["Prune"]
    romans = await _space(app, "romans")
    await client.put(f"/api/spaces/{romans}/color-style", json={"style_id": prune["id"]})
    # Un style modifié change aussitôt pour ses espaces.
    await client.put(f"{STYLES}/{prune['id']}", json=SAGE)
    assert (await _space_style(client, romans))["bar"] == SAGE["bar"]
    assert (await _styles(client))["Sauge"]["spaces"] == ["romans"]
    assert (await client.delete(f"{STYLES}/{prune['id']}")).status_code == 204
    assert await _space_style(client, romans) is None


async def test_un_espace_invisible_est_compte_pas_nomme(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    prune = (await _styles(client))["Prune"]
    assert (prune["spaces"], prune["hidden_spaces"]) == ([], 0)
    for name in ("romans", "Essais"):
        await client.put(
            f"/api/spaces/{await _space(app, name)}/color-style", json={"style_id": prune["id"]}
        )
    assert (await _styles(client))["Prune"]["spaces"] == ["Essais", "romans"]
    await _person(app, "lea@x.org", await _profile(app, "Lecture", ["settings:read"]))
    async with _as(app, "lea@x.org") as lea:
        seen = (await _styles(lea))["Prune"]
        assert (seen["spaces"], seen["hidden_spaces"]) == ([], 2)
