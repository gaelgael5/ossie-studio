"""Résumé du brouillon, signal « a changé côté publié » objet par objet, et
lecture de la vue publiée (?view=published), sauvegarde du brouillon en archive."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.authz.kind_rights import KindRights, ProfileGrant
from ossie_studio.drafts import archive as archive_module
from tests.space_fixture import ApiSpace, forge_edit, forge_symlink, make_api_space

# Un objet que l'écran écrit sans réseau : un contrat de l'espace Contrats (la source
# `openapi` qui servait ici a quitté les Sources, ticket e3ea0336).
MANIFEST = "contrats/ventes.ctr-x.contrat.yaml"


def _manifest(key: str, name: str) -> str:
    return f"cle: {key}\nnom: {name}\nformat: openapi\n"


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    # Le domaine « ventes » est déjà publié (07/12/2026) : créer un contrat n'écrit alors que
    # le contrat, et ces tests suivent le brouillon d'un seul fichier.
    forge_edit(space, {"contrats/ventes.yaml": "libelle: Ventes\n"})
    return space


async def _declare(sp: ApiSpace, key: str = "CTR-X") -> None:
    body = {"key": key, "name": key, "format": "openapi", "domain": "ventes"}
    response = await sp.client.post(f"{sp.base}/contrats", json=body)
    assert response.status_code == 201, response.text


async def _draft(sp: ApiSpace) -> dict[str, object]:
    response = await sp.client.get(f"{sp.base}/draft")
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


async def test_sans_brouillon_rien(sp: ApiSpace) -> None:
    assert await _draft(sp) == {
        "count": 0,
        "revision": 0,
        "changed_upstream_count": 0,
        "objects": [],
        "commit_message": "",
        "limits": {"commit_message": 5000},
    }


async def test_brouillon_liste_ses_objets(sp: ApiSpace) -> None:
    await _declare(sp)
    draft = await _draft(sp)
    assert draft["objects"] == [{"path": MANIFEST, "state": "created", "changed_upstream": False}]
    assert draft["changed_upstream_count"] == 0


async def test_objet_publie_hors_brouillon_ne_signale_rien(sp: ApiSpace) -> None:
    await _declare(sp)
    forge_edit(sp, {"contrats/ailleurs.txt": "x"})
    assert (await _draft(sp))["changed_upstream_count"] == 0


async def test_meme_objet_publie_par_un_autre_signale(sp: ApiSpace) -> None:
    await _declare(sp)
    forge_edit(sp, {MANIFEST: _manifest("CTR-X", "AUTRE")})
    draft = await _draft(sp)
    assert draft["changed_upstream_count"] == 1
    assert draft["objects"][0]["changed_upstream"] is True  # type: ignore[index]


async def test_suppression_cote_publie_signalee(sp: ApiSpace) -> None:
    forge_edit(sp, {"contrats/ventes.ctr-y.contrat.yaml": _manifest("CTR-Y", "Y")})
    put = await sp.client.patch(f"{sp.base}/contrats/CTR-Y", json={"name": "Y modifié"})
    assert put.status_code == 200, put.text
    forge_edit(sp, {"contrats/ventes.ctr-y.contrat.yaml": None})
    draft = await _draft(sp)
    assert draft["objects"][0]["state"] == "modified"  # type: ignore[index]
    assert draft["objects"][0]["changed_upstream"] is True  # type: ignore[index]


async def test_vue_publiee_ignore_le_brouillon(sp: ApiSpace) -> None:
    await _declare(sp)
    merged = (await sp.client.get(f"{sp.base}/contrats")).json()["contracts"]
    published = (await sp.client.get(f"{sp.base}/contrats", params={"view": "published"})).json()[
        "contracts"
    ]
    assert [c["key"] for c in merged] == ["CTR-X"]
    assert published == []


# --- Sauvegarde du brouillon en archive --------------------------------------------------


def _archive(response_content: bytes) -> tuple[dict[str, Any], dict[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(response_content)) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read("brouillon.json"))
        files = {n: archive.read(n) for n in names if n != "brouillon.json"}
    return manifest, files


async def test_archive_sans_brouillon_refusee(sp: ApiSpace) -> None:
    response = await sp.client.get(f"{sp.base}/draft/archive")
    assert response.status_code == 404
    assert response.json()["error"] == "draft_empty"


async def test_archive_contient_le_brouillon_et_rien_d_autre(sp: ApiSpace) -> None:
    forge_edit(sp, {"contrats/publie.txt": "déjà publié"})
    await _declare(sp)
    response = await sp.client.get(f"{sp.base}/draft/archive")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="brouillon-')
    assert disposition.endswith('.zip"')
    manifest, files = _archive(response.content)
    # Seul l'objet du brouillon, sous fichiers/ ; rien de la branche publiée.
    assert list(files) == [f"fichiers/{MANIFEST}"]
    assert b"cle: CTR-X" in files[f"fichiers/{MANIFEST}"]
    assert manifest["format"] == 1
    assert manifest["files_dir"] == "fichiers"
    assert manifest["branch"]["id"] == sp.branch_id
    assert manifest["space"]["id"] == sp.space_id
    assert manifest["objects"] == [{"path": MANIFEST, "state": "created", "base_blob": None}]


async def test_archive_suppression_et_modification(sp: ApiSpace) -> None:
    forge_edit(
        sp,
        {
            "contrats/ventes.ctr-y.contrat.yaml": _manifest("CTR-Y", "Y"),
            "contrats/ventes.ctr-z.contrat.yaml": _manifest("CTR-Z", "Z"),
        },
    )
    put = await sp.client.patch(f"{sp.base}/contrats/CTR-Y", json={"name": "Y modifié"})
    assert put.status_code == 200, put.text
    deleted = await sp.client.delete(f"{sp.base}/contrats/CTR-Z")
    assert deleted.status_code == 204, deleted.text
    manifest, files = _archive((await sp.client.get(f"{sp.base}/draft/archive")).content)
    states = {o["path"]: o["state"] for o in manifest["objects"]}
    assert states["contrats/ventes.ctr-y.contrat.yaml"] == "modified"
    assert states["contrats/ventes.ctr-z.contrat.yaml"] == "deleted"
    # Un objet supprimé n'a pas de fichier : il n'est que dans le manifeste.
    assert "fichiers/contrats/ventes.ctr-z.contrat.yaml" not in files
    assert b"Y modifi" in files["fichiers/contrats/ventes.ctr-y.contrat.yaml"]
    modified = next(o for o in manifest["objects"] if o["state"] == "modified")
    assert modified["base_blob"]


async def test_archive_ne_touche_pas_le_brouillon(sp: ApiSpace) -> None:
    await _declare(sp)
    before = await _draft(sp)
    response = await sp.client.get(f"{sp.base}/draft/archive")
    assert response.status_code == 200, response.text
    assert await _draft(sp) == before


def _in_use(app: FastAPI) -> int:
    pool = app.state.pool
    busy: int = pool.get_size() - pool.get_idle_size()
    return busy


async def test_archive_diffusee_sans_tenir_de_connexion(app: FastAPI, sp: ApiSpace) -> None:
    """Ticket 32193f83 : pendant l'envoi de l'archive, la requête ne tient plus de
    connexion du pool — la durée d'un envoi dépend du client, le pool est petit. Appel ASGI
    direct : le client reçoit le premier morceau et cesse de lire, comme un téléchargement
    mis en pause ; le nombre de connexions prises est relevé à ce moment-là."""
    await _declare(sp)
    path = f"{sp.base}/draft/archive"
    cookie = "; ".join(f"{k}={v}" for k, v in sp.client.cookies.items())
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"test"), (b"cookie", cookie.encode())],
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
    }
    first_chunk, release = asyncio.Event(), asyncio.Event()
    received: list[dict[str, Any]] = []
    requested = False

    async def receive() -> dict[str, Any]:
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await release.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        received.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            first_chunk.set()
            await release.wait()

    baseline = _in_use(app)
    task = asyncio.create_task(app(scope, receive, send))
    try:
        async with asyncio.timeout(30):
            await first_chunk.wait()
        assert received[0]["status"] == 200
        assert _in_use(app) == baseline
    finally:
        release.set()
        async with asyncio.timeout(30):
            await task
    # La garde, appelée dans la route et non plus en dépendance, refuse toujours l'anonyme.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        refused = await anon.get(path)
    assert refused.status_code == 401 and refused.json()["error"] == "unauthenticated"


# --- Restaurer une sauvegarde --------------------------------------------------------------


async def _backup(sp: ApiSpace) -> bytes:
    response = await sp.client.get(f"{sp.base}/draft/archive")
    assert response.status_code == 200, response.text
    return response.content


async def _restore(sp: ApiSpace, content: bytes) -> Any:
    files = {"file": ("sauvegarde.zip", content, "application/zip")}
    return await sp.client.post(f"{sp.base}/draft/archive", files=files)


def _rewrite(content: bytes, change: Any) -> bytes:
    """L'archive avec ses entrées passées par `change(nom, octets) -> octets | None`."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            data = change(name, src.read(name))
            if data is not None:
                dst.writestr(name, data)
    return out.getvalue()


def _edit_manifest(content: bytes, edit: Any) -> bytes:
    def change(name: str, data: bytes) -> bytes:
        if name != "brouillon.json":
            return data
        manifest = json.loads(data)
        edit(manifest)
        return json.dumps(manifest).encode()

    return _rewrite(content, change)


async def test_restaurer_rend_un_brouillon_vide(sp: ApiSpace) -> None:
    await _declare(sp)
    saved = await _backup(sp)
    deleted = await sp.client.delete(f"{sp.base}/contrats/CTR-X")
    assert deleted.status_code == 204, deleted.text
    assert (await _draft(sp))["count"] == 0
    response = await _restore(sp, saved)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "restored": [MANIFEST],
        "identical": [],
        "replaced": [],
        "changed_upstream": [],
    }
    draft = await _draft(sp)
    assert draft["objects"] == [{"path": MANIFEST, "state": "created", "changed_upstream": False}]
    contracts = (await sp.client.get(f"{sp.base}/contrats")).json()["contracts"]
    assert [c["key"] for c in contracts] == ["CTR-X"]


async def test_restaurer_remplace_la_version_du_brouillon(sp: ApiSpace) -> None:
    await _declare(sp)
    saved = await _backup(sp)
    patched = await sp.client.patch(f"{sp.base}/contrats/CTR-X", json={"name": "Autre nom"})
    assert patched.status_code == 200, patched.text
    response = await _restore(sp, saved)
    assert response.status_code == 200, response.text
    assert response.json()["replaced"] == [MANIFEST]
    _manifest_after, files = _archive(await _backup(sp))
    _manifest_before, files_before = _archive(saved)
    assert files == files_before


async def test_restaurer_garde_le_reste_du_brouillon(sp: ApiSpace) -> None:
    await _declare(sp)
    saved = await _backup(sp)
    await _declare(sp, "CTR-W")
    response = await _restore(sp, saved)
    assert response.status_code == 200, response.text
    paths = [o["path"] for o in (await _draft(sp))["objects"]]  # type: ignore[union-attr]
    assert paths == ["contrats/ventes.ctr-w.contrat.yaml", MANIFEST]


async def test_restaurer_base_changee_signalee(sp: ApiSpace) -> None:
    forge_edit(sp, {"contrats/ventes.ctr-y.contrat.yaml": _manifest("CTR-Y", "Y")})
    put = await sp.client.patch(f"{sp.base}/contrats/CTR-Y", json={"name": "Y modifié"})
    assert put.status_code == 200, put.text
    saved = await _backup(sp)
    forge_edit(sp, {"contrats/ventes.ctr-y.contrat.yaml": _manifest("CTR-Y", "Y publié ailleurs")})
    response = await _restore(sp, saved)
    assert response.status_code == 200, response.text
    assert response.json()["changed_upstream"] == ["contrats/ventes.ctr-y.contrat.yaml"]
    assert (await _draft(sp))["changed_upstream_count"] == 1


async def test_restaurer_ce_qui_est_deja_publie_n_ajoute_rien(sp: ApiSpace) -> None:
    await _declare(sp)
    saved = await _backup(sp)
    _m, files = _archive(saved)
    forge_edit(sp, {MANIFEST: files[f"fichiers/{MANIFEST}"].decode()})
    response = await _restore(sp, saved)
    assert response.status_code == 200, response.text
    assert response.json()["identical"] == [MANIFEST]
    assert response.json()["restored"] == []


async def test_restaurer_archive_retouchee_redeposee_telle_quelle(sp: ApiSpace) -> None:
    """Une sauvegarde est simplement redéposée : retouchée à la main, ou annonçant une
    autre branche, elle entre telle quelle dans le brouillon ; la suite (fusion,
    validation, règle d'or) est le circuit ordinaire."""
    await _declare(sp)
    saved = await _backup(sp)
    edited = _rewrite(
        saved, lambda name, data: data + b"# ajout\n" if name.startswith("fichiers/") else data
    )

    def other_branch(manifest: dict[str, Any]) -> None:
        manifest["branch"]["id"] = "00000000-0000-0000-0000-000000000001"

    response = await _restore(sp, _edit_manifest(edited, other_branch))
    assert response.status_code == 200, response.text
    assert response.json()["replaced"] == [MANIFEST]
    _m, files = _archive(await _backup(sp))
    assert files[f"fichiers/{MANIFEST}"].endswith(b"# ajout\n")


async def test_restaurer_archive_incoherente_refusee(sp: ApiSpace) -> None:
    await _declare(sp)
    saved = await _backup(sp)
    missing = _rewrite(saved, lambda name, data: None if name.startswith("fichiers/") else data)
    response = await _restore(sp, missing)
    assert response.status_code == 400
    assert response.json()["error"] == "draft_archive_invalid"
    out = io.BytesIO(saved)
    with zipfile.ZipFile(out, "a") as archive:
        archive.writestr("fichiers/governance/tags/x.yaml", b"label: x\n")
    response = await _restore(sp, out.getvalue())
    assert response.json()["error"] == "draft_archive_invalid"
    assert (await _draft(sp))["count"] == 1


async def test_restaurer_sans_le_droit_du_domaine_refusee(
    sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _declare(sp)
    saved = await _backup(sp)
    deleted = await sp.client.delete(f"{sp.base}/contrats/CTR-X")
    assert deleted.status_code == 204, deleted.text

    async def without_contrats(*_args: Any) -> set[str]:
        return {"spaces:read"}

    monkeypatch.setattr(archive_module, "load_capabilities", without_contrats)
    response = await _restore(sp, saved)
    assert response.status_code == 403
    assert response.json()["error"] == "draft_restore_forbidden"
    assert response.json()["error_args"] == {"path": MANIFEST, "count": 1}
    assert (await _draft(sp))["count"] == 0  # rien n'a été restauré

    async def with_contrats(*_args: Any) -> set[str]:
        return {"spaces:read", "contrats:write"}

    monkeypatch.setattr(archive_module, "load_capabilities", with_contrats)
    response = await _restore(sp, saved)
    assert response.status_code == 200, response.text
    assert (await _draft(sp))["count"] == 1


async def test_restaurer_sur_un_lien_du_depot_refusee_sans_ecrire_hors_de_la_vue(
    sp: ApiSpace,
    legacy_symlinks: None,
) -> None:
    """Ticket 280c9dc9 : le chemin de l'archive est, sur la branche, un lien symbolique
    poussé sur la forge vers un fichier du serveur. La restauration est refusée par un
    code nommé, et rien n'est écrit à travers le lien."""
    await _declare(sp)
    saved = await _backup(sp)
    deleted = await sp.client.delete(f"{sp.base}/contrats/CTR-X")
    assert deleted.status_code == 204, deleted.text
    victim = sp.tmp / "askpass-du-serveur.sh"
    victim.write_text("intact\n")
    forge_symlink(sp, {MANIFEST: str(victim)})
    response = await _restore(sp, saved)
    # 409 partout pour ce code (décision de Gael, ticket 2850728e).
    assert response.status_code == 409, response.text
    assert response.json()["error"] == "draft_path_invalid"
    assert (await _draft(sp))["count"] == 0  # rien n'a été restauré
    assert victim.read_text() == "intact\n"


async def test_brouillon_rattrape_par_un_lien_du_depot_reste_utilisable(
    sp: ApiSpace, legacy_symlinks: None
) -> None:
    """Ticket 280c9dc9 : l'objet est déjà au brouillon quand quelqu'un pousse un lien à
    son chemin. La vue se reconstruit sans écrire à travers le lien, et la personne n'est
    pas enfermée : elle lit toujours, et peut annuler l'objet."""
    await _declare(sp)
    victim = sp.tmp / "askpass-du-serveur.sh"
    victim.write_text("intact\n")
    forge_symlink(sp, {MANIFEST: str(victim)})
    listed = await sp.client.get(f"{sp.base}/contrats")
    assert listed.status_code == 200, listed.text
    assert victim.read_text() == "intact\n"
    reverted = await sp.client.post(f"{sp.base}/draft/revert", json={"paths": [MANIFEST]})
    assert reverted.status_code == 200, reverted.text
    assert (await _draft(sp))["count"] == 0
    assert victim.read_text() == "intact\n"


async def test_restaurer_fichier_illisible_ou_trop_gros(
    sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = await _restore(sp, b"pas un zip")
    assert response.status_code == 400
    assert response.json()["error"] == "draft_archive_invalid"
    await _declare(sp)
    saved = await _backup(sp)
    monkeypatch.setattr(archive_module, "MAX_TOTAL_BYTES", 10)
    response = await _restore(sp, saved)
    assert response.status_code == 413
    assert response.json()["error"] == "draft_archive_too_large"


# --- Commentaire du commit gardé avec le brouillon (lu et écrit aussi par l'agent) ----------


async def test_commentaire_du_commit_sans_brouillon_refuse(sp: ApiSpace) -> None:
    response = await sp.client.put(f"{sp.base}/draft/commit-message", json={"message": "Titre"})
    assert response.status_code == 404
    assert response.json()["error"] == "draft_empty"


async def test_commentaire_du_commit_garde_avec_le_brouillon(sp: ApiSpace) -> None:
    await _declare(sp)
    before = await _draft(sp)
    response = await sp.client.put(
        f"{sp.base}/draft/commit-message", json={"message": "Titre\r\n\r\nDétail\rfin"}
    )
    assert response.status_code == 200, response.text
    # Fins de ligne ramenées à \n ; le texte est rendu tel qu'il est gardé.
    assert response.json() == {"commit_message": "Titre\n\nDétail\nfin"}
    after = await _draft(sp)
    assert after["commit_message"] == "Titre\n\nDétail\nfin"
    # Écrire le commentaire ne change ni le contenu ni la révision du brouillon.
    assert after["revision"] == before["revision"]
    assert after["objects"] == before["objects"]
    # Vidé à la main : gardé vide.
    emptied = await sp.client.put(f"{sp.base}/draft/commit-message", json={"message": ""})
    assert emptied.status_code == 200 and (await _draft(sp))["commit_message"] == ""


async def test_commentaire_du_commit_limite_de_longueur(sp: ApiSpace) -> None:
    await _declare(sp)
    at_limit = await sp.client.put(f"{sp.base}/draft/commit-message", json={"message": "x" * 5000})
    assert at_limit.status_code == 200
    too_long = await sp.client.put(f"{sp.base}/draft/commit-message", json={"message": "x" * 5001})
    assert too_long.status_code == 400
    assert too_long.json()["error_args"]["fields"] == ["comment_too_long"]
    assert (await _draft(sp))["commit_message"] == "x" * 5000  # le refus n'écrit rien


# --- Ticket M5 (f1747d09) : la restauration applique les droits par type et la certification


def _with_object(content: bytes, path: str, data: bytes) -> bytes:
    """L'archive avec un objet de plus, créé par le brouillon."""

    def add(manifest: dict[str, Any]) -> None:
        manifest["objects"].append({"path": path, "state": "created", "base_blob": None})

    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(_edit_manifest(content, add))) as src:
        with zipfile.ZipFile(out, "w") as dst:
            for name in src.namelist():
                dst.writestr(name, src.read(name))
            dst.writestr(f"fichiers/{path}", data)
    return out.getvalue()


def _patch_rights(
    monkeypatch: pytest.MonkeyPatch, caps: set[str], kinds: dict[str, tuple[str, ...]]
) -> None:
    async def capabilities(*_args: Any) -> set[str]:
        return caps

    async def kind_rights(*_args: Any) -> KindRights:
        return KindRights((ProfileGrant(frozenset(caps), kinds),))

    monkeypatch.setattr(archive_module, "load_capabilities", capabilities)
    monkeypatch.setattr(archive_module, "load_kind_rights", kind_rights)


async def test_restaurer_un_type_interdit_par_le_profil_refusee(
    sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _declare(sp)
    rayon = "cartographie/objets/rayon/RAY-1.yaml"
    saved = _with_object(await _backup(sp), rayon, b"cle: RAY-1\nnom: Romans\n")
    deleted = await sp.client.delete(f"{sp.base}/contrats/CTR-X")
    assert deleted.status_code == 204, deleted.text
    caps = {"spaces:read", "contrats:write", "cartographie:read", "cartographie:write"}
    _patch_rights(monkeypatch, caps, {"cartographie-objet:rayon": ("view",)})
    response = await _restore(sp, saved)
    assert response.status_code == 403
    assert response.json()["error"] == "draft_restore_forbidden"
    assert response.json()["error_args"] == {"path": rayon, "count": 1}
    assert (await _draft(sp))["count"] == 0  # rien n'a été restauré
    # Dans ses droits : restaurée comme avant.
    _patch_rights(monkeypatch, caps, {})
    response = await _restore(sp, saved)
    assert response.status_code == 200, response.text
    assert sorted(response.json()["restored"]) == sorted([MANIFEST, rayon])


async def test_restaurer_une_certification_restreinte_sans_le_droit_refusee(
    sp: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    forge_edit(
        sp,
        {
            "governance/certifications/or.yaml": (
                "id: or\nname: Or\nrank: 1\ntag: certification/or\nrestricted: true\n"
            )
        },
    )
    await _declare(sp)
    asset = "sources/boutique/assets/api/Livre.schema.yaml"
    saved = _with_object(await _backup(sp), asset, b"type: object\nx-tags:\n  - certification/or\n")
    deleted = await sp.client.delete(f"{sp.base}/contrats/CTR-X")
    assert deleted.status_code == 204, deleted.text
    caps = {"spaces:read", "contrats:write", "curation:write"}
    _patch_rights(monkeypatch, caps, {})
    response = await _restore(sp, saved)
    assert response.status_code == 403
    assert response.json()["error"] == "certification_restricted"
    assert response.json()["error_args"]["certification"] == "or"
    assert (await _draft(sp))["count"] == 0
    _patch_rights(monkeypatch, {*caps, "governance:certify"}, {})
    response = await _restore(sp, saved)
    assert response.status_code == 200, response.text
