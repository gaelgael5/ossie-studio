"""Restauration d'une sauvegarde du brouillon : le calcul (`plan_restore`), sans base
ni forge. Les échanges (archive, signature, refus) sont dans `test_draft_api.py`."""

from __future__ import annotations

from ossie_studio.drafts.archive import plan_restore
from ossie_studio.drafts.store import DraftObject, git_blob_sha

BASE = b"v: base\n"
BASE_BLOB = git_blob_sha(BASE)


def _obj(path: str, content: bytes | None, base: str | None = BASE_BLOB) -> DraftObject:
    return DraftObject(path, base, content)


def test_objet_absent_du_brouillon_revient_avec_sa_base() -> None:
    plan = plan_restore([_obj("a.yaml", b"v: mine\n")], [], {"a.yaml": BASE_BLOB})
    assert plan.restored == ["a.yaml"]
    assert plan.changed_upstream == []
    assert plan.draft == [_obj("a.yaml", b"v: mine\n")]


def test_base_changee_depuis_signalee() -> None:
    head = git_blob_sha(b"v: autre\n")
    plan = plan_restore([_obj("a.yaml", b"v: mine\n")], [], {"a.yaml": head})
    assert plan.restored == ["a.yaml"]
    assert plan.changed_upstream == ["a.yaml"]
    # La base d'origine est gardée : la fusion compare à ce que la personne avait vu.
    assert plan.draft[0].base_blob == BASE_BLOB


def test_suppression_restauree_et_suppression_deja_publiee() -> None:
    plan = plan_restore(
        [_obj("a.yaml", None), _obj("b.yaml", None)],
        [],
        {"a.yaml": BASE_BLOB},  # b.yaml n'existe plus sur la branche
    )
    assert plan.restored == ["a.yaml"]
    assert plan.identical == ["b.yaml"]
    assert plan.draft == [_obj("a.yaml", None)]


def test_creation_quand_la_branche_a_cree_le_meme_chemin() -> None:
    head = git_blob_sha(b"v: ailleurs\n")
    plan = plan_restore([_obj("n.yaml", b"v: mine\n", base=None)], [], {"n.yaml": head})
    assert plan.changed_upstream == ["n.yaml"]


def test_identique_a_la_branche_sort_du_brouillon() -> None:
    mine = _obj("a.yaml", b"v: en cours\n")
    plan = plan_restore([_obj("a.yaml", BASE)], [mine], {"a.yaml": BASE_BLOB})
    assert plan.identical == ["a.yaml"]
    assert plan.replaced == ["a.yaml"]
    assert plan.draft == []


def test_la_sauvegarde_remplace_le_brouillon_et_garde_le_reste() -> None:
    other = _obj("autre.yaml", b"v: autre\n")
    plan = plan_restore(
        [_obj("a.yaml", b"v: sauvegarde\n")],
        [_obj("a.yaml", b"v: en cours\n"), other],
        {"a.yaml": BASE_BLOB, "autre.yaml": BASE_BLOB},
    )
    assert plan.replaced == ["a.yaml"]
    assert plan.draft == [_obj("a.yaml", b"v: sauvegarde\n"), other]


def test_deja_au_brouillon_garde_sa_base_plus_recente() -> None:
    newer = git_blob_sha(b"v: fusionne\n")
    mine = _obj("a.yaml", b"v: mine\n", base=newer)
    plan = plan_restore([_obj("a.yaml", b"v: mine\n")], [mine], {"a.yaml": newer})
    assert plan.restored == ["a.yaml"]
    assert plan.replaced == []
    assert plan.changed_upstream == []
    assert plan.draft == [mine]


def test_deja_au_brouillon_et_deja_publie_sort_du_brouillon() -> None:
    mine = _obj("a.yaml", b"v: mine\n")
    plan = plan_restore(
        [_obj("a.yaml", b"v: mine\n")], [mine], {"a.yaml": git_blob_sha(b"v: mine\n")}
    )
    assert plan.identical == ["a.yaml"]
    assert plan.replaced == []
    assert plan.draft == []
