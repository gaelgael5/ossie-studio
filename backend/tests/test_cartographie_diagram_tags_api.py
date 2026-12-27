"""Routes des tags d'un modèle ArchiMate et d'une séquence (ticket ee5256c9), d'un
processus BPMN et d'une décision DMN (ticket 7658c23f) : lire et remplacer dans le brouillon,
refus nommé d'un tag inconnu, lecture seule sans le droit de modifier le diagramme, et
l'enregistrement de l'éditeur qui ne les retire pas.

Une boutique en ligne : la vue applicative des tests des modèles, un passage de commande."""

from __future__ import annotations

import uuid

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.decision import new_decision_xml
from ossie_studio.cartographie.decision import with_tags as decision_with_tags
from ossie_studio.cartographie.process import new_process_xml
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, git
from tests.test_cartographie_models import space  # noqa: F401 — même espace que les modèles

SLUG = "boutique-applicatif"
KEY = "SEQ-COMMANDE"
PASSWORD = "Motdepasse-tags-1"
_FILES = {
    "governance/tags/finance.yaml": "id: finance\n",
    "governance/tags/catalogue.yaml": "id: catalogue\n",
    "cartographie/sequences/seq-commande.mmd": (
        "sequenceDiagram\n  participant C as Client\n  participant B as Boutique\n"
        "  C->>B: Payer le panier\n"
    ),
    "cartographie/sequences/seq-commande.extend.yaml": "version: 1\nnom: Passage de commande\n",
    "cartographie/processus/prc-panier.bpmn": new_process_xml("PRC-PANIER", "Vente d'un panier"),
    "cartographie/decisions/dmn-livraison.dmn": new_decision_xml("DMN-LIVRAISON", "Frais de port"),
}


def _carto(target: ApiSpace) -> str:
    return f"{target.base}/cartographie"


async def test_tags_du_modele(space: ApiSpace) -> None:  # noqa: F811
    forge_edit(space, _FILES)
    url = f"{_carto(space)}/modeles/{SLUG}/tags"
    first = await space.client.get(url)
    assert first.status_code == 200, first.text
    assert first.json() == {"tags": [], "vocabulary": ["catalogue", "finance"]}
    saved = await space.client.put(url, json={"tags": ["finance"]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["tags"] == [{"tag": "finance", "known": True}]
    assert (await space.client.get(url)).json()["tags"] == [{"tag": "finance", "known": True}]
    refused = await space.client.put(url, json={"tags": ["inconnu"]})
    assert refused.status_code == 400
    assert refused.json()["error"] == "carto_diagram_tag_unknown"
    assert refused.json()["error_args"]["tag"] == "inconnu"
    # Rien n'est écrit : le tag posé avant est toujours là.
    assert (await space.client.get(url)).json()["tags"] == [{"tag": "finance", "known": True}]
    cleared = await space.client.put(url, json={"tags": []})
    assert cleared.json()["tags"] == []
    missing = await space.client.get(f"{_carto(space)}/modeles/absent/tags")
    assert (missing.status_code, missing.json()["error"]) == (404, "carto_model_not_found")


async def test_tags_de_la_sequence_gardes_par_l_editeur(space: ApiSpace) -> None:  # noqa: F811
    forge_edit(space, _FILES)
    url = f"{_carto(space)}/sequences/{KEY}/tags"
    saved = await space.client.put(url, json={"tags": ["Catalogue"]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["tags"] == [{"tag": "catalogue", "known": True}]
    # L'éditeur enregistre une annexe ouverte avant le tag (sans lui, ou avec un ancien) :
    # le tag posé reste.
    for extend in ({"version": 1, "nom": "Commande"}, {"version": 1, "tags": []}):
        body = {"mermaid": _FILES["cartographie/sequences/seq-commande.mmd"], "extend": extend}
        written = await space.client.put(f"{_carto(space)}/sequences/{KEY}", json=body)
        assert written.status_code == 200, written.text
        assert (await space.client.get(url)).json()["tags"] == [{"tag": "catalogue", "known": True}]
    missing = await space.client.put(f"{_carto(space)}/sequences/SEQ-ABSENTE/tags", json={})
    assert (missing.status_code, missing.json()["error"]) == (404, "carto_sequence_not_found")


async def test_lecture_seule_sans_le_droit_d_ecrire(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    forge_edit(space, _FILES)
    await create_plain_user(app, "lecteur@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'lecteur@example.org'")
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur-tags', '{spaces:read,cartographie:read}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, reader)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as reader:
        await login(reader, "lecteur@example.org", PASSWORD)
        for url in (
            f"{_carto(space)}/modeles/{SLUG}/tags",
            f"{_carto(space)}/sequences/{KEY}/tags",
            f"{_carto(space)}/processus/PRC-PANIER/tags",
            f"{_carto(space)}/decisions/DMN-LIVRAISON/tags",
        ):
            assert (await reader.get(url)).status_code == 200
            assert (await reader.put(url, json={"tags": ["finance"]})).status_code == 403


async def test_tags_du_processus_et_de_la_decision(space: ApiSpace) -> None:  # noqa: F811
    """Ticket 7658c23f : mêmes formes et mêmes refus que pour un modèle ; l'éditeur qui
    enregistre un XML sans les tags (urban-bpmn) ou avec un ancien état (urban-dmn) ne les
    change pas."""
    forge_edit(space, _FILES)
    for kind, key, path in (
        ("processus", "PRC-PANIER", "cartographie/processus/prc-panier.bpmn"),
        ("decisions", "DMN-LIVRAISON", "cartographie/decisions/dmn-livraison.dmn"),
    ):
        url = f"{_carto(space)}/{kind}/{key}/tags"
        first = await space.client.get(url)
        assert first.status_code == 200, first.text
        assert first.json() == {"tags": [], "vocabulary": ["catalogue", "finance"]}
        saved = await space.client.put(url, json={"tags": ["Finance"]})
        assert saved.status_code == 200, saved.text
        assert saved.json()["tags"] == [{"tag": "finance", "known": True}]
        refused = await space.client.put(url, json={"tags": ["inconnu"]})
        assert (refused.status_code, refused.json()["error"]) == (400, "carto_diagram_tag_unknown")
        opened = _FILES[path]
        stale = decision_with_tags(opened, ("catalogue",)) if kind == "decisions" else opened
        for content in (opened, stale):
            written = await space.client.put(
                f"{_carto(space)}/{kind}/{key}", json={"content": content}
            )
            assert written.status_code == 200, written.text
            assert (await space.client.get(url)).json()["tags"] == [
                {"tag": "finance", "known": True}
            ]
        assert (await space.client.put(url, json={"tags": []})).json()["tags"] == []
        missing = await space.client.get(f"{_carto(space)}/{kind}/ABSENT/tags")
        assert missing.status_code == 404


def _forge_bytes(target: ApiSpace, rel: str, content: bytes) -> None:
    """Comme `forge_edit`, pour des octets que le texte ne porte pas (non UTF-8)."""
    clone = target.tmp / f"forge-{uuid.uuid4().hex[:6]}"
    origin = target.url.removeprefix("file://")
    git(target.tmp, "clone", "-q", "-b", "work/principale", origin, str(clone))
    (clone / rel).parent.mkdir(parents=True, exist_ok=True)
    (clone / rel).write_bytes(content)
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "forge")
    git(clone, "push", "-q", "origin", "work/principale")


async def test_tags_d_un_modele_illisible_refus_nomme(space: ApiSpace) -> None:  # noqa: F811
    """Ticket D1 (epic 0dcc66bc) : un modèle poussé illisible ; lire ou poser ses tags est un
    refus nommé, jamais une erreur 500, et rien n'est écrit."""
    forge_edit(space, _FILES)
    for name, content in (
        ("yaml-faux", b"nom: [oups\n"),
        ("liste", b"- a\n- b\n"),
        ("non-utf8", b"nom: caf\xe9\n"),
    ):
        rel = f"cartographie/modeles/{name}.modele.yaml"
        _forge_bytes(space, rel, content)
        url = f"{_carto(space)}/modeles/{name}/tags"
        read = await space.client.get(url)
        refused = (400, "carto_model_unreadable")
        assert (read.status_code, read.json()["error"]) == refused, read.text
        saved = await space.client.put(url, json={"tags": ["finance"]})
        assert (saved.status_code, saved.json()["error"]) == refused, saved.text
        again = await space.client.get(url)
        assert again.json()["error"] == "carto_model_unreadable"
