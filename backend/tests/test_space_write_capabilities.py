"""Les capacités d'écriture d'espace d'un profil, pour les annonces de l'écran."""

from __future__ import annotations

from ossie_studio.authz.catalog import SPACE_SCOPED, space_write_capabilities


def test_ignore_les_lectures_et_les_droits_globaux() -> None:
    caps = [
        "cartographie:read",
        "referentiels:internal_read",
        "cartographie:write",
        "sources:declare",
        "profiles:write",
        "spaces:create",
    ]
    assert space_write_capabilities(caps) == ["cartographie:write", "sources:declare"]


def test_ne_rend_que_des_capacites_du_catalogue_par_espace() -> None:
    assert set(space_write_capabilities(SPACE_SCOPED)) <= SPACE_SCOPED
    assert not any(c.endswith("read") for c in space_write_capabilities(SPACE_SCOPED))
