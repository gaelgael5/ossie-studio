"""Contrôle des fiches et « Tout régénérer » (epic bc81f597 « Producteurs de contenu »,
ticket 79eb7c44) : les fiches recalculées sur la branche publiée sont comparées aux fichiers
présents, par gabarit ; la reconstruction corrige ce qui diffère dans le brouillon.

Jeu de test du ticket 4 (`test_cartographie_production.py`) : le type application porte le
gabarit `indexation`, la branche porte les fiches de la première publication."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

from ossie_studio.cartographie import production
from ossie_studio.cartographie.fiche_check import check_fiches, regenerate
from ossie_studio.cartographie.fiches import render_fiche
from ossie_studio.cartographie.production import FicheFailed
from tests.test_cartographie_production import (
    ALL,
    APP_EXTEND,
    BASE,
    GABARIT,
    PAIEMENT,
    Branch,
    _big,
    _link,
    fiche,
)

FLUX_EXTEND = "cartographie/types/flux.extend.yaml"


@pytest.fixture
def branch(tmp_path: Path) -> Branch:
    out = Branch(tmp_path / "branche", BASE)
    out.publish({APP_EXTEND: GABARIT})
    return out


def _total(root: Path, types: set[str] | None = None) -> dict[str, int]:
    total: dict[str, int] = check_fiches(root, _link, types).payload()["total"]
    return total


def _files(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
    }


def _draft(branch: Branch, tmp_path: Path) -> Path:
    """Le brouillon : une copie de la branche publiée, que « Tout régénérer » corrige."""
    draft = tmp_path / "brouillon"
    shutil.copytree(branch.root, draft)
    return draft


def test_espace_a_jour(branch: Branch) -> None:
    """Critère 1 : zéro fiche différente, manquante ou en trop ; les comptes par gabarit."""
    payload = check_fiches(branch.root, _link).payload()
    assert payload["gabarits"] == [
        {
            "type": "application",
            "gabarit": "indexation",
            "a_jour": 4,
            "differentes": 0,
            "manquantes": 0,
            "en_trop": 0,
        }
    ]
    assert payload["total"] == {"a_jour": 4, "differentes": 0, "manquantes": 0, "en_trop": 0}


def test_fiche_modifiee_a_la_main(branch: Branch, tmp_path: Path) -> None:
    """Critère 2 : comptée différente ; « Tout régénérer » la rétablit dans le brouillon."""
    expected = branch.read(fiche("paiement"))
    (branch.root / fiche("paiement")).write_text("---\nretouchée à la main\n", encoding="utf-8")
    assert _total(branch.root)["differentes"] == 1
    draft = _draft(branch, tmp_path)
    done = regenerate(draft, check_fiches(branch.root, _link).expected)
    assert (done.written, done.removed) == ([fiche("paiement")], [])
    assert (draft / fiche("paiement")).read_text(encoding="utf-8") == expected


def test_fiche_supprimee(branch: Branch, tmp_path: Path) -> None:
    """Critère 3 : comptée manquante, puis recréée."""
    (branch.root / fiche("annuaire")).unlink()
    assert _total(branch.root) == {"a_jour": 3, "differentes": 0, "manquantes": 1, "en_trop": 0}
    draft = _draft(branch, tmp_path)
    done = regenerate(draft, check_fiches(branch.root, _link).expected)
    assert done.written == [fiche("annuaire")]
    assert (draft / fiche("annuaire")).is_file()


def test_fiches_en_trop(branch: Branch, tmp_path: Path) -> None:
    """Critère 4 : un `.gab.md` sans objet, ou sans gabarit qui le produise, est compté en
    trop sous le type et le gabarit de son chemin, puis supprimé. Un autre fichier du
    dossier n'est pas une fiche."""
    for path in (fiche("fantome"), fiche("paiement", "ancien"), fiche("x", type_slug="retire")):
        (branch.root / path).parent.mkdir(parents=True, exist_ok=True)
        (branch.root / path).write_text("---\n", encoding="utf-8")
    (branch.root / "cartographie/generated/application/lisez-moi.md").write_text("x")
    payload = check_fiches(branch.root, _link).payload()
    assert [(g["type"], g["gabarit"], g["en_trop"]) for g in payload["gabarits"]] == [
        ("application", "ancien", 1),
        ("application", "indexation", 1),
        ("retire", "indexation", 1),
    ]
    draft = _draft(branch, tmp_path)
    done = regenerate(draft, check_fiches(branch.root, _link).expected)
    assert done.written == []
    assert done.removed == sorted(
        [fiche("fantome"), fiche("paiement", "ancien"), fiche("x", type_slug="retire")]
    )
    assert (draft / "cartographie/generated/application/lisez-moi.md").is_file()
    assert _total(draft)["en_trop"] == 0


def test_portee_d_un_type(branch: Branch, tmp_path: Path) -> None:
    """Critère 5 : depuis l'onglet d'un type, seules les fiches de ce type sont comptées
    et touchées."""
    branch.publish({FLUX_EXTEND: "gabarits:\n- nom: liens\n"})
    flux_fiche = fiche("f1", "liens", "flux")
    assert branch.read(flux_fiche) is not None
    (branch.root / flux_fiche).write_text("---\nretouchée\n", encoding="utf-8")
    (branch.root / fiche("paiement")).write_text("---\nretouchée\n", encoding="utf-8")
    scoped = check_fiches(branch.root, _link, {"application"}).payload()
    assert [(g["type"], g["differentes"]) for g in scoped["gabarits"]] == [("application", 1)]
    draft = _draft(branch, tmp_path)
    done = regenerate(
        draft, check_fiches(branch.root, _link, {"application"}).expected, {"application"}
    )
    assert done.written == [fiche("paiement")]
    assert (draft / flux_fiche).read_text(encoding="utf-8") == "---\nretouchée\n"
    assert _total(branch.root, {"flux"})["differentes"] == 1


def test_le_controle_n_ecrit_rien(branch: Branch) -> None:
    """Critère 6 : après le contrôle, l'arbre est inchangé, même avec des écarts."""
    (branch.root / fiche("paiement")).write_text("---\nretouchée\n", encoding="utf-8")
    (branch.root / fiche("isole")).unlink()
    before = _files(branch.root)
    check_fiches(branch.root, _link)
    assert _files(branch.root) == before


def test_relancer_ne_change_rien(branch: Branch, tmp_path: Path) -> None:
    """Relancer « Tout régénérer » sans rien avoir changé ne produit aucun changement ; une
    fiche du brouillon revenue à jour sur la branche y reprend sa version publiée."""
    (branch.root / fiche("paiement")).write_text("---\nretouchée\n", encoding="utf-8")
    draft = _draft(branch, tmp_path)
    expected = check_fiches(branch.root, _link).expected
    assert regenerate(draft, expected).written == [fiche("paiement")]
    again = regenerate(draft, expected)
    assert (again.written, again.removed) == ([], [])
    # Le brouillon garde une fiche périmée ; sur la branche publiée, elle est à jour.
    (draft / fiche("annuaire")).write_text("---\nvieille copie\n", encoding="utf-8")
    assert regenerate(draft, expected).written == [fiche("annuaire")]
    assert (draft / fiche("annuaire")).read_bytes() == expected[fiche("annuaire")]


def test_brouillon_sans_dossier_des_fiches(branch: Branch, tmp_path: Path) -> None:
    """Aucune fiche encore présente : toutes sont manquantes, toutes sont écrites."""
    shutil.rmtree(branch.root / "cartographie/generated")
    assert _total(branch.root)["manquantes"] == 4
    draft = _draft(branch, tmp_path)
    assert sorted(regenerate(draft, check_fiches(branch.root, _link).expected).written) == sorted(
        ALL
    )


def test_lien_symbolique_ignore(branch: Branch, tmp_path: Path) -> None:
    """Un dossier de fiches qui est un lien symbolique n'est pas suivi : ses fichiers ne
    sont ni lus ni comptés."""
    outside = tmp_path / "dehors"
    outside.mkdir()
    (outside / "x.indexation.gab.md").write_text("---\n")
    (branch.root / "cartographie/generated/lien").symlink_to(outside)
    assert _total(branch.root)["en_trop"] == 0


def test_fiche_qui_ne_se_calcule_pas(branch: Branch, monkeypatch: pytest.MonkeyPatch) -> None:
    """Une erreur de calcul nomme l'objet et le gabarit."""

    def broken(space: object, obj: object, *args: object) -> str:
        if getattr(obj, "key", "") == "PAIEMENT":
            raise ValueError("titre introuvable")
        return render_fiche(space, obj, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(production, "render_fiche", broken)
    with pytest.raises(FicheFailed) as caught:
        check_fiches(branch.root, _link)
    assert (caught.value.ref, caught.value.name, caught.value.gabarit) == (
        "application/PAIEMENT",
        "Paiement",
        "indexation",
    )
    assert PAIEMENT.endswith("paiement.yaml")


def test_mesure_controle_sur_1000_objets(tmp_path: Path) -> None:
    """La durée du contrôle de toutes les fiches d'un type de 1 000 objets (relevée dans le
    compte rendu du ticket ; la borne n'est qu'un garde-fou très large)."""
    branch = _big(tmp_path, 1000)
    started = time.perf_counter()
    payload = check_fiches(branch.root, _link).payload()
    elapsed = time.perf_counter() - started
    print(f"\ncontrôle de {payload['total']['a_jour']} fiches : {elapsed:.2f} s")
    assert payload["total"]["differentes"] == payload["total"]["manquantes"] == 0
    assert elapsed < 30
