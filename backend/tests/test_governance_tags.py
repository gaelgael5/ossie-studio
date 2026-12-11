from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.governance.repo import Tag
from ossie_studio.governance.tags import (
    normalize_tag_id,
    tag_prefixes,
    validate_tag_fields,
)
from ossie_studio.governance.yaml_io import (
    TagImportError,
    export_tags_yaml,
    parse_tags_yaml,
)
from tests.conftest import create_plain_user, login
from tests.space_fixture import Rebased, forge_symlink, make_api_space

# --- Partie pure (normalisation, hiérarchie, YAML) ---------------------------

def test_normalisation_insensible_a_la_casse() -> None:
    assert normalize_tag_id("  Gouvernance/PII ") == "gouvernance/pii"


def test_prefixes_hierarchiques() -> None:
    assert tag_prefixes("gouvernance/pii/x") == [
        "gouvernance",
        "gouvernance/pii",
        "gouvernance/pii/x",
    ]


def test_validation_id_et_champs() -> None:
    assert validate_tag_fields("gouvernance/pii", {}, {}) == []
    assert "tag_id_required" in validate_tag_fields("", {}, {})
    assert "tag_id_invalid" in validate_tag_fields("Mauvais Tag", {}, {})
    assert "tag_links_invalid" in validate_tag_fields("ok", {"n": 3}, {})
    assert "tag_properties_invalid" in validate_tag_fields("ok", {}, {"k": {"nested": 1}})


def test_yaml_aller_retour() -> None:
    tag = Tag(
        id="gouvernance/donnees-personnelles",
        owner="equipe-data",
        description="Objet qui contient des données personnelles.",
        links={"politique": "https://exemple.org/politique"},
        properties={"conservationJours": 90},
    )
    text = export_tags_yaml([tag])
    parsed = parse_tags_yaml(text)
    assert len(parsed) == 1
    assert parsed[0].id == tag.id
    assert parsed[0].owner == "equipe-data"
    assert parsed[0].properties["conservationJours"] == 90
    assert parsed[0].links["politique"] == "https://exemple.org/politique"


def test_yaml_import_normalise_la_casse() -> None:
    parsed = parse_tags_yaml("- id: Gouvernance/PII\n  info:\n    owner: x\n")
    assert parsed[0].id == "gouvernance/pii"


def test_yaml_import_invalide_rejete() -> None:
    with pytest.raises(TagImportError):
        parse_tags_yaml("- id: 'Tag Invalide'\n")


# --- API ---------------------------------------------------------------------

@pytest.fixture
async def admin(client: AsyncClient, app: FastAPI, tmp_path: Path) -> Rebased:
    # La gouvernance vit dans le dépôt de l'espace : routes de la branche.
    return Rebased(client, await make_api_space(client, app, tmp_path))


def _stored(listing: dict[str, list[dict[str, object]]]) -> list[object]:
    """Tags enregistrés dans le vocabulaire (sans ceux posés par les règles
    fournies et pas encore enregistrés, bug 44931826)."""
    return [t["id"] for t in listing["tags"] if t["stored"]]


async def test_tags_des_regles_fournies_visibles_sans_ecriture(admin: Rebased) -> None:
    """Bug 44931826 : espace neuf, aucune règle enregistrée — les tags posés par
    les règles fournies actives apparaissent, avec leurs règles."""
    tags = {t["id"]: t for t in (await admin.get("/api/governance/tags")).json()["tags"]}
    service = tags["technique/service"]
    assert service["stored"] is False
    assert "C# — contrôleurs ASP.NET" in service["rules"]
    # Le modifier l'enregistre dans le vocabulaire.
    r = await admin.put("/api/governance/tags/technique/service", json={"description": "API"})
    assert r.status_code == 200, r.text
    tags = {t["id"]: t for t in (await admin.get("/api/governance/tags")).json()["tags"]}
    assert tags["technique/service"]["stored"] is True
    assert tags["technique/service"]["description"] == "API"
    # Un tag inconnu des règles reste introuvable.
    assert (await admin.put("/api/governance/tags/inconnu/x", json={})).status_code == 404


async def test_creer_et_lister_un_tag(admin: Rebased) -> None:
    created = await admin.post(
        "/api/governance/tags",
        json={
            "id": "Gouvernance/Donnees-Personnelles",
            "owner": "equipe-data",
            "description": "PII",
            "links": {"politique": "https://exemple.org/p"},
            "properties": {"conservationJours": 90},
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["id"] == "gouvernance/donnees-personnelles"  # normalisé
    assert body["properties"]["conservationJours"] == 90

    listing = await admin.get("/api/governance/tags")
    assert _stored(listing.json()) == ["gouvernance/donnees-personnelles"]


async def test_tag_ecrit_sur_un_lien_du_depot_refuse_sans_toucher_la_cible(
    admin: Rebased,
    legacy_symlinks: None,
) -> None:
    """Tickets 280c9dc9 et 15e80eea : le fichier du tag est, sur la forge, un lien
    symbolique vers un fichier du serveur. Le tag n'est pas lu (il n'existe pas), et
    l'écrire est refusé par un code nommé — pas une erreur 500 — sans toucher la cible."""
    victim = admin.space.tmp / "secret-du-serveur.env"
    victim.write_text("SECRET=hunter2\n")
    forge_symlink(admin.space, {"governance/tags/gouvernance/pii.yaml": str(victim)})
    assert "gouvernance/pii" not in _stored((await admin.get("/api/governance/tags")).json())
    created = await admin.post("/api/governance/tags", json={"id": "gouvernance/pii"})
    # 409 et non plus 502 : un refus, pas une panne (décision de Gael, ticket 2850728e).
    assert created.status_code == 409, created.text
    assert created.json()["error"] == "draft_path_invalid"
    assert victim.read_text() == "SECRET=hunter2\n"
    # Un tag ordinaire s'écrit toujours.
    other = await admin.post("/api/governance/tags", json={"id": "gouvernance/autre"})
    assert other.status_code == 201, other.text


async def test_casse_designe_le_meme_tag(admin: Rebased) -> None:
    await admin.post("/api/governance/tags", json={"id": "Gouvernance/PII"})
    again = await admin.post("/api/governance/tags", json={"id": "gouvernance/pii"})
    assert again.status_code == 409
    assert again.json()["error"] == "tag_id_taken"


async def test_id_invalide_refuse(admin: Rebased) -> None:
    response = await admin.post("/api/governance/tags", json={"id": "tag invalide"})
    assert response.status_code == 400
    assert "tag_id_invalid" in response.json()["error_args"]["fields"]


async def test_modifier_et_supprimer(admin: Rebased) -> None:
    await admin.post("/api/governance/tags", json={"id": "gouvernance/pii", "owner": "a"})
    updated = await admin.put(
        "/api/governance/tags/gouvernance/pii", json={"owner": "equipe-data", "description": "d"}
    )
    assert updated.status_code == 200
    assert updated.json()["owner"] == "equipe-data"

    deleted = await admin.delete("/api/governance/tags/gouvernance/pii")
    assert deleted.status_code == 204
    assert _stored((await admin.get("/api/governance/tags")).json()) == []
    # Supprimer un tag absent → 404.
    assert (await admin.delete("/api/governance/tags/gouvernance/pii")).status_code == 404


async def test_export_puis_import(admin: Rebased) -> None:
    await admin.post(
        "/api/governance/tags",
        json={"id": "gouvernance/pii", "owner": "equipe-data", "description": "PII"},
    )
    exported = await admin.get("/api/governance/tags/export")
    assert exported.status_code == 200
    text = exported.json()["yaml"]
    assert "gouvernance/pii" in text

    # On vide puis on réimporte : le vocabulaire revient.
    await admin.delete("/api/governance/tags/gouvernance/pii")
    imported = await admin.post("/api/governance/tags/import", json={"yaml": text})
    assert imported.status_code == 200
    assert imported.json()["imported"] == 1
    assert _stored((await admin.get("/api/governance/tags")).json()) == ["gouvernance/pii"]


async def test_import_invalide_refuse(admin: Rebased) -> None:
    response = await admin.post(
        "/api/governance/tags/import", json={"yaml": "- id: 'Tag Invalide'\n"}
    )
    assert response.status_code == 400
    assert response.json()["error"] == "tag_import_invalid"


@pytest.fixture
async def user_client(admin: Rebased, app: FastAPI) -> AsyncIterator[Rebased]:
    await create_plain_user(app, "simple@example.org", "mot-de-passe-simple")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as second:
        await login(second, "simple@example.org", "mot-de-passe-simple")
        yield Rebased(second, admin.space)


async def test_non_admin_refuse(user_client: Rebased) -> None:
    assert (await user_client.get("/api/governance/tags")).status_code == 403
    created = await user_client.post("/api/governance/tags", json={"id": "x"})
    assert created.status_code == 403


# --- Fichiers de tags écrits à la main (ticket cd5968b4) -----------------------


def _put(root: Path, rel: str, data: bytes) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(data)


def _unsafe_tag_tree(root: Path) -> None:
    """Un tag écrit à la main dont l'identifiant ne peut pas devenir un chemin (`A B`), à
    côté d'un tag sain."""
    _put(root, "governance/tags/casse.yaml", b'id: "A B"\ninfo: {description: X}\n')
    _put(root, "governance/tags/sain.yaml", b"id: sain\n")


def test_tag_id_invalide_signale_le_fichier_sans_faire_echouer_la_validation(
    tmp_path: Path,
) -> None:
    """Ticket cd5968b4, constat 1, comme a1f86c01 pour les classifications : `tag_path`
    levait et faisait échouer la validation de tout l'espace."""
    from ossie_studio.governance.rules import GovernanceRule

    _unsafe_tag_tree(tmp_path)
    findings = {(f.path, f.message_code) for f in GovernanceRule().check(tmp_path)}
    assert ("governance/tags/casse.yaml", "governance_id_invalid") in findings
    assert not any(path.endswith("sain.yaml") for path, _code in findings)


def test_tag_id_invalide_ecarte_de_la_liste_mcp(tmp_path: Path) -> None:
    """Ticket cd5968b4, constat 1 : la liste MCP des tags rend les autres tags au lieu
    d'échouer."""
    from ossie_studio.mcp_surface import document_type_lists
    from ossie_studio.mcp_surface.document_type_base import ListQuery

    _unsafe_tag_tree(tmp_path)
    listed = document_type_lists.tags(tmp_path, ListQuery({}, {}))
    assert [i.path for i in listed] == ["governance/tags/sain.yaml"]


def test_tag_mal_range_a_cote_d_un_fichier_non_utf8_la_passe_va_au_bout(
    tmp_path: Path,
) -> None:
    """Ticket cd5968b4, constat 2, comme cd2326e5 : chercher le fichier d'un tag mal rangé
    relisait tous les fichiers de tags en UTF-8 ; un fichier Latin-1 faisait lever la
    règle. Il est nommé par « fichier illisible » et le tag mal rangé reste signalé."""
    from ossie_studio.drafts.validation import ParseableRule, run_rules
    from ossie_studio.governance.rules import GovernanceRule

    # Identifiant `beta` écrit par un échappement YAML : le fichier ne contient pas
    # « beta » en clair, la recherche les parcourt donc tous, quel que soit l'ordre.
    _put(tmp_path, "governance/tags/alpha.yaml", b'id: "\\x62eta"\n')
    _put(
        tmp_path,
        "governance/tags/latin.yaml",
        "id: latin\ninfo: {description: Été}\n".encode("latin-1"),
    )
    findings = run_rules(tmp_path, [ParseableRule(), GovernanceRule()])
    codes = {(f.path, f.message_code) for f in findings}
    assert ("governance/tags/latin.yaml", "file_unreadable") in codes
    assert any(code == "tag_id_mismatch" for _path, code in codes)


def test_tag_sans_id_dans_un_sous_dossier_constat_sur_le_fichier(tmp_path: Path) -> None:
    """Ticket 29c0e047, constat 1 : sans clé `id`, l'identifiant d'un tag est son chemin
    sous `governance/tags/` (`sous/A B`) ; `_file_declaring` le comparait au seul nom du
    fichier (`A B`) et posait `governance_id_invalid` sur le dossier."""
    from ossie_studio.governance.rules import GovernanceRule

    _put(tmp_path, "governance/tags/sous/A B.yaml", b"info: {description: X}\n")
    _put(tmp_path, "governance/tags/sain.yaml", b"id: sain\n")
    findings = {(f.path, f.message_code) for f in GovernanceRule().check(tmp_path)}
    assert findings == {("governance/tags/sous/A B.yaml", "governance_id_invalid")}


def test_tag_mal_range_rattache_a_son_fichier_par_l_id_exact(tmp_path: Path) -> None:
    """Ticket 29c0e047, constat 2 : la recherche par sous-chaîne rattachait le tag `rgpd`
    au fichier de `rgpd-sensible`. L'identifiant `rgpd` est écrit par un échappement YAML :
    seul le fichier voisin contient « rgpd » en clair."""
    from ossie_studio.governance.rules import GovernanceRule

    _put(tmp_path, "governance/tags/rgpd-sensible.yaml", b"id: rgpd-sensible\n")
    _put(tmp_path, "governance/tags/autre.yaml", b'id: "\\x72gpd"\n')
    findings = {(f.path, f.message_code) for f in GovernanceRule().check(tmp_path)}
    assert findings == {("governance/tags/autre.yaml", "tag_id_mismatch")}


def test_fichier_d_un_tag_introuvable_aucun_chemin_invente(tmp_path: Path) -> None:
    """Ticket 29c0e047, constat 2 : sans correspondance, le constat nommait
    `governance/tags/<id>.yaml`, un fichier qui n'existe pas ; il tombe sur le dossier."""
    from ossie_studio.governance.rules import _tag_file_of

    _put(tmp_path, "governance/tags/rgpd-sensible.yaml", b"id: rgpd-sensible\n")
    assert _tag_file_of(tmp_path, "rgpd") == "governance/tags"


# --- Ticket 2850728e, constat 3 : les listes de la règle de gouvernance ne suivent aucun lien


def test_fichier_declarant_ne_lit_pas_a_travers_un_lien(tmp_path: Path) -> None:
    """Ticket 2850728e, constat 3 : le `rglob` de `_file_declaring` lisait un fichier lié
    (rangé avant le vrai) et y posait le constat ; un lien désigne un fichier du serveur,
    il n'est jamais lu (`tree_guard`)."""
    from ossie_studio.governance.rules import GovernanceRule

    view, outside = tmp_path / "vue", tmp_path / "dehors"
    _put(outside, "faux.yaml", b'id: "A B"\n')
    _put(view, "governance/tags/vrai.yaml", b'id: "A B"\n')
    (view / "governance/tags/a-lien.yaml").symlink_to(outside / "faux.yaml")
    findings = {(f.path, f.message_code) for f in GovernanceRule().check(view)}
    assert findings == {("governance/tags/vrai.yaml", "governance_id_invalid")}


@pytest.mark.parametrize("linked", ["dossier_source", "manifeste"])
def test_profils_d_une_source_liee_jamais_lus(tmp_path: Path, linked: str) -> None:
    """Ticket 2850728e, constat 3 : le `glob` des manifestes de `_rules_and_profiles`
    traversait un dossier de source lié (ou un manifeste lié) et recopiait dans un
    constat les profils lus hors de la vue."""
    from ossie_studio.governance.rules import GovernanceRule
    from tests.test_raw_explorer import _manifest

    view, outside = tmp_path / "vue", tmp_path / "dehors"
    text = _manifest(
        "crm", "snowflake", database="DB", relation_profiles=["profil-secret"]
    ).encode()
    _put(outside, "crm/manifest.yaml", text)
    (view / "sources").mkdir(parents=True)
    if linked == "dossier_source":
        (view / "sources/crm").symlink_to(outside / "crm")
    else:
        (view / "sources/crm").mkdir()
        (view / "sources/crm/manifest.yaml").symlink_to(outside / "crm/manifest.yaml")
    findings = GovernanceRule().check(view)
    assert not any("profil-secret" in f.args.values() for f in findings)
    assert not any(f.path.startswith("sources/crm") for f in findings)
