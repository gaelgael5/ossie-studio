"""Les fiches des producteurs de contenu, produites à la publication (epic bc81f597, ticket
cae6084d) : calculées dans l'arbre de la branche personnelle et jointes au même commit que
les changements publiés, pour les trois issues ; jamais pendant le travail en brouillon ;
une fiche qui ne se calcule pas arrête la publication ; un conflit sur une fiche n'est
jamais présenté ; l'avancement du calcul se lit pendant que la publication attend.

Le choix des fiches à recalculer est éprouvé sur un arbre de travail dans
`test_cartographie_production.py` ; ici, le parcours de publication réel (forge factice)."""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie import production
from ossie_studio.cartographie.fiches import render_fiche
from tests import fake_forge
from tests.conftest import wire_fake_idp
from tests.space_fixture import (
    ApiSpace,
    admin_workdir,
    draft_write,
    forge_edit,
    forge_read,
    make_api_space,
    run_passes,
    set_credential,
)
from tests.test_publication_branches import BASE, _caps, _personal, _publish, _refs

APP = "cartographie/types/application.schema.yaml"
APP_EXTEND = "cartographie/types/application.extend.yaml"
PAIEMENT = "cartographie/objets/application/paiement.yaml"
FILES: dict[str, str | None] = {
    APP: (
        "title: Application\nx-archimate: ApplicationComponent\n"
        "properties:\n  criticite:\n    type: string\n    title: Criticité\n"
    ),
    "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\n",
    "cartographie/objets/application/portail-client.yaml": (
        "cle: PORTAIL-CLIENT\ntype: application\nnom: Portail client\n"
    ),
    PAIEMENT: "cle: PAIEMENT\ntype: application\nnom: Paiement\n",
    "cartographie/objets/application/annuaire.yaml": (
        "cle: ANNUAIRE\ntype: application\nnom: Annuaire\n"
    ),
    "cartographie/objets/flux/f1.yaml": (
        "cle: F1\ntype: flux\nnom: F1\nsource: application/PORTAIL-CLIENT\n"
        "cible: application/PAIEMENT\n"
    ),
}
GABARIT = "gabarits:\n- nom: indexation\n"


def fiche(stem: str) -> str:
    return f"cartographie/generated/application/{stem}.indexation.gab.md"


ALL = sorted(fiche(s) for s in ("annuaire", "paiement", "portail-client"))


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    return space


@pytest.fixture
def forge(app: FastAPI, sp: ApiSpace) -> Any:
    fake = fake_forge.fake_github_app()
    wire_fake_idp(app, fake)
    return fake


def _commit_files(sp: ApiSpace, sha: str) -> list[str]:
    out = subprocess.run(
        [
            "git",
            "--git-dir",
            sp.url.removeprefix("file://"),
            "show",
            "--name-only",
            "--format=",
            sha,
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(line for line in out.splitlines() if line)


async def _add_gabarit(sp: ApiSpace) -> None:
    saved = await sp.client.put(
        f"{sp.base}/cartographie/types/application/gabarits",
        json={"gabarits": [{"nom": "indexation"}]},
    )
    assert saved.status_code == 200, saved.text


async def _draft_paths(app: FastAPI) -> list[str]:
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch("SELECT path FROM draft_objects ORDER BY path")
    return [r["path"] for r in rows]


async def _draft_text(app: FastAPI, sp: ApiSpace, edits: dict[str, str]) -> None:
    """Écrit des fichiers texte tels quels dans le brouillon de l'administrateur."""
    workdir = await admin_workdir(app, sp)

    def write(root: Path) -> None:
        for rel, text in edits.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")

    await workdir.commit_to_branch(
        uuid.UUID(sp.space_id), BASE, sp.url, "x", None, "a", "a", "écrit", write
    )


async def _published(app: FastAPI, sp: ApiSpace) -> dict[str, Any]:
    """Publie avec « relire et fusionner » : la base porte ensuite le lot."""
    response = await _publish(sp)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert body["outcome"] == "merged"
    return body


@pytest.mark.parametrize(
    ("caps", "outcome"),
    [((), "ready"), (("spaces:pr_open",), "pr"), (("spaces:pr_merge",), "merged")],
)
async def test_les_trois_issues_portent_les_fiches_dans_le_meme_commit(
    app: FastAPI, sp: ApiSpace, forge: Any, caps: tuple[str, ...], outcome: str
) -> None:
    """Critères 1 et 12 : la première publication après l'ajout du gabarit crée une fiche
    par objet du type, au bon chemin, dans le commit même des changements publiés, quelle
    que soit l'issue."""
    await _add_gabarit(sp)
    await set_credential(app, sp)
    await _caps(app, *caps)
    response = await _publish(sp)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == outcome
    assert body["fiches"] == {"written": ALL, "removed": [], "computed": 3}
    assert _commit_files(sp, body["commit"]) == sorted([APP_EXTEND, *ALL])
    ref = BASE if outcome == "merged" else body["branch"]
    text = forge_read(sp, fiche("paiement"), ref=ref) or ""
    assert text.startswith("---\ntype: application\ncle: PAIEMENT\ngabarit: indexation\n")
    assert "Portail client" in text
    if outcome != "merged":
        assert forge_read(sp, fiche("paiement")) is None  # la base n'a pas bougé


async def test_renommer_un_objet_recalcule_lui_et_ses_voisins(
    app: FastAPI, sp: ApiSpace, forge: Any
) -> None:
    """Critère 2 par le parcours réel : seules les fiches de l'objet renommé et de son
    voisin changent. Critère 9 : une publication qui ne touche à rien de ce qui fait une
    fiche n'en porte aucune."""
    await _add_gabarit(sp)
    await set_credential(app, sp)
    await _published(app, sp)
    renamed = await sp.client.put(
        f"{sp.base}/cartographie/objets/application/PAIEMENT", json={"name": "Paiement en ligne"}
    )
    assert renamed.status_code == 200, renamed.text
    await _caps(app, "spaces:pr_merge")
    body = await _published(app, sp)
    assert body["fiches"]["written"] == [fiche("paiement"), fiche("portail-client")]
    assert body["fiches"]["removed"] == []
    assert _commit_files(sp, body["commit"]) == sorted(
        [PAIEMENT, fiche("paiement"), fiche("portail-client")]
    )
    assert "Paiement en ligne" in (forge_read(sp, fiche("portail-client")) or "")
    # Une publication sans rapport avec la cartographie.
    await draft_write(app, sp, "sources/s/raw/O.schema.yaml", {"a": 1})
    unrelated = await _published(app, sp)
    assert unrelated["fiches"] == {"written": [], "removed": [], "computed": 0}
    assert _commit_files(sp, unrelated["commit"]) == ["sources/s/raw/O.schema.yaml"]


async def test_supprimer_le_gabarit_supprime_ses_fiches(
    app: FastAPI, sp: ApiSpace, forge: Any
) -> None:
    """Critère 8 par le parcours réel : les fiches du gabarit retiré sortent de la base."""
    await _add_gabarit(sp)
    await set_credential(app, sp)
    await _published(app, sp)
    emptied = await sp.client.put(
        f"{sp.base}/cartographie/types/application/gabarits", json={"gabarits": []}
    )
    assert emptied.status_code == 200, emptied.text
    await _caps(app, "spaces:pr_merge")
    body = await _published(app, sp)
    assert body["fiches"] == {"written": [], "removed": ALL, "computed": 0}
    assert all(forge_read(sp, path) is None for path in ALL)


async def test_le_brouillon_ne_touche_aucune_fiche(app: FastAPI, sp: ApiSpace) -> None:
    """Critère 10 : régler un gabarit, renommer un objet ou ajouter une relation en
    brouillon n'écrit aucun fichier `.gab.md`, ni dans le brouillon ni sur la forge."""
    await _add_gabarit(sp)
    renamed = await sp.client.put(
        f"{sp.base}/cartographie/objets/application/PAIEMENT", json={"name": "Paiement en ligne"}
    )
    assert renamed.status_code == 200, renamed.text
    await _draft_text(
        app,
        sp,
        {
            "cartographie/objets/flux/f2.yaml": (
                "cle: F2\ntype: flux\nnom: F2\nsource: application/PORTAIL-CLIENT\n"
                "cible: application/ANNUAIRE\n"
            )
        },
    )
    paths = await _draft_paths(app)
    assert paths == sorted([APP_EXTEND, PAIEMENT, "cartographie/objets/flux/f2.yaml"])
    assert not any(path.endswith(".gab.md") for path in paths)
    assert all(forge_read(sp, path) is None for path in ALL)


async def test_une_fiche_qui_echoue_arrete_la_publication(
    app: FastAPI, sp: ApiSpace, forge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 11 : la publication est refusée avec un message qui nomme l'objet et le
    gabarit ; rien n'est poussé, rien n'est enregistré, le brouillon reste."""

    def broken(space: Any, obj: Any, *args: Any, **kwargs: Any) -> str:
        if obj.key == "PAIEMENT":
            raise ValueError("titre introuvable")
        return render_fiche(space, obj, *args, **kwargs)

    monkeypatch.setattr(production, "render_fiche", broken)
    await _add_gabarit(sp)
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    response = await _publish(sp)
    assert response.status_code == 409, response.text
    error = response.json()
    assert error["error"] == "publish_fiche_failed"
    assert error["error_args"] == {
        "objet": "Paiement",
        "ref": "application/PAIEMENT",
        "gabarit": "indexation",
        "cause": "titre introuvable",
    }
    assert _personal(_refs(sp)) == []
    assert forge_read(sp, APP_EXTEND) is None
    assert await _draft_paths(app) == [APP_EXTEND]
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM publications") == 0
    # L'avancement est effacé : la page ne montre plus d'étape.
    progress = await sp.client.get(f"{sp.base}/draft/publish/progress")
    assert progress.json() == {"step": None, "done": 0, "total": 0}


async def test_un_conflit_sur_une_fiche_n_est_jamais_presente(
    app: FastAPI, sp: ApiSpace, forge: Any
) -> None:
    """Conflits : une fiche changée dans le brouillon et sur la base n'est pas un conflit
    à trancher ; la publication la recalcule sur l'état fusionné."""
    forge_edit(sp, {APP_EXTEND: GABARIT, fiche("paiement"): "---\nancienne\n"})
    await _draft_text(app, sp, {fiche("paiement"): "---\nbrouillon\n"})
    forge_edit(sp, {fiche("paiement"): "---\nautre contributeur\n"})
    await sp.client.post(f"{sp.base}/draft/validation/passes")
    await run_passes(app)
    ready = (await sp.client.get(f"{sp.base}/draft/readiness")).json()
    assert ready["conflicts"] == [] and "conflicts" not in ready["reasons"]
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    body = await _published(app, sp)
    assert fiche("paiement") in body["fiches"]["written"]
    text = forge_read(sp, fiche("paiement")) or ""
    assert text.startswith("---\ntype: application\ncle: PAIEMENT\n")
    assert "Portail client" in text


async def test_l_avancement_du_calcul_se_lit_pendant_la_publication(
    app: FastAPI, sp: ApiSpace, forge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Une étape visible montre l'avancement : pendant le calcul, l'avancement de la
    personne dit l'étape, les fiches faites et le total ; il est effacé ensuite."""
    seen: list[dict[str, object]] = []
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    key = (uuid.UUID(sp.branch_id), user_id)

    def watched(*args: Any, **kwargs: Any) -> str:
        seen.append(app.state.publish_progress.payload(key))
        return render_fiche(*args, **kwargs)

    monkeypatch.setattr(production, "render_fiche", watched)
    await _add_gabarit(sp)
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    await _published(app, sp)
    assert seen == [
        {"step": "fiches", "done": 0, "total": 3},
        {"step": "fiches", "done": 1, "total": 3},
        {"step": "fiches", "done": 2, "total": 3},
    ]
    progress = await sp.client.get(f"{sp.base}/draft/publish/progress")
    assert progress.status_code == 200
    assert progress.json() == {"step": None, "done": 0, "total": 0}
