"""Restaurer une sauvegarde du brouillon : le droit d'écrire chaque fichier (Gael,
2 décembre 2026 : si l'archive touche un domaine où la personne n'a pas le droit
d'écrire, la restauration est refusée). La correspondance chemin → capacité est celle
des écrans qui écrivent ces fichiers."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ossie_studio.authz.catalog import ALL_CAPABILITIES
from ossie_studio.authz.kind_rights import KindRights, ProfileGrant
from ossie_studio.authz.paths import (
    REFERENTIEL_INTERNAL_WRITE,
    WRITE_CAPABILITIES,
    referentiel_name,
    write_capabilities,
)
from ossie_studio.drafts.archive import (
    forbidden_paths,
    internal_referentiel_paths,
    kind_forbidden_paths,
    linked_paths,
    restricted_certifications,
)
from ossie_studio.drafts.store import DraftObject
from ossie_studio.sources.manifest import SourceManifest, dump_manifest


@pytest.mark.parametrize(
    ("path", "capability"),
    [
        ("cartographie/objets/app/a.yaml", "cartographie:write"),
        ("referentiels/pays/valeurs.json", "referentiels:write"),
        ("governance/tags/pii.yaml", "governance:write"),
        ("contrats/ventes.ctr-x.contrat.yaml", "contrats:write"),
        ("domaines/ventes.domain.yaml", "curation:write"),
        ("domaines/ventes.client-web.dataset.yaml", "curation:write"),
        ("domaines/ventes.client-web.extend.yaml", "curation:write"),
        ("sources/s/manifest.yaml", "sources:declare"),
        ("sources/s/assets/api/O.schema.yaml", "curation:write"),
        ("sources/s/raw/api/O.extend.yaml", "curation:write"),
        ("sources/s/raw/api/O.schema.yaml", "sources:collect"),
        ("sources/s/documents/a.md", "sources:collect"),
        # Aucun écran n'écrit ces chemins : personne ne peut les restaurer.
        ("README.md", None),
        ("inconnu/x.yaml", None),
        ("sources/s", None),
        ("contrats", None),
    ],
)
def test_capacite_de_l_ecran_qui_ecrit_le_chemin(path: str, capability: str | None) -> None:
    assert write_capabilities(path) == ((capability,) if capability else ())


def test_contrats_d_import_ecrits_avec_la_capacite_des_imports() -> None:
    """Ticket 7b164d3f : les contrats d'import suivent la capacité qui protège les
    imports, référentiels ou cartographie en modification ; une seule suffit."""
    path = "contrats-imports/ctr-commandes/contrat.yaml"
    assert write_capabilities(path) == ("referentiels:write", "cartographie:write")
    assert write_capabilities("contrats-imports/") == ()
    archived = [_obj(path), _obj("contrats-imports/ctr-commandes/versions/v1.yaml")]
    assert forbidden_paths(archived, {"cartographie:write"}) == []
    assert forbidden_paths(archived, {"referentiels:write"}) == []
    assert forbidden_paths(archived, {"contrats:write"}) == [o.path for o in archived]


def test_capacites_au_catalogue() -> None:
    assert WRITE_CAPABILITIES | {REFERENTIEL_INTERNAL_WRITE} <= ALL_CAPABILITIES


def test_referentiel_d_un_chemin() -> None:
    assert referentiel_name("referentiels/pays/modele.schema.yaml") == "pays"
    assert referentiel_name("referentiels/pays") is None
    assert referentiel_name("governance/pays/x.yaml") is None


def _obj(path: str, content: bytes | None = b"x: 1\n") -> DraftObject:
    return DraftObject(path, None, content)


def test_chemins_interdits_sans_la_capacite() -> None:
    archived = [
        _obj("contrats/ventes.ctr-x.contrat.yaml"),
        _obj("governance/tags/pii.yaml"),
        _obj("README.md"),
    ]
    assert forbidden_paths(archived, {"contrats:write"}) == [
        "governance/tags/pii.yaml",
        "README.md",
    ]
    assert forbidden_paths(archived[:2], {"contrats:write", "governance:write"}) == []


INTERNAL = b"type: object\nx-interne: true\nproperties: {}\n"
PUBLIC = b"type: object\nproperties: {}\n"


def test_referentiel_interne_dans_la_vue(tmp_path: Path) -> None:
    model = tmp_path / "referentiels" / "codes" / "modele.schema.yaml"
    model.parent.mkdir(parents=True)
    model.write_bytes(INTERNAL)
    archived = [_obj("referentiels/codes/valeurs.json"), _obj("referentiels/pays/valeurs.json")]
    assert internal_referentiel_paths(tmp_path, archived) == ["referentiels/codes/valeurs.json"]


def test_referentiel_rendu_interne_par_l_archive(tmp_path: Path) -> None:
    archived = [
        _obj("referentiels/neuf/modele.schema.yaml", INTERNAL),
        _obj("referentiels/neuf/valeurs.json"),
        _obj("referentiels/public/modele.schema.yaml", PUBLIC),
    ]
    assert internal_referentiel_paths(tmp_path, archived) == [
        "referentiels/neuf/modele.schema.yaml",
        "referentiels/neuf/valeurs.json",
    ]


def test_chemins_de_l_archive_qui_passent_par_un_lien_de_la_vue(tmp_path: Path) -> None:
    """Ticket 280c9dc9 : un chemin de l'archive qui passe par un lien symbolique de la vue
    (le fichier, ou un dossier parent) fait refuser la restauration ; une suppression
    aussi."""
    outside = tmp_path / "serveur"
    outside.mkdir()
    view = tmp_path / "vue"
    (view / "governance" / "tags").mkdir(parents=True)
    os.symlink(str(outside / "askpass.sh"), view / "governance" / "regles.yaml")
    os.symlink(str(outside), view / "contrats")
    archived = [
        _obj("governance/regles.yaml"),
        _obj("governance/tags/pii.yaml"),
        _obj("contrats/ventes.ctr-x.contrat.yaml"),
        _obj("contrats/ventes.ctr-y.contrat.yaml", None),
        _obj("domaines/neuf.domain.yaml"),
    ]
    assert linked_paths(view, archived) == [
        "governance/regles.yaml",
        "contrats/ventes.ctr-x.contrat.yaml",
        "contrats/ventes.ctr-y.contrat.yaml",
    ]


# --- Ticket M5 (f1747d09) : droits par type et certification restreinte -------------------

_RAYON = "cartographie/objets/rayon/RAY-1.yaml"
_ASSET = "sources/boutique/assets/api/Livre.schema.yaml"


def _source_manifest(triage: list[dict[str, str]]) -> str:
    return dump_manifest(
        SourceManifest(
            slug="boutique",
            label="Boutique",
            type="git",
            connection="gh",
            parameters={"repository": "o/r", "branch": "main", "parsers": ["csharp"]},
            triage=list(triage),
        )
    )


def _rights(kinds: dict[str, tuple[str, ...]]) -> KindRights:
    caps = frozenset({"cartographie:read", "cartographie:write", "curation:write"})
    return KindRights((ProfileGrant(caps, kinds),))


def test_type_interdit_par_le_profil_refuse_a_la_restauration(tmp_path: Path) -> None:
    archived = [_obj(_RAYON, b"cle: RAY-1\nnom: Romans\n")]
    assert kind_forbidden_paths(tmp_path, archived, _rights({})) == []
    # « voir » seulement sur le type rayon : ni créer, ni modifier, ni supprimer.
    view_only = _rights({"cartographie-objet:rayon": ("view",)})
    assert kind_forbidden_paths(tmp_path, archived, view_only) == [_RAYON]
    target = tmp_path / _RAYON
    target.parent.mkdir(parents=True)
    target.write_bytes(b"cle: RAY-1\nnom: Romans\n")
    deleted = [_obj(_RAYON, None)]
    assert kind_forbidden_paths(tmp_path, deleted, view_only) == [_RAYON]
    # L'action compte : la modification seule permise, la suppression reste refusée.
    update_only = _rights({"cartographie-objet:rayon": ("view", "update")})
    assert kind_forbidden_paths(tmp_path, archived, update_only) == []
    assert kind_forbidden_paths(tmp_path, deleted, update_only) == [_RAYON]


def test_asset_et_regles_de_tri_suivent_le_genre_asset(tmp_path: Path) -> None:
    asset = [_obj(_ASSET, b"type: object\n")]
    no_asset = _rights({"asset": ()})
    assert kind_forbidden_paths(tmp_path, asset, no_asset) == [_ASSET]
    assert kind_forbidden_paths(tmp_path, asset, _rights({})) == []
    manifest = "sources/boutique/manifest.yaml"
    before = tmp_path / manifest
    before.parent.mkdir(parents=True)
    before.write_text(_source_manifest([]))
    rule = {"target": "object-name", "pattern": "Tmp*", "kind": "glob"}
    changed = [_obj(manifest, _source_manifest([rule]).encode())]
    no_rules = _rights({"asset": ("create", "update", "delete")})
    assert kind_forbidden_paths(tmp_path, changed, no_rules) == [manifest]
    same = [_obj(manifest, before.read_bytes())]
    assert kind_forbidden_paths(tmp_path, same, no_rules) == []


def test_certification_restreinte_posee_par_l_archive(tmp_path: Path) -> None:
    certs = tmp_path / "governance" / "certifications"
    certs.mkdir(parents=True)
    (certs / "or.yaml").write_text("id: or\nname: Or\ntag: certification/or\nrestricted: true\n")
    (certs / "bronze.yaml").write_text("id: bronze\nname: Bronze\ntag: certification/bronze\n")
    gold = b"type: object\nx-tags:\n  - certification/or\n"
    bronze = b"type: object\nx-tags:\n  - certification/bronze\n"
    assert restricted_certifications(tmp_path, [_obj(_ASSET, gold)]) == [(_ASSET, "or")]
    assert restricted_certifications(tmp_path, [_obj(_ASSET, bronze)]) == []
    # Déjà posé dans la vue, ou retiré : rien de nouveau.
    existing = tmp_path / _ASSET
    existing.parent.mkdir(parents=True)
    existing.write_bytes(gold)
    assert restricted_certifications(tmp_path, [_obj(_ASSET, gold)]) == []
    assert restricted_certifications(tmp_path, [_obj(_ASSET, bronze)]) == []
