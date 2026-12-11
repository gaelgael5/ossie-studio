"""La base fusionnée dans la branche d'une publication en attente, puis les fiches
recalculées, avant « Accepter et fusionner » (epic bc81f597, décision de Gael du
11 décembre 2026, « 2.oui »). Éprouvé sur un dépôt local : la base et la branche portent
chacune les fiches de leurs publications ; le parcours réel est dans
`test_publication_reviews_fiches.py`."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from ossie_studio.cartographie.fiche_check import check_fiches
from ossie_studio.cartographie.gabarits import GENERATED_DIR
from ossie_studio.cartographie.model import CartoObject
from ossie_studio.cartographie.production import Change, blob_sha, produce
from ossie_studio.drafts.branch_fiches import merge_base
from ossie_studio.spaces.worktrees import TempWorkspace
from tests.test_publication_fiches import APP, FILES, GABARIT, fiche

APP_EXTEND = "cartographie/types/application.extend.yaml"
PORTAIL_FICHE = fiche("portail-client")
NAME, EMAIL = "Relecteur", "relecteur@example.org"
ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Essai",
    "GIT_AUTHOR_EMAIL": "essai@example.org",
    "GIT_COMMITTER_NAME": "Essai",
    "GIT_COMMITTER_EMAIL": "essai@example.org",
}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, env=ENV, check=True, capture_output=True, text=True
    ).stdout.strip()


def _link(obj: CartoObject) -> str:
    return f"https://ossie.example/cartographie/objets/{obj.type}/{obj.key}?espace=essai"


def _obj(key: str, name: str, type_slug: str = "application", extra: str = "") -> str:
    return f"cle: {key}\ntype: {type_slug}\nnom: {name}\n{extra}"


def _flux(key: str, source: str, target: str) -> str:
    return _obj(key, key, "flux", f"source: application/{source}\ncible: application/{target}\n")


def _fiches(root: Path) -> dict[str, str]:
    generated = root / GENERATED_DIR
    if not generated.is_dir():
        return {}
    return {
        path.relative_to(root).as_posix(): blob_sha(path.read_bytes())
        for path in generated.rglob("*.gab.md")
    }


def _publish(root: Path, edits: dict[str, str | None], message: str) -> None:
    """Des changements et leurs fiches, commités ensemble, comme une publication."""
    changes: list[Change] = []
    for path, text in edits.items():
        target = root / path
        before = target.read_bytes() if target.exists() else None
        if text is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        changes.append(Change(path, before, None if text is None else text.encode()))
    for write in produce(root, changes, _fiches(root), _link).writes:
        target = root / write.path
        if write.content is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(write.content)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "depot"
    root.mkdir()
    _git(root, "init", "-q", "-b", "base")
    _publish(root, {**FILES, APP_EXTEND: GABARIT, "LISEZMOI.md": "Essai\n"}, "Première")
    return root


def _workspace(
    root: Path, branch: dict[str, str | None], base: dict[str, str | None]
) -> TempWorkspace:
    """La branche d'une publication partie de la base, puis la base qui avance ; l'espace
    de travail est ouvert sur la tête de la branche, comme `TempWorkspaces.open`."""
    _git(root, "checkout", "-q", "-b", "perso")
    if branch:
        _publish(root, branch, "Publication en attente")
    _git(root, "checkout", "-q", "base")
    if base:
        _publish(root, base, "Publication acceptée avant")
    _git(root, "update-ref", "refs/remotes/origin/base", "base")
    _git(root, "checkout", "-q", "--detach", "perso")
    return TempWorkspace(root, "perso", "base", "refs/heads/perso", dict(ENV))


def _all_up_to_date(root: Path) -> bool:
    total = check_fiches(root, _link).payload()["total"]
    return all(n == 0 for state, n in total.items() if state != "a_jour")


async def test_base_deja_dans_la_branche_rien_a_fusionner(repo: Path) -> None:
    ws = _workspace(
        repo, {"cartographie/objets/flux/f2.yaml": _flux("F2", "PORTAIL-CLIENT", "ANNUAIRE")}, {}
    )
    head = _git(repo, "rev-parse", "HEAD")
    assert await merge_base(ws, _link, NAME, EMAIL) is None
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "status", "--porcelain") == ""


async def test_conflit_sur_une_fiche_resolu_par_le_calcul(repo: Path) -> None:
    """Deux publications ajoutent chacune un flux au portail : sa fiche est en conflit,
    recalculée sur l'état fusionné ; toutes les fiches correspondent ensuite au calcul."""
    ws = _workspace(
        repo,
        {
            "cartographie/objets/application/agenda.yaml": _obj("AGENDA", "Agenda"),
            "cartographie/objets/flux/f3.yaml": _flux("F3", "PORTAIL-CLIENT", "AGENDA"),
        },
        {"cartographie/objets/flux/f2.yaml": _flux("F2", "PORTAIL-CLIENT", "ANNUAIRE")},
    )
    merge = await merge_base(ws, _link, NAME, EMAIL)
    assert merge is not None
    assert merge.conflicts == [PORTAIL_FICHE]
    assert merge.needed
    assert PORTAIL_FICHE in merge.production.written
    sha = await ws.commit("Fusion de la base", NAME, EMAIL)
    assert sha is not None
    parents = _git(repo, "rev-list", "--parents", "-n", "1", sha).split()[1:]
    assert parents == [_git(repo, "rev-parse", "perso"), _git(repo, "rev-parse", "base")]
    text = (repo / PORTAIL_FICHE).read_text(encoding="utf-8")
    links = [line.split("]")[0] for line in text.splitlines() if line.startswith("- [")]
    assert links == ["- [Agenda", "- [Annuaire", "- [Paiement"]
    assert _all_up_to_date(repo)
    assert _git(repo, "status", "--porcelain") == ""


async def test_conflit_sur_un_autre_fichier_reste_comme_avant(repo: Path) -> None:
    """Un conflit sur un fichier qui n'est pas une fiche : la fusion est abandonnée,
    rien n'est commité ; la forge en décidera comme avant."""
    ws = _workspace(
        repo,
        {"cartographie/objets/application/paiement.yaml": _obj("PAIEMENT", "Paiement carte")},
        {"cartographie/objets/application/paiement.yaml": _obj("PAIEMENT", "Paiement en ligne")},
    )
    head = _git(repo, "rev-parse", "HEAD")
    assert await merge_base(ws, _link, NAME, EMAIL) is None
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "status", "--porcelain") == ""
    assert not (repo / ".git" / "MERGE_HEAD").exists()


async def test_fusion_propre_mais_fiche_perimee_recalculee(repo: Path) -> None:
    """Sans conflit Git : la base a changé le libellé d'une propriété (ses fiches sont
    recalculées sur la base), la branche a créé un objet qui la porte ; sa fiche, connue
    de la seule branche, est recalculée sur l'état fusionné."""
    renamed = (FILES[APP] or "").replace("title: Criticité", "title: Niveau de criticité")
    ws = _workspace(
        repo,
        {
            "cartographie/objets/application/agenda.yaml": _obj(
                "AGENDA", "Agenda", extra="proprietes:\n  criticite: haute\n"
            )
        },
        {APP: renamed},
    )
    assert "Criticité" in (repo / fiche("agenda")).read_text(encoding="utf-8")
    merge = await merge_base(ws, _link, NAME, EMAIL)
    assert merge is not None
    assert merge.conflicts == []
    assert merge.production.written == [fiche("agenda")]
    assert merge.needed
    assert "Niveau de criticité" in (repo / fiche("agenda")).read_text(encoding="utf-8")
    assert _all_up_to_date(repo)


async def test_fusion_propre_sans_fiche_a_changer(repo: Path) -> None:
    """La base a seulement changé un fichier sans rapport : rien à pousser, la forge
    fusionne comme avant."""
    ws = _workspace(
        repo,
        {"cartographie/objets/flux/f2.yaml": _flux("F2", "PORTAIL-CLIENT", "ANNUAIRE")},
        {"LISEZMOI.md": "Essai, suite\n"},
    )
    merge = await merge_base(ws, _link, NAME, EMAIL)
    assert merge is not None
    assert merge.conflicts == [] and merge.production.writes == []
    assert not merge.needed
