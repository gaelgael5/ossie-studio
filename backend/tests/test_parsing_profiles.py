"""Profils de parsing (Gael, 08/12/2026) : des parseurs regroupés sous un nom, un parseur
pouvant être dans plusieurs profils ; une source Git choisit un profil et le **suit**."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.parsers.profiles import ProfileError, check_profile
from ossie_studio.sources.manifest import ManifestError, manifest_from_mapping
from tests.conftest import bootstrap_admin, create_plain_user, login
from tests.test_sources import _declare_local_git, _git_body, branch  # noqa: F401
from tests.test_space_rights import _as, _attach, _profile, _space, _user_in_team

PROFILES = "/api/parsing/profiles"
SPACE_SOURCE_CAPS = ["sources:read", "sources:declare"]


async def test_profil_cree_modifie_supprime(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    # Le profil fourni par la migration : de quoi choisir dès la première source.
    seeded = (await client.get(PROFILES)).json()["profiles"]
    assert [p["slug"] for p in seeded] == ["tous"]
    assert "jsonschema-demo" not in seeded[0]["parsers"]

    created = await client.post(
        PROFILES, json={"slug": "dotnet", "label": " .NET ", "parsers": ["csharp", "markdown"]}
    )
    assert created.status_code == 201, created.text
    assert created.json() == {"slug": "dotnet", "label": ".NET", "parsers": ["csharp", "markdown"]}
    # Un parseur peut être dans plusieurs profils.
    other = await client.post(
        PROFILES, json={"slug": "docs", "label": "Docs", "parsers": ["markdown", "markdown"]}
    )
    assert other.json()["parsers"] == ["markdown"]

    taken = await client.post(PROFILES, json={"slug": "dotnet", "label": "X", "parsers": ["apex"]})
    assert (taken.status_code, taken.json()["error"]) == (409, "parsing_profile_exists")

    updated = await client.put(
        f"{PROFILES}/dotnet",
        json={"label": ".NET et SQL", "parsers": ["csharp", "sqlserver-projet"]},
    )
    assert updated.json()["parsers"] == ["csharp", "sqlserver-projet"]
    labels = [p["label"] for p in (await client.get(PROFILES)).json()["profiles"]]
    assert labels == [".NET et SQL", "Docs", "Tous les parseurs"]

    assert (await client.delete(f"{PROFILES}/docs")).status_code == 204
    gone = await client.delete(f"{PROFILES}/docs")
    assert (gone.status_code, gone.json()["error"]) == (404, "parsing_profile_not_found")
    missing = await client.put(f"{PROFILES}/docs", json={"label": "Docs", "parsers": ["markdown"]})
    assert missing.status_code == 404


async def test_profil_refus_nommes(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    empty = await client.post(PROFILES, json={"slug": "Mauvais Slug", "label": " ", "parsers": []})
    assert empty.status_code == 400
    assert set(empty.json()["error_args"]["fields"]) == {
        "slug_invalid",
        "label_required",
        "parsers_required",
    }
    unknown = await client.post(PROFILES, json={"slug": "x", "label": "X", "parsers": ["cobol"]})
    assert unknown.json()["error"] == "parseur_unknown"
    assert unknown.json()["error_args"]["id"] == "cobol"
    clash = await client.post(
        PROFILES,
        json={"slug": "x", "label": "X", "parsers": ["sqlserver-projet", "jsonschema-demo"]},
    )
    assert clash.json()["error"] == "parseur_conflict"


async def test_profils_lus_avec_les_sources_ecrits_avec_parsing_manage(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    await create_plain_user(app, "lambda@example.org", "mot-de-passe-solide")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "lambda@example.org", "mot-de-passe-solide")
        read = await other.get(PROFILES)
        write = await other.post(PROFILES, json={"slug": "x", "label": "X", "parsers": ["apex"]})
    # Sans « sources:read » ni « parsing:read », rien ; sans « parsing:manage », pas
    # d'écriture.
    assert read.status_code == 403
    assert write.status_code == 403


async def test_listes_du_formulaire_lisibles_avec_les_droits_d_un_espace(
    client: AsyncClient, app: FastAPI
) -> None:
    """Ticket aa688624 : `sources:read` gagné par une équipe rattachée à un espace ouvre
    les deux listes globales du formulaire d'une source ; l'écriture reste globale."""
    await bootstrap_admin(client)
    space = await _space(app, "finance")
    _user_id, team = await _user_in_team(app, "zoe@example.org", "Data")
    await _attach(app, space, team, await _profile(app, "Sources", SPACE_SOURCE_CAPS))
    async with _as(app, "zoe@example.org") as zoe:
        for path in ("/api/parsing/code-plugins", PROFILES):
            listed = await zoe.get(path)
            assert listed.status_code == 200, (path, listed.text)
        write = await zoe.post(PROFILES, json={"slug": "x", "label": "X", "parsers": ["apex"]})
        assert write.status_code == 403
    # Sans aucun droit nulle part : 403 ; non connecté : 401.
    await create_plain_user(app, "rien@example.org", "motdepasse-solide")
    async with _as(app, "rien@example.org") as nobody:
        for path in ("/api/parsing/code-plugins", PROFILES):
            assert (await nobody.get(path)).status_code == 403
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        for path in ("/api/parsing/code-plugins", PROFILES):
            assert (await anon.get(path)).status_code == 401


def _git_manifest(**params: object) -> dict[str, object]:
    return {
        "version": 2,
        "slug": "cmd",
        "label": "Commandes",
        "type": "git",
        "connection": "c1",
        "parameters": {"repository": "org/api", "branch": "main", **params},
    }


def test_manifeste_git_avec_profil_sans_liste() -> None:
    manifest = manifest_from_mapping(_git_manifest(parsing_profile="dotnet"))
    assert manifest.parameters["parsing_profile"] == "dotnet"
    with pytest.raises(ManifestError) as exc:
        manifest_from_mapping(_git_manifest(parsing_profile=""))
    assert exc.value.fields == ["parsing_profile_invalid"]
    # Ni profil ni liste : un parseur reste obligatoire.
    with pytest.raises(ManifestError) as exc:
        manifest_from_mapping(_git_manifest())
    assert exc.value.fields == ["parsers_required"]


async def test_source_declaree_avec_un_profil_inconnu_refusee(
    branch: tuple[AsyncClient, str, str, str],  # noqa: F811
) -> None:
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    params = {"repository": "octocat/r0", "branch": "main", "parsing_profile": "absent"}
    r = await client.post(base, json=_git_body(connection_id, parameters=params))
    assert r.status_code == 400
    assert (r.json()["error"], r.json()["error_args"]["slug"]) == (
        "parsing_profile_not_found",
        "absent",
    )


async def test_la_source_suit_son_profil(
    branch: tuple[AsyncClient, str, str, str],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    from ossie_studio.sources import source_actions

    forge_strategy = source_actions.get_strategy
    await _declare_local_git(client, base, connection_id, tmp_path, monkeypatch)
    local_strategy = source_actions.get_strategy
    await client.post(PROFILES, json={"slug": "docs", "label": "Docs", "parsers": ["markdown"]})
    # La source passe de sa liste propre au profil « docs ».
    params = {"repository": "octocat/r0", "branch": "main", "parsing_profile": "docs"}
    # La modification vérifie la branche auprès de la forge factice ; la collecte lit le
    # dépôt local.
    monkeypatch.setattr(source_actions, "get_strategy", forge_strategy)
    put = await client.put(
        f"{base}/api-paiement",
        json={"label": "API paiement", "connection": connection_id, "parameters": params},
    )
    assert put.status_code == 200, put.text
    monkeypatch.setattr(source_actions, "get_strategy", local_strategy)
    listed = (await client.get(base)).json()["sources"]
    source = next(s for s in listed if s["slug"] == "api-paiement")
    assert source["parsers"] == ["markdown"]
    assert "parsers" not in source["parameters"]
    # Le profil change : la source suit, sans être modifiée.
    await client.put(f"{PROFILES}/docs", json={"label": "Docs", "parsers": ["jsonschema-demo"]})
    listed = (await client.get(base)).json()["sources"]
    assert next(s for s in listed if s["slug"] == "api-paiement")["parsers"] == ["jsonschema-demo"]
    collected = await client.post(f"{base}/api-paiement/collect")
    assert collected.status_code == 200, collected.text
    assert collected.json()["added"] == 2
    # Profil supprimé : la collecte est refusée en le nommant (et ne lance pas tout).
    await client.delete(f"{PROFILES}/docs")
    listed = (await client.get(base)).json()["sources"]
    assert next(s for s in listed if s["slug"] == "api-paiement")["parsers"] == []
    refused = await client.post(f"{base}/api-paiement/collect?force=true")
    assert refused.status_code == 400
    assert refused.json()["error"] == "parsing_profile_not_found"


def test_check_profile_slug_a_saut_de_ligne_final_refuse() -> None:
    # Ticket 8ac28bd1 : avec `match`, le `$` du motif acceptait « java\n » comme clé.
    with pytest.raises(ProfileError) as refused:
        check_profile("java\n", "Java", ["markdown"])
    assert refused.value.detail == {"fields": ["slug_invalid"]}
    assert check_profile("java-17", " Java ", ["markdown"]) == ("Java", ("markdown",))
