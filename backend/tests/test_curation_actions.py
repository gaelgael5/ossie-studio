"""Gestes de curation communs à l'écran et à l'agent (`sources/curation_actions.py`) :
ce qui se vérifie sans base, avec une cible qui applique l'écriture dans un arbre local
comme le fait `commit_to_branch` (garde `writing_under` comprise)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from ossie_studio.sources.curation import ReviewDecisions, apply_review_fn
from ossie_studio.sources.curation_actions import (
    UnknownFieldsError,
    certify,
    classify,
    enrich,
    retain_many,
)
from ossie_studio.tree_guard import LinkedPathError, writing_under
from tests.linked_assets import (
    LEAK_NAME,
    LEAK_SOURCE,
    LINK_FORMS,
    PLAIN_NAME,
    PLAIN_SOURCE,
    has_plain,
    linked_assets,
)


@dataclass
class _LocalTarget:
    """Écrit dans `root` (une vue), en mode strict comme l'agent."""

    root: Path
    strict: bool = True

    async def write(
        self, intent: str, fn: Callable[[Path], None], *, expect_head: str | None = None
    ) -> str | None:
        with writing_under(self.root):
            fn(self.root)
        return None


@dataclass
class _RetainTarget(_LocalTarget):
    """Comme `_LocalTarget`, avec les objets bruts que lit `retain_many` (en base d'habitude)."""

    raws: dict[str, dict[str, Any]] = field(default_factory=dict)

    async def raw_schemas(self, slug: str, paths: list[str]) -> dict[str, dict[str, Any]]:
        return {p: self.raws[p] for p in paths if p in self.raws}


@pytest.mark.parametrize("form", LINK_FORMS)
async def test_enrichir_strict_asset_en_lien_symbolique_non_lu(tmp_path: Path, form: str) -> None:
    # Ticket aa40657e : en mode strict, `_properties` lisait les champs de l'asset à travers
    # le lien ; le refus « champ inconnu » révélait alors le contenu du fichier visé. L'asset
    # compte comme absent : c'est l'écriture qui est refusée (lien), jamais le champ.
    tree = linked_assets(tmp_path, form)
    target = _LocalTarget(tree.root)
    with pytest.raises(LinkedPathError):
        await enrich(target, LEAK_SOURCE, LEAK_NAME, None, {"inconnu": {"description": "x"}})  # type: ignore[arg-type]
    assert tree.intact()


@pytest.mark.parametrize("form", LINK_FORMS)
async def test_retenir_plusieurs_asset_en_lien_refuse_jamais_saute(
    tmp_path: Path, form: str
) -> None:
    # Ticket 2850728e (constat 2) : `retain_many` testait `is_file()`, qui suit le lien ;
    # l'asset en lien passait pour « déjà retenu » et était sauté en silence. Il compte
    # désormais comme absent : son écriture est tentée, et refusée (lien).
    tree = linked_assets(tmp_path, form)
    target = _RetainTarget(tree.root, raws={LEAK_NAME: {"title": "Objet", "type": "object"}})
    with pytest.raises(LinkedPathError):
        await retain_many(target, LEAK_SOURCE, [LEAK_NAME])  # type: ignore[arg-type]
    assert tree.intact()


# Ce que le fichier visé contient : pas un objet. Lu, il lève `SchemaReadError` ; le refus
# du lien doit venir avant toute lecture.
_NOT_AN_ASSET = "- pas un objet\n"


async def _enrich(root: Path) -> None:
    await enrich(_LocalTarget(root, strict=False), LEAK_SOURCE, LEAK_NAME, {"description": "x"}, {})  # type: ignore[arg-type]


async def _classify(root: Path) -> None:
    await classify(_LocalTarget(root, strict=False), LEAK_SOURCE, LEAK_NAME, None, {})  # type: ignore[arg-type]


async def _certify(root: Path) -> None:
    await certify(_LocalTarget(root, strict=False), LEAK_SOURCE, LEAK_NAME, "", can_certify=True)  # type: ignore[arg-type]


async def _review(root: Path) -> None:
    decisions = ReviewDecisions({LEAK_NAME: ["a"]}, {}, {}, [], [])
    with writing_under(root):
        apply_review_fn(LEAK_SOURCE, decisions, {})(root)


@pytest.mark.parametrize("gesture", [_enrich, _classify, _certify, _review])
async def test_reecrire_un_asset_en_lien_refuse_avant_de_le_lire(
    tmp_path: Path, gesture: Callable[[Path], Any]
) -> None:
    # Ticket 2850728e (constat 1) : enrichir, classer, certifier et appliquer une revue
    # testaient `is_file()`, qui suit le lien, puis lisaient l'asset visé ; seule
    # l'écriture qui suivait était refusée. Le refus vient désormais avant la lecture.
    tree = linked_assets(tmp_path, "fichier", leak_text=_NOT_AN_ASSET)
    with pytest.raises(LinkedPathError):
        await gesture(tree.root)
    assert tree.intact()


@pytest.mark.parametrize("form", [f for f in LINK_FORMS if has_plain(f)])
async def test_enrichir_strict_asset_ordinaire_champs_verifies(tmp_path: Path, form: str) -> None:
    tree = linked_assets(tmp_path, form)
    target = _LocalTarget(tree.root)
    with pytest.raises(UnknownFieldsError) as exc:
        await enrich(target, PLAIN_SOURCE, PLAIN_NAME, None, {"inconnu": {"description": "x"}})  # type: ignore[arg-type]
    assert exc.value.fields == ["inconnu"]
    await enrich(target, PLAIN_SOURCE, PLAIN_NAME, None, {"montant": {"description": "Total"}})  # type: ignore[arg-type]
    extend = tree.root / "sources" / PLAIN_SOURCE / "assets" / "commande.extend.yaml"
    assert "Total" in extend.read_text(encoding="utf-8")
