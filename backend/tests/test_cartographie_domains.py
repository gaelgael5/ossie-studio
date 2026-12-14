"""Les domaines de la cartographie (enabler docflow c3d55735, epic f2143af8).

Décisions de Gael (13/12/2026) : une liste de domaines propre à la cartographie, un seul
domaine par élément ; un fichier par domaine sous `cartographie/domaines/`, côté domaine,
comme un thème ; les fichiers des éléments ne sont jamais touchés.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.decision import new_decision_xml
from ossie_studio.cartographie.domains import create_domain, domain_placement, place, read_domains
from ossie_studio.cartographie.process import new_process_xml
from ossie_studio.themes.format import Reference
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

PASSWORD = "motdepasse-solide"
LOGISTIQUE = "cartographie/domaines/logistique.yaml"
ALERTES = "cartographie/domaines/alertes.yaml"

MODEL_FILE = "cartographie/modeles/vue-client.modele.yaml"
ELEMENTS: dict[str, str | None] = {
    MODEL_FILE: "id: vue-client\nnom: Vue client\n",
    "cartographie/sequences/seq-commande.mmd": "sequenceDiagram\n  A->>B: commande\n",
    "cartographie/sequences/seq-commande.extend.yaml": "version: 1\nnom: Passer commande\n",
    "cartographie/processus/prc-prise-commande.bpmn": new_process_xml(
        "PRC-PRISE-COMMANDE", "Prise de commande"
    ),
    "cartographie/decisions/dmn-remise.dmn": new_decision_xml("DMN-REMISE", "Remise client"),
}
MODEL = {"type": "carto_modele", "id": "vue-client"}
SEQ = {"type": "sequence", "id": "SEQ-COMMANDE"}
PRC = {"type": "processus", "id": "PRC-PRISE-COMMANDE"}
DMN = {"type": "decision", "id": "DMN-REMISE"}
ZERO = {"carto_modele": 0, "sequence": 0, "processus": 0, "decision": 0}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/domaines{rest}"


async def _create(space: ApiSpace, slug: str, label: str, description: str = "") -> Any:
    return await space.client.post(
        _url(space), json={"slug": slug, "label": label, "description": description}
    )


async def _place(space: ApiSpace, element: dict[str, str], domain: str | None) -> Any:
    return await space.client.put(
        _url(space, "/-/rattachement"), json={**element, "domain": domain}
    )


async def _domains_of_lists(space: ApiSpace) -> dict[str, str | None]:
    """Le champ `domain` des quatre listes, par référence `type:id`."""
    out: dict[str, str | None] = {}
    for path, field, kind, ident in (
        ("/cartographie/modeles", "models", "carto_modele", "slug"),
        ("/cartographie/sequences", "sequences", "sequence", "key"),
        ("/cartographie/processus", "processes", "processus", "key"),
        ("/cartographie/decisions", "decisions", "decision", "key"),
    ):
        listed = await space.client.get(f"{space.base}{path}")
        assert listed.status_code == 200, listed.text
        for item in listed.json()[field]:
            out[f"{kind}:{item[ident]}"] = item["domain"]
    return out


async def _draft(space: ApiSpace) -> dict[str, str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"]: o["state"] for o in draft["objects"]}


async def test_espace_sans_domaine(space: ApiSpace) -> None:
    """Critère 7 : sans `cartographie/domaines/`, aucun domaine, tout `domain: null`."""
    forge_edit(space, ELEMENTS)
    listed = await space.client.get(_url(space))
    assert (listed.status_code, listed.json()) == (200, {"domains": [], "problems": []})
    assert await _domains_of_lists(space) == {
        "carto_modele:vue-client": None,
        "sequence:SEQ-COMMANDE": None,
        "processus:PRC-PRISE-COMMANDE": None,
        "decision:DMN-REMISE": None,
    }


async def test_creer_ranger_deplacer_sortir(space: ApiSpace) -> None:
    """Critères 1, 2, 3 : créer, ranger, changer de domaine (un seul à la fois), sortir."""
    forge_edit(space, ELEMENTS)
    created = await _create(space, "logistique", " Logistique ", " Le cycle de vie des commandes. ")
    assert created.status_code == 201, created.text
    assert {k: v for k, v in created.json().items() if k != "revision"} == {
        "slug": "logistique",
        "label": "Logistique",
        "description": "Le cycle de vie des commandes.",
        "path": LOGISTIQUE,
        "counts": ZERO,
    }
    assert (await _create(space, "alertes", "Alertes")).status_code == 201
    listed = (await space.client.get(_url(space))).json()
    assert [d["slug"] for d in listed["domains"]] == ["alertes", "logistique"]  # par libellé

    for element in (MODEL, SEQ, PRC, DMN):
        placed = await _place(space, element, "logistique")
        assert placed.status_code == 200, placed.text
    logistique = next(d for d in placed.json()["domains"] if d["slug"] == "logistique")
    assert logistique["counts"] == {"carto_modele": 1, "sequence": 1, "processus": 1, "decision": 1}
    assert set((await _domains_of_lists(space)).values()) == {"logistique"}

    # Le modèle passe dans « Alertes » : il quitte « Logistique », dans la même écriture.
    assert (await _place(space, MODEL, "alertes")).status_code == 200
    lists = await _domains_of_lists(space)
    assert lists["carto_modele:vue-client"] == "alertes"
    assert lists["sequence:SEQ-COMMANDE"] == "logistique"

    # Sorti de tout domaine.
    assert (await _place(space, MODEL, None)).status_code == 200
    assert (await _domains_of_lists(space))["carto_modele:vue-client"] is None

    # Les fichiers des éléments ne sont jamais touchés ; seuls ceux des domaines changent.
    assert await _draft(space) == {LOGISTIQUE: "created", ALERTES: "created"}
    # La validation avant publication ne dit rien des fichiers de domaine (le faux modèle de
    # ce test, minimal, a ses propres erreurs : elles ne concernent que lui).
    validation = await space.client.get(f"{space.base}/draft/validation")
    assert validation.status_code == 200, validation.text
    entries = validation.json()["entries"]
    assert not [e for e in entries if e["path"].startswith("cartographie/domaines/")]


async def test_refus(space: ApiSpace) -> None:
    """Critère 4 : slug invalide ou pris, libellé vide ou trop long, élément introuvable,
    genre qui ne se range pas, domaine inconnu."""
    forge_edit(space, ELEMENTS)
    assert (await _create(space, "logistique", "Logistique")).status_code == 201
    taken = await _create(space, "logistique", "Autre")
    assert (taken.status_code, taken.json()["error"]) == (409, "carto_domain_slug_taken")
    for slug, label, code in (
        ("Logistique Bis", "Logistique", "carto_domain_slug_invalid"),
        ("autre", "  ", "carto_domain_label_missing"),
        ("autre", "x" * 201, "carto_domain_label_too_long"),
    ):
        refused = await _create(space, slug, label)
        assert (refused.status_code, refused.json()["error"]) == (422, code)
    unknown = await _place(space, MODEL, "absent")
    assert (unknown.status_code, unknown.json()["error"]) == (404, "carto_domain_not_found")
    missing = await _place(space, {"type": "sequence", "id": "SEQ-ABSENTE"}, "logistique")
    assert (missing.status_code, missing.json()["error"]) == (422, "carto_domain_member_missing")
    objet = await _place(space, {"type": "carto_objet", "id": "application/APP-CRM"}, "logistique")
    assert (objet.status_code, objet.json()["error"]) == (422, "carto_domain_member_invalid")
    renamed = await space.client.put(_url(space, "/absent"), json={"label": "X"})
    assert (renamed.status_code, renamed.json()["error"]) == (404, "carto_domain_not_found")


async def test_renommer_et_supprimer(space: ApiSpace) -> None:
    """Critère 5 : supprimer un domaine rend ses éléments « sans domaine » sans les toucher ;
    renommer change le libellé, pas le slug."""
    forge_edit(space, ELEMENTS)
    assert (await _create(space, "logistique", "Logistique")).status_code == 201
    assert (await _place(space, MODEL, "logistique")).status_code == 200
    renamed = await space.client.put(_url(space, "/logistique"), json={"label": "Commandes"})
    assert (renamed.status_code, renamed.json()["slug"], renamed.json()["label"]) == (
        200,
        "logistique",
        "Commandes",
    )
    assert (await space.client.delete(_url(space, "/logistique"))).status_code == 204
    assert (await _domains_of_lists(space))["carto_modele:vue-client"] is None
    assert MODEL_FILE not in await _draft(space)


async def test_fichiers_ecrits_a_la_main(space: ApiSpace) -> None:
    """Critère 6 : un élément rangé deux fois, un membre disparu, un membre d'un genre qui ne
    se range pas, un fichier illisible : signalés, les listes restent lisibles."""
    forge_edit(
        space,
        {
            **ELEMENTS,
            LOGISTIQUE: (
                "libelle: Logistique\nmembres:\n- type: carto_modele\n  id: vue-client\n"
                "- type: sequence\n  id: SEQ-DISPARUE\n- type: carto_objet\n  id: application/X\n"
            ),
            ALERTES: "libelle: Alertes\nmembres:\n- type: carto_modele\n  id: vue-client\n",
            "cartographie/domaines/casse.yaml": "libelle: [non ferme\n",
        },
    )
    listed = (await space.client.get(_url(space))).json()
    assert [d["slug"] for d in listed["domains"]] == ["alertes", "logistique"]
    codes = sorted(p["code"] for p in listed["problems"])
    assert codes == [
        "carto_domain_member_invalid",
        "carto_domain_member_missing",
        "carto_domain_member_twice",
        "carto_domain_unreadable",
    ]
    # Rangé deux fois : montré dans le premier par ordre de slug.
    assert (await _domains_of_lists(space))["carto_modele:vue-client"] == "alertes"


async def test_le_lecteur_de_la_cartographie_ignore_les_domaines(space: ApiSpace) -> None:
    """Critère 8 : un fichier sous `cartographie/domaines/` n'est ni un type ni un objet."""
    forge_edit(space, {**ELEMENTS, LOGISTIQUE: "libelle: Logistique\nmembres: []\n"})
    types = await space.client.get(f"{space.base}/cartographie/types")
    assert types.status_code == 200, types.text
    assert "domaines" not in types.text
    objects = await space.client.get(f"{space.base}/cartographie/objets")
    assert objects.status_code == 200, objects.text
    assert "logistique" not in objects.text


def test_fichier_du_domaine_memes_membres_memes_octets(tmp_path: Path) -> None:
    """Les membres sont rangés par genre (modèles, séquences, processus, décisions), puis
    par identité, quel que soit l'ordre des rangements."""
    for path, text in ELEMENTS.items():
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text or "", encoding="utf-8")
    create_domain(tmp_path, "logistique", " Logistique ", " Le cycle de vie des commandes. ")
    create_domain(tmp_path, "alertes", "Alertes")
    for element in (DMN, PRC, SEQ, MODEL):
        place(tmp_path, Reference(element["type"], element["id"]), "logistique")
    place(tmp_path, Reference("carto_modele", "vue-client"), "alertes")
    assert (tmp_path / LOGISTIQUE).read_text(encoding="utf-8") == (
        "libelle: Logistique\ndescription: Le cycle de vie des commandes.\nmembres:\n"
        "- type: sequence\n  id: SEQ-COMMANDE\n"
        "- type: processus\n  id: PRC-PRISE-COMMANDE\n"
        "- type: decision\n  id: DMN-REMISE\n"
    )
    assert (tmp_path / ALERTES).read_text(encoding="utf-8") == (
        "libelle: Alertes\nmembres:\n- type: carto_modele\n  id: vue-client\n"
    )


def test_rangement_lu_sans_verifier_l_existence(tmp_path: Path) -> None:
    folder = tmp_path / "cartographie" / "domaines"
    folder.mkdir(parents=True)
    (folder / "b.yaml").write_text("libelle: B\nmembres:\n- type: sequence\n  id: SEQ-X\n")
    (folder / "a.yaml").write_text("libelle: A\nmembres:\n- type: sequence\n  id: SEQ-X\n")
    assert domain_placement(tmp_path) == {Reference("sequence", "SEQ-X"): "a"}
    assert [p.code for p in read_domains(tmp_path).problems] == [
        "carto_domain_member_missing",
        "carto_domain_member_missing",
        "carto_domain_member_twice",
    ]


async def _as(app: FastAPI, email: str, capabilities: list[str]) -> AsyncClient:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            email,
            capabilities,
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, profile)
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await login(client, email, PASSWORD)
    return client


async def test_droits(app: FastAPI, space: ApiSpace) -> None:
    """Critère 9 : `cartographie:read` lit ; sans `cartographie:write`, rien ne s'écrit."""
    forge_edit(space, {**ELEMENTS, LOGISTIQUE: "libelle: Logistique\nmembres: []\n"})
    reader = await _as(app, "ana@example.org", ["spaces:read", "cartographie:read"])
    try:
        assert (await reader.get(_url(space))).status_code == 200
        for call in (
            reader.post(_url(space), json={"slug": "x", "label": "X"}),
            reader.put(_url(space, "/logistique"), json={"label": "X"}),
            reader.delete(_url(space, "/logistique")),
            reader.put(_url(space, "/-/rattachement"), json={**MODEL, "domain": "logistique"}),
        ):
            assert (await call).status_code == 403
    finally:
        await reader.aclose()
    outsider = await _as(app, "bob@example.org", ["spaces:read"])
    try:
        assert (await outsider.get(_url(space))).status_code == 403
    finally:
        await outsider.aclose()
