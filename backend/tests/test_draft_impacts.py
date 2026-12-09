"""Impacts d'un brouillon : $ref entre assets, décisions « vérifié » ; raw n'en crée plus."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from ossie_studio.drafts.impacts import RefRule, compute_impacts, fingerprint
from ossie_studio.drafts.store import DraftObject
from tests.linked_assets import (
    LEAK_SOURCE,
    LINK_FORMS,
    PLAIN_PATH,
    PLAIN_SOURCE,
    has_plain,
    linked_assets,
)


def _put(view: Path, rel: str, value: object) -> None:
    target = view / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value))


def _obj(path: str, content: object | None, base: str | None = "b") -> DraftObject:
    data = json.dumps(content).encode() if content is not None else None
    return DraftObject(path=path, base_blob=base, content=data)


ORDER = "sources/s/assets/Order.schema.yaml"
USER = "sources/s/assets/User.schema.yaml"


def test_raw_au_brouillon_n_impacte_plus_son_asset(tmp_path: Path) -> None:
    """Ticket 1e5b3664 : raw n'est plus dans le brouillon ; retirer un `raw/` resté dans
    le dépôt (page Publier) ne crée aucun impact sur les assets de même nom."""
    _put(tmp_path, "sources/s/raw/User.schema.yaml", {"title": "User", "v": 2})
    _put(tmp_path, USER, {"title": "User"})
    _put(tmp_path, ORDER, {"properties": {"u": {"$ref": "../raw/User.schema.yaml"}}})
    deleted = [_obj("sources/s/raw/User.schema.yaml", None)]
    assert compute_impacts(tmp_path, deleted, {}) == []


def test_cible_ref_supprimee_impacte_le_referent(tmp_path: Path) -> None:
    _put(tmp_path, ORDER, {"properties": {"u": {"$ref": "User.schema.yaml"}}})
    impacts = compute_impacts(tmp_path, [_obj(USER, None)], {})
    assert [(i.path, i.reads, i.rules) for i in impacts] == [(ORDER, [USER], ["ref"])]


def test_objet_deja_dans_le_brouillon_n_est_pas_un_impact(tmp_path: Path) -> None:
    _put(tmp_path, USER, {"title": "User", "v": 2})
    _put(tmp_path, ORDER, {"properties": {"u": {"$ref": "User.schema.yaml"}}})
    objects = [_obj(USER, {"v": 2}), _obj(ORDER, {})]
    assert compute_impacts(tmp_path, objects, {}) == []


def test_sans_dependance_aucun_impact(tmp_path: Path) -> None:
    _put(tmp_path, "sources/s/raw/Seul.schema.yaml", {"title": "Seul"})
    assert compute_impacts(tmp_path, [_obj("sources/s/raw/Seul.schema.yaml", {"v": 1})], {}) == []


def test_verifie_puis_redevient_actif_si_l_objet_lu_change(tmp_path: Path) -> None:
    _put(tmp_path, ORDER, {"properties": {"u": {"$ref": "User.schema.yaml"}}})
    first = [_obj(USER, {"v": 2})]
    decided = {ORDER: fingerprint([USER], first)}
    assert compute_impacts(tmp_path, first, decided)[0].verified is True
    again = [_obj(USER, {"v": 3})]
    assert compute_impacts(tmp_path, again, decided)[0].verified is False


def test_collecte_500_objets_temps(tmp_path: Path) -> None:
    objects = []
    for i in range(500):
        _put(
            tmp_path,
            f"sources/s/assets/R{i}.schema.yaml",
            {"properties": {"n": {"$ref": f"O{(i + 1) % 500}.schema.yaml"}}},
        )
        _put(tmp_path, f"sources/s/assets/O{i}.schema.yaml", {"title": f"O{i}"})
        objects.append(_obj(f"sources/s/assets/O{i}.schema.yaml", {"i": i}))
    started = time.perf_counter()
    impacts = compute_impacts(tmp_path, objects, {})
    elapsed = time.perf_counter() - started
    print(f"impacts de 500 objets : {elapsed:.2f}s")
    assert len(impacts) == 500  # chaque asset référent, hors du brouillon
    assert elapsed < 5


# --- Asset référent atteint à travers un lien symbolique (ticket aa40657e) -------------

_REF_TEXT = "title: Referent\ntype: object\nproperties:\n  c: {$ref: cible.schema.yaml}\n"


@pytest.mark.parametrize("form", LINK_FORMS)
def test_ref_rule_asset_en_lien_symbolique_absent(tmp_path: Path, form: str) -> None:
    # `RefRule` parcourait `sources/*/assets/*` par `glob`, qui suit les liens : un fichier
    # du serveur (ou d'un autre dossier) devenait un objet « impacté » du brouillon.
    tree = linked_assets(tmp_path, form, leak_text=_REF_TEXT, plain_text=_REF_TEXT)
    changed = {f"sources/{s}/assets/cible.schema.yaml" for s in (LEAK_SOURCE, PLAIN_SOURCE)}
    found = RefRule().dependents(tree.root, changed)
    expected = {PLAIN_PATH: {f"sources/{PLAIN_SOURCE}/assets/cible.schema.yaml"}}
    assert found == (expected if has_plain(form) else {})
    assert tree.intact()
