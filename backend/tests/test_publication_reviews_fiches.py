"""Les fiches produites et le traitement d'une publication en attente (epic bc81f597,
décisions de Gael du 11 décembre 2026, « 1.oui 2.oui ») :

1. « Enregistrer les corrections » recalcule les fiches de la branche en attente au commit
   des corrections : même calcul que la publication, même écriture minimale, même refus
   `publish_fiche_failed` ;
2. « Accepter et fusionner » fusionne d'abord la base dans la branche et recalcule les
   fiches : deux publications en file qui touchent la même fiche ne font plus de conflit
   sur la forge.

La fusion de la base est éprouvée sur un dépôt local dans `test_branch_fiches.py` ; ici,
le parcours réel (forge factice)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie import production
from ossie_studio.cartographie.fiches import render_fiche
from ossie_studio.drafts import settle
from ossie_studio.drafts.workdir import DraftWorkdir
from tests import fake_forge
from tests.conftest import wire_fake_idp
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space, set_credential
from tests.test_publication_branches import _publish as _publish_as_admin
from tests.test_publication_fiches import (
    FILES,
    PAIEMENT,
    _add_gabarit,
    _commit_files,
    _draft_text,
    fiche,
)
from tests.test_publication_reviews import (
    BASE,
    Person,
    _git,
    _person,
    _publish,
    _queue,
    _reviewer_caps,
)

PORTAIL_FICHE = fiche("portail-client")
PAIEMENT_FICHE = fiche("paiement")


def _obj(key: str, name: str, type_slug: str = "application", extra: str = "") -> str:
    return f"cle: {key}\ntype: {type_slug}\nnom: {name}\n{extra}"


def _flux(key: str, source: str, target: str) -> str:
    return _obj(key, key, "flux", f"source: application/{source}\ncible: application/{target}\n")


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    """L'espace après la publication du gabarit : la base porte ses fiches."""
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    await _add_gabarit(space)
    await set_credential(app, space)
    response = await _publish_as_admin(space)
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "merged"
    return space


@pytest.fixture
def forge(app: FastAPI, sp: ApiSpace, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(settle, "RECONCILE_EVERY_SECONDS", 0)
    fake = fake_forge.fake_github_app()
    wire_fake_idp(app, fake)
    return fake


@pytest.fixture
async def author(app: FastAPI, sp: ApiSpace) -> AsyncIterator[Person]:
    async for person in _person(app, sp, "auteur@x.org", "spaces:pr_open"):
        yield person


@pytest.fixture
async def second(app: FastAPI, sp: ApiSpace) -> AsyncIterator[Person]:
    async for person in _person(app, sp, "seconde@x.org", "spaces:pr_open"):
        yield person


async def _author_text(app: FastAPI, sp: ApiSpace, person: Person, edits: dict[str, str]) -> None:
    """Écrit des fichiers texte tels quels dans le brouillon d'une personne."""
    workdir = DraftWorkdir(
        app.state.workdir_manager,
        app.state.draft_views,
        app.state.pool,
        person.user_id,
        uuid.UUID(sp.branch_id),
    )

    def write(root: Path) -> None:
        for rel, text in edits.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")

    await workdir.commit_to_branch(
        uuid.UUID(sp.space_id), BASE, sp.url, "x", None, "a", "a", "écrit", write
    )


async def _start(app: FastAPI, sp: ApiSpace, client: AsyncClient, pub_id: str) -> None:
    started = await client.post(f"{sp.base}/draft/publications/{pub_id}/review")
    assert started.status_code == 200, started.text


async def _renamed_in_review(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person
) -> dict[str, Any]:
    """Une publication qui renomme « Paiement », chargée dans la vue du relecteur, qui
    le renomme encore dans sa vue (correction non enregistrée)."""
    await _author_text(app, sp, author, {PAIEMENT: _obj("PAIEMENT", "Paiement carte")})
    published = await _publish(app, sp, author, "Renomme Paiement")
    assert published["outcome"] == "pr"
    branch = published["branch"]
    assert "# Paiement carte (Application)" in (forge_read(sp, PAIEMENT_FICHE, ref=branch) or "")
    await _reviewer_caps(app, "spaces:pr_merge")
    await _start(app, sp, client, published["publication"]["id"])
    await _draft_text(app, sp, {PAIEMENT: _obj("PAIEMENT", "Paiement en ligne")})
    return published


async def test_enregistrer_les_corrections_recalcule_les_fiches(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, author: Person, forge: Any
) -> None:
    """Décision 1 : la correction d'un objet recalcule, dans le même commit, sa fiche et
    celle de son voisin ; accepter porte ensuite ces fiches sur la base."""
    published = await _renamed_in_review(app, sp, client, author)
    branch = published["branch"]
    committed = await client.post(f"{sp.base}/draft/publications/review/commit")
    assert committed.status_code == 200, committed.text
    assert committed.json() == {"corrected": 1}
    head = _git(sp, "rev-parse", branch)
    assert _commit_files(sp, head) == sorted([PAIEMENT, PAIEMENT_FICHE, PORTAIL_FICHE])
    for path in (PAIEMENT_FICHE, PORTAIL_FICHE):
        text = forge_read(sp, path, ref=branch) or ""
        assert "Paiement en ligne" in text and "Paiement carte" not in text
    # Écriture minimale : la fiche d'« Annuaire », sans lien avec Paiement, n'est pas
    # dans le lot de la publication ni dans celui des corrections.
    assert fiche("annuaire") not in _commit_files(sp, head)
    accepted = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert accepted.status_code == 200, accepted.text
    assert "# Paiement en ligne (Application)" in (forge_read(sp, PAIEMENT_FICHE) or "")
    assert "[Paiement en ligne](" in (forge_read(sp, PORTAIL_FICHE) or "")


async def test_une_correction_dont_une_fiche_ne_se_calcule_pas_est_refusee(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    author: Person,
    forge: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Décision 1 : même refus que « Publier », qui nomme l'objet et le gabarit ; rien
    n'est poussé et la correction reste à enregistrer."""
    published = await _renamed_in_review(app, sp, client, author)
    branch = published["branch"]
    before = _git(sp, "rev-parse", branch)

    def broken(space: Any, obj: Any, *args: Any, **kwargs: Any) -> str:
        if obj.key == "PAIEMENT":
            raise ValueError("titre introuvable")
        return render_fiche(space, obj, *args, **kwargs)

    monkeypatch.setattr(production, "render_fiche", broken)
    refused = await client.post(f"{sp.base}/draft/publications/review/commit")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == "publish_fiche_failed"
    assert refused.json()["error_args"] == {
        "objet": "Paiement en ligne",
        "ref": "application/PAIEMENT",
        "gabarit": "indexation",
        "cause": "titre introuvable",
    }
    assert _git(sp, "rev-parse", branch) == before
    assert (await _queue(app, sp, client))["review"]["corrections"] == 1
    assert app.state.worktrees.open_paths() == []


async def test_deux_publications_qui_touchent_la_meme_fiche_se_fusionnent(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    author: Person,
    second: Person,
    forge: Any,
) -> None:
    """Décision 2 : deux publications parties de la même base ajoutent chacune un flux au
    « Portail client » ; leurs fiches du portail se contredisent ligne à ligne. La
    seconde, acceptée après la première, fusionne la base dans sa branche et recalcule la
    fiche : la forge fusionne sans conflit et la fiche cite les trois voisins."""
    await _author_text(
        app,
        sp,
        author,
        {"cartographie/objets/flux/f2.yaml": _flux("F2", "PORTAIL-CLIENT", "ANNUAIRE")},
    )
    first = await _publish(app, sp, author, "Flux vers l'annuaire")
    await _author_text(
        app,
        sp,
        second,
        {
            "cartographie/objets/application/agenda.yaml": _obj("AGENDA", "Agenda"),
            "cartographie/objets/flux/f3.yaml": _flux("F3", "PORTAIL-CLIENT", "AGENDA"),
        },
    )
    other = await _publish(app, sp, second, "Flux vers l'agenda")
    assert first["outcome"] == other["outcome"] == "pr"
    await _reviewer_caps(app, "spaces:pr_merge")
    await _start(app, sp, client, first["publication"]["id"])
    accepted = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert accepted.status_code == 200, accepted.text
    # Les deux branches portent chacune leur version de la fiche du portail.
    on_base = forge_read(sp, PORTAIL_FICHE) or ""
    on_other = forge_read(sp, PORTAIL_FICHE, ref=other["branch"]) or ""
    assert "[Annuaire](" in on_base and "[Agenda](" not in on_base
    assert "[Agenda](" in on_other and "[Annuaire](" not in on_other
    await _start(app, sp, client, other["publication"]["id"])
    accepted = await client.post(f"{sp.base}/draft/publications/review/accept")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["publication"]["status"] == "merged"
    merged = forge_read(sp, PORTAIL_FICHE) or ""
    assert "<<<<<<<" not in merged and ">>>>>>>" not in merged
    links = [line for line in merged.splitlines() if line.startswith("- [")]
    assert [line.split("]")[0] for line in links] == ["- [Agenda", "- [Annuaire", "- [Paiement"]
    assert forge_read(sp, fiche("agenda")) is not None
    assert app.state.worktrees.open_paths() == []
