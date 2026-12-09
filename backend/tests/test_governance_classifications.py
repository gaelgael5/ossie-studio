from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.governance import actions
from ossie_studio.governance.classifications import derive_scheme_id
from ossie_studio.governance.repo import Scheme
from ossie_studio.governance.yaml_io import (
    SchemeImportError,
    export_scheme_yaml,
    parse_scheme_yaml,
)
from tests.conftest import create_plain_user, login
from tests.space_fixture import Rebased, forge_edit, make_api_space


@pytest.fixture
async def admin(client: AsyncClient, app: FastAPI, tmp_path: Path) -> Rebased:
    # La gouvernance vit dans le dépôt de l'espace : routes de la branche.
    return Rebased(client, await make_api_space(client, app, tmp_path))


def _schemes(payload: dict) -> list[dict]:
    return payload["schemes"]


async def test_espace_neuf_sans_gouvernance(admin: Rebased) -> None:
    # Plus de schéma installé d'office : la gouvernance d'un espace vit dans son
    # dépôt, elle commence vide (et s'importe au besoin).
    listing = await admin.get("/api/governance/classifications")
    assert listing.status_code == 200
    assert _schemes(listing.json()) == []


SCHEME_YAML = """id: classification
name: Classification
is_primary: true
levels:
  - {name: Public, short_name: PUB, rank: 1}
  - {name: Interne, short_name: INT, rank: 2}
  - {name: Confidentiel, short_name: CONF, rank: 3}
  - {name: Restreint, short_name: RESTR, rank: 4}
"""


async def test_creer_schema_et_gerer_niveaux(admin: Rebased) -> None:
    created = await admin.post(
        "/api/governance/classifications", json={"name": "Sensibilité"}
    )
    assert created.status_code == 201, created.text
    scheme_id = created.json()["id"]
    assert scheme_id == "sensibilite"  # id dérivé du nom

    a = await admin.post(
        f"/api/governance/classifications/{scheme_id}/levels",
        json={"name": "Bas", "short_name": "BAS", "rank": 1},
    )
    b = await admin.post(
        f"/api/governance/classifications/{scheme_id}/levels",
        json={"name": "Haut", "short_name": "HAUT", "rank": 2},
    )
    assert a.status_code == 201 and b.status_code == 201
    # Réordonner : Haut avant Bas.
    reorder = await admin.put(
        f"/api/governance/classifications/{scheme_id}/levels",
        json={"order": [b.json()["id"], a.json()["id"]]},
    )
    assert reorder.status_code == 200
    listing = (await admin.get("/api/governance/classifications")).json()
    scheme = next(s for s in _schemes(listing) if s["id"] == scheme_id)
    assert [lv["name"] for lv in scheme["levels"]] == ["Haut", "Bas"]
    # Supprimer un niveau.
    assert (
        await admin.delete(f"/api/governance/classifications/{scheme_id}/levels/{a.json()['id']}")
    ).status_code == 204


async def test_id_immuable_au_renommage(admin: Rebased) -> None:
    created = await admin.post("/api/governance/classifications", json={"name": "Sensibilité"})
    scheme_id = created.json()["id"]
    updated = await admin.put(
        f"/api/governance/classifications/{scheme_id}",
        json={"name": "Tout autre nom", "display_order": 2},
    )
    assert updated.status_code == 200
    assert updated.json()["id"] == scheme_id
    assert updated.json()["name"] == "Tout autre nom"


async def test_import_id_existant_refuse(admin: Rebased) -> None:
    await admin.post("/api/governance/classifications/import", json={"yaml": SCHEME_YAML})
    response = await admin.post(
        "/api/governance/classifications", json={"id": "classification", "name": "Doublon"}
    )
    assert response.status_code == 409
    assert response.json()["error"] == "scheme_id_taken"


async def test_niveaux_uniques_et_sans_virgule(admin: Rebased) -> None:
    created = await admin.post("/api/governance/classifications", json={"name": "Éch"})
    scheme_id = created.json()["id"]
    await admin.post(
        f"/api/governance/classifications/{scheme_id}/levels",
        json={"name": "A", "short_name": "A"},
    )
    same_name = await admin.post(
        f"/api/governance/classifications/{scheme_id}/levels",
        json={"name": "A", "short_name": "B"},
    )
    assert same_name.status_code == 409
    assert same_name.json()["error"] == "level_name_taken"
    same_short = await admin.post(
        f"/api/governance/classifications/{scheme_id}/levels",
        json={"name": "C", "short_name": "A"},
    )
    assert same_short.json()["error"] == "level_short_name_taken"
    comma = await admin.post(
        f"/api/governance/classifications/{scheme_id}/levels",
        json={"name": "X, Y", "short_name": "XY"},
    )
    assert "level_name_comma" in comma.json()["error_args"]["fields"]


async def test_multivaleurs_pas_principal(admin: Rebased) -> None:
    response = await admin.post(
        "/api/governance/classifications",
        json={"name": "Catégories", "multi_value": True, "is_primary": True},
    )
    assert response.status_code == 400
    assert "scheme_primary_multivalue" in response.json()["error_args"]["fields"]


async def test_un_seul_schema_principal(admin: Rebased) -> None:
    # Autrefois garanti par la base ; désormais une erreur de validation qui
    # bloque la publication.
    await admin.post("/api/governance/classifications/import", json={"yaml": SCHEME_YAML})
    second = await admin.post(
        "/api/governance/classifications", json={"name": "Nouveau principal", "is_primary": True}
    )
    assert second.status_code == 201
    log = (await admin.client.get(f"{admin.space.base}/draft/validation")).json()
    codes = {(e["message_code"], e["blocking"]) for e in log["entries"]}
    assert ("classification_primary_duplicate", True) in codes


async def test_export_puis_import_yaml(admin: Rebased) -> None:
    await admin.post("/api/governance/classifications/import", json={"yaml": SCHEME_YAML})
    exported = await admin.get("/api/governance/classifications/classification/export")
    assert exported.status_code == 200
    text = exported.json()["yaml"].replace("id: classification", "id: tlp").replace(
        "name: Classification", "name: TLP"
    )
    imported = await admin.post("/api/governance/classifications/import", json={"yaml": text})
    assert imported.status_code == 201, imported.text
    assert imported.json()["id"] == "tlp"
    listing = (await admin.get("/api/governance/classifications")).json()
    assert any(s["id"] == "tlp" and len(s["levels"]) == 4 for s in _schemes(listing))


@pytest.fixture
async def user_client(admin: Rebased, app: FastAPI) -> AsyncIterator[Rebased]:
    await create_plain_user(app, "simple@example.org", "mot-de-passe-simple")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as second:
        await login(second, "simple@example.org", "mot-de-passe-simple")
        yield Rebased(second, admin.space)


async def test_non_admin_refuse(user_client: Rebased) -> None:
    assert (await user_client.get("/api/governance/classifications")).status_code == 403
    created = await user_client.post("/api/governance/classifications", json={"name": "X"})
    assert created.status_code == 403


# --- Identifiant déduit du nom : la règle commune des slugs (ticket 9feb017e) ------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Œuvres protégées", "oeuvres-protegees"),
        ("Straße", "strasse"),
        ("Cæsar", "caesar"),
        ("Sensibilité", "sensibilite"),  # sans ces lettres : comme avant
        ("a" * 63 + " b", "a" * 63),  # coupé à 64 sans tiret final
        ("???", ""),
        ("機密性", ""),
    ],
)
def test_derive_scheme_id_suit_slugify(name: str, expected: str) -> None:
    assert derive_scheme_id(name) == expected


def test_creer_un_schema_sans_id_identifiant_de_la_regle_commune(tmp_path: Path) -> None:
    created = actions.create_scheme(tmp_path, {"name": "Œuvres protégées"}, [])
    assert created.id == "oeuvres-protegees"
    assert (tmp_path / "governance/classifications/oeuvres-protegees.yaml").is_file()
    # Sans lettre latine ni chiffre : refusé, pas d'identifiant de repli.
    with pytest.raises(actions.GovernanceRefused) as refused:
        actions.create_scheme(tmp_path, {"name": "???"}, [])
    assert (refused.value.status, refused.value.detail) == (400, {"fields": ["scheme_id_invalid"]})


async def test_route_creer_sans_id_identifiant_de_la_regle_commune(admin: Rebased) -> None:
    created = await admin.post("/api/governance/classifications", json={"name": "Cæsar"})
    assert (created.status_code, created.json()["id"]) == (201, "caesar")
    refused = await admin.post("/api/governance/classifications", json={"name": "機密性"})
    assert refused.status_code == 400, refused.text


# --- Identifiant fourni à l'import (ticket be10c691) -------------------------------------

_LEVELS = "levels:\n- name: Haut\n  short_name: H\n"


@pytest.mark.parametrize(
    "given",
    [
        '"Sensibilité Données"',
        "RGPD",
        '" rgpd "',
        '"a/b"',
        '".cache"',
        "12",
        "[a, b]",
        "a" * 65,
    ],
)
def test_import_id_fourni_mal_forme_refuse(given: str) -> None:
    with pytest.raises(SchemeImportError) as refused:
        parse_scheme_yaml(f"id: {given}\nname: Sensibilité\n{_LEVELS}")
    assert str(refused.value).startswith("id")


@pytest.mark.parametrize("given", ['""', '"   "', "null"])
def test_import_id_vide_deduit_du_nom(given: str) -> None:
    assert parse_scheme_yaml(f"id: {given}\nname: Sensibilité\n{_LEVELS}").id == "sensibilite"


def test_import_sans_id_nom_inexploitable_refuse() -> None:
    with pytest.raises(SchemeImportError):
        parse_scheme_yaml(f"name: 機密性\n{_LEVELS}")


def test_import_aller_retour_de_l_export_garde_l_identifiant() -> None:
    parsed = parse_scheme_yaml(SCHEME_YAML)
    scheme = Scheme(parsed.id, parsed.name, "", "", False, True)
    assert parse_scheme_yaml(export_scheme_yaml(scheme, [])).id == "classification"


async def test_route_import_id_irregulier_400_jamais_404(admin: Rebased) -> None:
    url = "/api/governance/classifications/import"
    rgpd = SCHEME_YAML.replace("classification", "rgpd")
    assert (await admin.post(url, json={"yaml": rgpd})).status_code == 201
    for text in (
        f'id: "Sensibilité Données"\nname: S\n{_LEVELS}',
        f"id: RGPD\nname: R\n{_LEVELS}",
        f'id: "a/b"\nname: X\n{_LEVELS}',
        f"name: 機密性\n{_LEVELS}",
    ):
        refused = await admin.post(url, json={"yaml": text})
        assert (refused.status_code, refused.json()["error"]) == (400, "scheme_import_invalid")
    listing = (await admin.get("/api/governance/classifications")).json()
    assert [s["id"] for s in _schemes(listing)] == ["rgpd"]


def test_import_sans_id_identifiant_de_la_regle_commune() -> None:
    parsed = parse_scheme_yaml("name: Straße\nlevels:\n- name: Haut\n  short_name: H\n")
    assert parsed.id == "strasse"


def _unsafe_ids_tree(root: Path) -> None:
    """Deux fichiers écrits à la main dont l'identifiant ne peut pas devenir un nom de
    fichier (`a/b`), à côté de fichiers sains — dont un schéma à corriger."""
    files = {
        "governance/classifications/casse.yaml": 'id: "a/b"\nname: Cassé\n',
        "governance/classifications/sain.yaml": "id: sain\nname: Sain\n",
        "governance/classifications/sans-nom.yaml": "id: sans-nom\nname: ''\n",
        "governance/certifications/mauvaise.yaml": 'id: "x/y"\nname: X\nrank: 1\ntag: a/b\n',
        "governance/certifications/or.yaml": "id: or\nname: Or\nrank: 1\ntag: certif/or\n",
        # Sans `id` : l'identifiant est le nom du fichier, ici « .cache », refusé aussi.
        "governance/classifications/.cache.yaml": "name: Caché\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def test_identifiant_avec_barre_signale_le_fichier_sans_faire_echouer_la_validation(
    tmp_path: Path,
) -> None:
    """Ticket a1f86c01 : un identifiant « a/b » écrit à la main faisait lever
    `InvalidGovernanceId` et échouer la validation de tout l'espace ; le fichier est
    désormais nommé dans un problème, et les autres fichiers sont toujours contrôlés."""
    from ossie_studio.governance.rules import GovernanceAssetsRule, GovernanceRule

    _unsafe_ids_tree(tmp_path)
    findings = {(f.path, f.message_code) for f in GovernanceRule().check(tmp_path)}
    assert ("governance/classifications/casse.yaml", "governance_id_invalid") in findings
    assert ("governance/certifications/mauvaise.yaml", "governance_id_invalid") in findings
    assert ("governance/classifications/.cache.yaml", "governance_id_invalid") in findings
    assert ("governance/classifications/sans-nom.yaml", "scheme_name_required") in findings
    assert not any(path.endswith(("sain.yaml", "or.yaml")) for path, _code in findings)
    changed = {"governance/certifications/mauvaise.yaml"}
    assert GovernanceAssetsRule().dependents(tmp_path, changed) == {}


def test_identifiant_avec_barre_ecarte_des_listes_mcp(tmp_path: Path) -> None:
    """Ticket a1f86c01 : la liste MCP des classifications et des certifications rend les
    autres documents au lieu d'échouer."""
    from ossie_studio.mcp_surface import document_type_lists
    from ossie_studio.mcp_surface.document_type_base import ListQuery

    _unsafe_ids_tree(tmp_path)
    query = ListQuery({}, {})
    schemes = document_type_lists.classifications(tmp_path, query)
    assert sorted(i.path for i in schemes) == [
        "governance/classifications/sain.yaml",
        "governance/classifications/sans-nom.yaml",
    ]
    certs = document_type_lists.certifications(tmp_path, query)
    assert [i.path for i in certs] == ["governance/certifications/or.yaml"]


# --- Identifiant fourni à la création (décision de Gael, tickets be10c691 et 9feb017e) ---


@pytest.mark.parametrize(
    "given", ["Mon Schéma", "RGPD", " rgpd ", "rgpd ", "a/b", ".cache", "a--b", "a" * 65]
)
def test_creer_un_schema_id_fourni_invalide_refuse(tmp_path: Path, given: str) -> None:
    """Décision de Gael : un identifiant fourni invalide est refusé partout, à la création
    comme à l'import ; avant, la création le ramenait en silence (« Mon Schéma » devenait
    `mon-schema`). Rien n'est écrit."""
    with pytest.raises(actions.GovernanceRefused) as refused:
        actions.create_scheme(tmp_path, {"id": given, "name": "Sensibilité"}, [])
    assert refused.value.status == 400
    assert refused.value.detail == {"fields": ["scheme_id_malformed"]}
    assert not (tmp_path / "governance/classifications").exists()


@pytest.mark.parametrize("given", ["", "   "])
def test_creer_un_schema_sans_id_le_deduit_du_nom(tmp_path: Path, given: str) -> None:
    created = actions.create_scheme(tmp_path, {"id": given, "name": "Sensibilité"}, [])
    assert created.id == "sensibilite"


def test_creer_un_schema_id_fourni_valide_garde(tmp_path: Path) -> None:
    created = actions.create_scheme(tmp_path, {"id": "rgpd-2", "name": "Sensibilité"}, [])
    assert created.id == "rgpd-2"
    assert (tmp_path / "governance/classifications/rgpd-2.yaml").is_file()


async def test_route_creer_id_fourni_invalide_400(admin: Rebased) -> None:
    refused = await admin.post(
        "/api/governance/classifications", json={"id": "Mon Schéma", "name": "Mon schéma"}
    )
    assert refused.status_code == 400, refused.text
    assert "scheme_id_malformed" in refused.json()["error_args"]["fields"]
    listing = (await admin.get("/api/governance/classifications")).json()
    assert _schemes(listing) == []


# --- `_safe_name` durci (décision de Gael, ticket 3378fc8e) -------------------------------


@pytest.mark.parametrize("value", ["a b", "a\tb", "a\nb", "x\x00y", "a\x01b", "a\x7fb", " rgpd"])
def test_nom_de_fichier_de_gouvernance_refuse_espaces_et_controles(value: str) -> None:
    from ossie_studio.governance.repo import InvalidGovernanceId, cert_path, scheme_path

    for path_of in (scheme_path, cert_path):
        with pytest.raises(InvalidGovernanceId):
            path_of(value)


def test_nom_de_fichier_de_gouvernance_accepte_ce_que_le_code_produit() -> None:
    from ossie_studio.governance.repo import cert_path, new_id, scheme_path

    assert scheme_path("niveau-de-confidentialite").endswith("/niveau-de-confidentialite.yaml")
    # Un fichier existant au nom non canonique, sans espace, reste lisible (ticket 3378fc8e).
    assert scheme_path("RGPD").endswith("/RGPD.yaml")
    cert = new_id()
    assert cert_path(cert).endswith(f"/{cert}.yaml")


def _spaced_ids_tree(root: Path) -> None:
    """Fichiers écrits à la main dont l'identifiant porte un espace ou un caractère de
    contrôle, à côté de fichiers sains."""
    files = {
        "governance/classifications/espace.yaml": 'id: "a b"\nname: Espacé\n',
        "governance/classifications/controle.yaml": 'id: "a\\x01b"\nname: Contrôle\n',
        # Sans `id` : l'identifiant est le nom du fichier, qui porte une espace.
        "governance/classifications/mon schema.yaml": "name: Mon schéma\n",
        "governance/classifications/sain.yaml": "id: sain\nname: Sain\n",
        "governance/certifications/espace.yaml": 'id: "c d"\nname: C\nrank: 1\nslug: c-d\n',
        "governance/certifications/or.yaml": (
            "id: or\nname: Or\nrank: 1\nslug: or\ntag: certif/or\n"
        ),
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def test_identifiant_a_espace_signale_sur_son_fichier_et_ecarte(tmp_path: Path) -> None:
    """Décision de Gael, ticket 3378fc8e : un fichier écrit à la main dont l'identifiant porte
    une espace ou un caractère de contrôle est signalé sur son chemin et écarté ; la
    validation, les listes MCP et les autres documents fonctionnent."""
    from ossie_studio.governance.rules import GovernanceRule
    from ossie_studio.mcp_surface import document_type_lists
    from ossie_studio.mcp_surface.document_type_base import ListQuery

    _spaced_ids_tree(tmp_path)
    findings = {(f.path, f.message_code) for f in GovernanceRule().check(tmp_path)}
    for rel in (
        "governance/classifications/espace.yaml",
        "governance/classifications/controle.yaml",
        "governance/classifications/mon schema.yaml",
        "governance/certifications/espace.yaml",
    ):
        assert (rel, "governance_id_invalid") in findings, rel
    assert not any(path.endswith(("sain.yaml", "or.yaml")) for path, _code in findings)
    query = ListQuery({}, {})
    schemes = document_type_lists.classifications(tmp_path, query)
    assert [i.path for i in schemes] == ["governance/classifications/sain.yaml"]
    certs = document_type_lists.certifications(tmp_path, query)
    assert [i.path for i in certs] == ["governance/certifications/or.yaml"]


def test_certification_a_identifiant_invalide_introuvable_par_son_slug(tmp_path: Path) -> None:
    """Ticket 3378fc8e : le localisateur d'une certification par son slug ne lève plus sur un
    fichier écarté (identifiant à espace) ; les autres se localisent comme avant."""
    from ossie_studio.mcp_surface.document_types import _certification

    _spaced_ids_tree(tmp_path)
    assert _certification(tmp_path, {"slug": "c-d"}).path is None
    assert _certification(tmp_path, {"slug": "or"}).path == "governance/certifications/or.yaml"


async def test_route_fichier_a_identifiant_espace_le_reste_de_l_ecran_fonctionne(
    admin: Rebased,
) -> None:
    """Décision de Gael, ticket 3378fc8e : un fichier de classification écrit à la main avec
    `id: "a b"` sur la branche ne casse pas l'écran — la liste répond, un schéma sain se
    crée et se modifie ; le fichier fautif répond « introuvable » par son identifiant."""
    forge_edit(
        admin.space,
        {"governance/classifications/espace.yaml": 'id: "a b"\nname: Espacé\n'},
    )
    created = await admin.post("/api/governance/classifications", json={"name": "Sain"})
    assert created.status_code == 201, created.text
    updated = await admin.put(
        "/api/governance/classifications/sain", json={"name": "Sain renommé"}
    )
    assert updated.status_code == 200, updated.text
    listing = await admin.get("/api/governance/classifications")
    assert listing.status_code == 200, listing.text
    assert "sain" in [s["id"] for s in _schemes(listing.json())]
    faulty = await admin.put("/api/governance/classifications/a b", json={"name": "X"})
    assert faulty.status_code == 404
