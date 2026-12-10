"""Abandonner une publication supprime les images recalculées pour elle (ticket b4fdd01b,
décision de Gael du 10 décembre 2026 : « une PR abandonnée supprime les images au moment où
on abandonne »).

Retirée par son auteur, refusée, ou fermée sur la forge et constatée au règlement : les
images en attente de ses clichés quittent le volume ; l'image exposée, son entrée d'index et
son lien ne bougent pas. Une image dont une autre publication en cours peut avoir besoin
reste. Document abstrait et inventé (le modèle de test de la cartographie)."""

# Les fixtures importées d'un autre module sont reprises en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.drafts import settle
from ossie_studio.drafts.publications import db_get_publication
from ossie_studio.drafts.settle import branch_access, settle_returned
from ossie_studio.snapshots import store as store_module
from ossie_studio.snapshots.sync import settle_returned_snapshots
from tests import fake_forge
from tests.conftest import wire_fake_idp
from tests.space_fixture import ApiSpace
from tests.test_cartographie_models import GRAPHIC, space  # noqa: F401 (fixture)
from tests.test_publication_reviews import AUTHOR, Person, _person, _queue
from tests.test_snapshots_api import _list, _volume_files, anonymous  # noqa: F401 (fixture)
from tests.test_snapshots_sync_api import (
    GRAPHIC_PATH,
    IMAGE,
    MOVED,
    _draft_text,
    _exposed,
    _publish,
    _resync,
    _served,
    _sync,
)
from tests.test_snapshots_units import png

OTHER_AUTHOR = "autrice@x.org"


@pytest.fixture
async def author(app: FastAPI, space: ApiSpace) -> AsyncIterator[Person]:
    """Publie sans droit de fusion : sa publication attend en file (« prête »)."""
    async for person in _person(app, space, AUTHOR, "cartographie:read"):
        yield person


def _pending(app: FastAPI) -> list[str]:
    return [f for f in _volume_files(app) if f.startswith("pending/")]


def _index_and_images(app: FastAPI) -> dict[str, bytes]:
    """L'image exposée et l'entrée d'index de chaque cliché, telles que sur le volume."""
    root: Path = app.state.snapshots.root
    return {f: (root / f).read_bytes() for f in _volume_files(app) if not f.startswith("pending/")}


async def _resynced_publication(
    app: FastAPI, space: ApiSpace, person: Person, graphic: str = MOVED
) -> dict[str, Any]:
    """La personne déplace un nœud, recalcule les deux images, publie : sa publication est
    en cours, ses images attendent la fusion."""
    await _draft_text(app, space, GRAPHIC_PATH, graphic, person.user_id)
    items = (await _sync(person.client, space))["items"]
    assert [i["state"] for i in items] == ["stale", "stale"]
    for entry in items:
        assert (await _resync(person.client, space, entry)).status_code == 200
    published = await _publish(app, space, person.client, "Déplace un nœud")
    assert published.status_code == 200, published.text
    assert published.json()["outcome"] in ("ready", "pr")
    return {"publication": published.json()["publication"], "fingerprint": items[0]["fingerprint"]}


async def test_retiree_par_son_auteur(
    app: FastAPI, space: ApiSpace, author: Person, anonymous: AsyncClient
) -> None:
    """Critères 1 et 3 : en cours, l'image en attente est là ; retirée, elle a disparu ;
    l'image exposée, son index et son lien sont inchangés."""
    first, second = await _exposed(app, space)
    before = _index_and_images(app)
    old = [await _served(anonymous, first), await _served(anonymous, second)]
    await _resynced_publication(app, space, author)
    assert len(_pending(app)) == 4  # deux clichés : image et note chacun

    withdrawn = await author.client.post(f"{space.base}/draft/publication/withdraw")
    assert withdrawn.status_code == 200, withdrawn.text
    assert _pending(app) == []
    assert {f: b for f, b in _index_and_images(app).items() if not f.endswith(".loaded")} == {
        f: b for f, b in before.items() if not f.endswith(".loaded")
    }
    assert [await _served(anonymous, first), await _served(anonymous, second)] == old
    # Revenu au brouillon de son auteur : l'image est à recalculer de nouveau.
    assert [i["state"] for i in (await _sync(author.client, space))["items"]] == ["stale"] * 2


async def test_refusee_par_le_relecteur(
    app: FastAPI, space: ApiSpace, client: AsyncClient, author: Person, anonymous: AsyncClient
) -> None:
    """Critère 2 (refus) : l'image en attente part, l'image exposée reste."""
    first, _second = await _exposed(app, space)
    old = await _served(anonymous, first)
    made = await _resynced_publication(app, space, author)
    pub_id = made["publication"]["id"]
    assert (
        await client.post(f"{space.base}/draft/publications/{pub_id}/review")
    ).status_code == 200
    assert _pending(app)
    refused = await client.post(
        f"{space.base}/draft/publications/review/refuse", json={"comment": ""}
    )
    assert refused.status_code == 200, refused.text
    assert _pending(app) == []
    assert await _served(anonymous, first) == old


async def test_fermee_sur_la_forge_et_constatee_au_reglement(
    app: FastAPI,
    space: ApiSpace,
    client: AsyncClient,
    anonymous: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Critère 2 (fermeture sur la forge) : la PR est fermée hors d'Ossie ; la relecture
    suivante règle la publication et retire ses images en attente."""
    first, _second = await _exposed(app, space)
    old = await _served(anonymous, first)
    monkeypatch.setattr(settle, "RECONCILE_EVERY_SECONDS", 0)
    forge = fake_forge.fake_github_app()
    wire_fake_idp(app, forge)
    async for person in _person(app, space, AUTHOR, "cartographie:read", "spaces:pr_open"):
        made = await _resynced_publication(app, space, person)
        assert made["publication"]["outcome"] == "pr"
        assert _pending(app)
        [pulls] = forge.state.pulls.values()
        pulls[0]["state"] = "closed"
        assert (await _queue(app, space, client))["items"] == []
        settled = await db_get_publication_status(app, made["publication"]["id"])
        assert settled == "closed"
        assert _pending(app) == []
        assert await _served(anonymous, first) == old


async def db_get_publication_status(app: FastAPI, publication_id: str) -> str:
    async with app.state.pool.acquire() as conn:
        found = await db_get_publication(conn, uuid.UUID(publication_id))
    assert found is not None
    return found.status


async def test_l_image_dont_une_autre_publication_a_besoin_reste(
    app: FastAPI, space: ApiSpace, client: AsyncClient, author: Person, anonymous: AsyncClient
) -> None:
    """Critère 4 : deux publications en cours ont recalculé les images des mêmes clichés ;
    l'une est retirée, l'image dont l'autre a besoin reste, et sa fusion la sert."""
    first, _second = await _exposed(app, space)
    async for other in _person(app, space, OTHER_AUTHOR, "cartographie:read"):
        await _resynced_publication(app, space, author)
        made = await _resynced_publication(app, space, other, GRAPHIC.replace("x: 40", "x: 140"))
        needed = made["fingerprint"]
        withdrawn = await author.client.post(f"{space.base}/draft/publication/withdraw")
        assert withdrawn.status_code == 200, withdrawn.text
        assert any(needed in f for f in _pending(app))
        assert [i["state"] for i in (await _sync(other.client, space))["items"]] == ["synced"] * 2

        pub_id = made["publication"]["id"]
        assert (
            await client.post(f"{space.base}/draft/publications/{pub_id}/review")
        ).status_code == 200
        await _queue(app, space, client)
        accepted = await client.post(f"{space.base}/draft/publications/review/accept")
        assert accepted.status_code == 200, accepted.text
        # Fusionnée : son image est servie (l'index a pris son empreinte), plus rien n'attend.
        assert (await _list(client, space))["fingerprint"] == needed
        assert await _served(anonymous, first) == png(*IMAGE, fill=7)
        assert _pending(app) == []


async def test_regler_de_nouveau_ou_echec_du_disque(
    app: FastAPI,
    space: ApiSpace,
    author: Person,
    anonymous: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Critère 6 et écueils : rejouer le règlement d'une publication déjà abandonnée, ou
    supprimer une image déjà absente, ne produit pas d'erreur ; une suppression refusée par
    le disque ne fait pas échouer le retrait (elle est journalisée)."""
    first, _second = await _exposed(app, space)
    old = await _served(anonymous, first)
    made = await _resynced_publication(app, space, author)

    def refused(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("disque")

    monkeypatch.setattr(store_module.shutil, "rmtree", refused)
    withdrawn = await author.client.post(f"{space.base}/draft/publication/withdraw")
    assert withdrawn.status_code == 200, withdrawn.text
    assert _pending(app)  # le disque a refusé : rien n'a échoué pour autant
    monkeypatch.undo()

    async with app.state.pool.acquire() as conn:
        publication = await db_get_publication(conn, uuid.UUID(made["publication"]["id"]))
        assert publication is not None
        access = await branch_access(
            conn, app.state.crypto, uuid.UUID(space.space_id), uuid.UUID(space.branch_id)
        )
        assert await settle_returned(app.state, conn, access, publication, "withdrawn") is False
        paths = ["cartographie/modeles/boutique-applicatif.graphique.yaml"]
        for _ in range(2):
            await settle_returned_snapshots(app.state, conn, access, paths)
    assert _pending(app) == []
    assert await _served(anonymous, first) == old
