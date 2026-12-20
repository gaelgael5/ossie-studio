"""Fiche refusée sans droit de voir son type (ticket 11e4a372) : l'objet reste dans les
listes, sa fiche répond 403 ; une relation est visible dès qu'une de ses extrémités l'est.
Les critères d'acceptation sont cités."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.authz.kind_rights import KindRights, ProfileGrant
from ossie_studio.cartographie.visibility import CartoVisibility
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface import document_types
from ossie_studio.mcp_surface.caller import McpCaller
from tests.conftest import key_issuer_id
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_kind_rights_cartographie import READ, SRV, _as, _profile, _team_member

TYPES = {
    "application": ("Application", "ApplicationComponent"),
    "serveur": ("Serveur", "Node"),
    "flux": ("Flux", "Flow"),
}


def _object(type_slug: str, key: str, source: str = "", cible: str = "") -> tuple[str, str]:
    text = f"cle: {key}\ntype: {type_slug}\nnom: {key}\n"
    if source:
        text += f"source: {source}\ncible: {cible}\n"
    return f"cartographie/objets/{type_slug}/{key.lower()}.yaml", text


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    files = {
        f"cartographie/types/{slug}.schema.yaml": f"title: {t}\nx-archimate: {a}\ntype: object\n"
        for slug, (t, a) in TYPES.items()
    }
    files.update(
        dict(
            [
                _object("application", "APP-A"),
                _object("serveur", "SRV-1"),
                _object("serveur", "SRV-2"),
                # Visible par l'Application.
                _object("flux", "FLX-AS", "application/APP-A", "serveur/SRV-1"),
                # Entre deux Serveurs : visible par personne qui ne voit pas les Serveurs.
                _object("flux", "FLX-SS", "serveur/SRV-1", "serveur/SRV-2"),
            ]
        )
    )
    forge_edit(space, files)
    return space


async def _blind_to_servers(app: FastAPI, email: str) -> None:
    """Une personne qui lit la cartographie mais dont l'équipe retire « voir » sur Serveur."""
    await _team_member(app, email, await _profile(app, READ, {SRV: []}))


async def test_critere_1_liste_montre_le_serveur_fiche_refusee(
    app: FastAPI, space: ApiSpace
) -> None:
    await _blind_to_servers(app, "ana@example.org")
    async with _as(app, "ana@example.org") as ana:
        listed = await ana.get(f"{space.base}/cartographie/objets")
        assert listed.status_code == 200, listed.text
        by_ref = {o["ref"]: o for o in listed.json()["objects"]}
        assert by_ref["serveur/SRV-1"]["viewable"] is False
        assert by_ref["application/APP-A"]["viewable"] is True
        refused = await ana.get(f"{space.base}/cartographie/objets/serveur/SRV-1")
        assert refused.status_code == 403
        assert refused.json()["error"] == "kind_forbidden"
        assert refused.json()["error_args"] == {"kind": SRV, "action": "view"}
        assert "name" not in refused.json() and "relations" not in refused.json()
        history = await ana.get(f"{space.base}/cartographie/objets/serveur/SRV-1/historique")
        assert (history.status_code, history.json()["error"]) == (403, "kind_forbidden")
        # Un objet inconnu garde son 404.
        missing = await ana.get(f"{space.base}/cartographie/objets/serveur/SRV-9")
        assert missing.status_code == 404


async def test_critere_3_relation_vers_serveur_visible_extremite_marquee(
    app: FastAPI, space: ApiSpace
) -> None:
    await _blind_to_servers(app, "bob@example.org")
    async with _as(app, "bob@example.org") as bob:
        fiche = await bob.get(f"{space.base}/cartographie/objets/application/APP-A")
        assert fiche.status_code == 200, fiche.text
        (relation,) = fiche.json()["relations"]["outgoing"]
        assert relation["ref"] == "flux/FLX-AS"
        assert relation["other"]["viewable"] is False
        # La fiche de la relation s'ouvre (une extrémité visible) ; le Serveur est marqué.
        rel = await bob.get(f"{space.base}/cartographie/objets/flux/FLX-AS")
        assert rel.status_code == 200, rel.text
        ends = rel.json()["ends"]
        assert (ends["source"]["viewable"], ends["target"]["viewable"]) == (True, False)


async def test_critere_4_relation_entre_deux_serveurs_absente(
    app: FastAPI, space: ApiSpace
) -> None:
    await _blind_to_servers(app, "cyd@example.org")
    async with _as(app, "cyd@example.org") as cyd:
        listed = await cyd.get(f"{space.base}/cartographie/objets")
        refs = {o["ref"] for o in listed.json()["objects"]}
        assert "flux/FLX-AS" in refs
        assert "flux/FLX-SS" not in refs
        fiche = await cyd.get(f"{space.base}/cartographie/objets/flux/FLX-SS")
        assert fiche.status_code == 403
        assert fiche.json()["error_args"] == {
            "kind": "cartographie-relation:flux",
            "action": "view",
        }
        liaisons = (await cyd.get(f"{space.base}/cartographie/liaisons")).json()
        shown = {
            r["ref"] for cell in liaisons["reliees"] for t in cell["types"] for r in t["relations"]
        } | {r["ref"] for r in liaisons["hors_matrice"]}
        assert shown == {"flux/FLX-AS"}


async def test_critere_5_sans_reglage_aucun_changement(app: FastAPI, space: ApiSpace) -> None:
    await _team_member(app, "dan@example.org", await _profile(app, READ, {}))
    async with _as(app, "dan@example.org") as dan:
        listed = await dan.get(f"{space.base}/cartographie/objets")
        objects = listed.json()["objects"]
        assert {o["ref"] for o in objects} >= {"flux/FLX-SS", "serveur/SRV-1"}
        assert all(o["viewable"] for o in objects)
        fiche = await dan.get(f"{space.base}/cartographie/objets/serveur/SRV-1")
        assert fiche.status_code == 200, fiche.text


# --- Par la surface MCP : l'agent ne lit pas plus que la personne (ticket 18ccd1a9) ----

API_KEY = "fiche-cle"


async def _agents(app: FastAPI, **people: str) -> None:
    """Pour chaque personne (jeton → adresse) : un agent connecté en OAuth et son compagnon
    (jeton `<jeton>-compagnon`) ; plus une clé d'API, qui n'agit pour personne. Profil
    agent : toutes les lectures."""
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('fiche', '{}', true) "
            "RETURNING id"
        )
        users = {
            token: await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
            for token, email in people.items()
        }
        admin_id = await key_issuer_id(conn)
    callers = {
        token: McpCaller(
            kind="oauth", ref=token, agent_profile_id=profile, user_id=user_id, client_id="claude"
        )
        for token, user_id in users.items()
    }
    for token, user_id in users.items():
        callers[f"{token}-compagnon"] = McpCaller(
            kind="companion",
            ref=f"github-copilot:{user_id}",
            agent_profile_id=profile,
            user_id=user_id,
            client_id="github-copilot",
        )
    callers[API_KEY] = McpCaller(kind="key", ref="k", agent_profile_id=profile, issuer_id=admin_id)

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return callers.get(token)

    app.state.mcp_resolvers.append(resolver)


async def _mcp(
    app: FastAPI, space: ApiSpace, token: str, tool: str, **args: Any
) -> tuple[bool, dict[str, Any]]:
    result = await call_tool(app, token, tool, {"space": space.space_id, **args})
    body = result.structured_content if not result.is_error else json.loads(result.content[0].text)
    return result.is_error, body


async def _read_fiche(
    app: FastAPI, space: ApiSpace, token: str, identity: dict[str, str], **args: Any
) -> tuple[bool, dict[str, Any]]:
    return await _mcp(
        app, space, token, "read_document", document_type="carto_objet", identity=identity, **args
    )


def _refusal(body: dict[str, Any]) -> tuple[Any, Any, Any]:
    return body.get("error"), body.get("kind"), body.get("action")


async def test_mcp_fiche_d_un_type_non_visible_refusee_comme_a_l_ecran(
    app: FastAPI, space: ApiSpace
) -> None:
    await _blind_to_servers(app, "ana@example.org")
    await _agents(app, ana="ana@example.org")
    server = {"type": "serveur", "key": "SRV-1"}
    for view in ({}, {"view": "draft"}):
        error, body = await _read_fiche(app, space, "ana", server, **view)
        assert error, body
        assert _refusal(body) == ("kind_forbidden", SRV, "view")
        # Rien du contenu de la fiche ne sort avec le refus.
        assert "content" not in body and "version" not in body
        error, body = await _read_fiche(
            app, space, "ana", {"type": "application", "key": "APP-A"}, **view
        )
        assert not error, body
        assert body["content"]["cle"] == "APP-A"
    # Le refus ne dépend pas de la façon de désigner l'objet : identité partielle.
    error, body = await _read_fiche(app, space, "ana", {"key": "SRV-1"})
    assert error and _refusal(body) == ("kind_forbidden", SRV, "view")
    # Ni du chemin par lequel l'agent arrive : son compagnon reçoit le même refus.
    error, body = await _read_fiche(app, space, "ana-compagnon", server)
    assert error and _refusal(body) == ("kind_forbidden", SRV, "view")
    error, body = await _read_fiche(
        app, space, "ana-compagnon", {"type": "application", "key": "APP-A"}
    )
    assert not error and body["content"]["cle"] == "APP-A"
    # Un objet inconnu reste « introuvable », comme le 404 de l'écran.
    error, body = await _read_fiche(app, space, "ana", {"type": "serveur", "key": "SRV-9"})
    assert error and body["error"] == "document_not_found"


async def test_mcp_relation_lue_si_une_extremite_est_visible_refusee_sinon(
    app: FastAPI, space: ApiSpace
) -> None:
    await _blind_to_servers(app, "bob@example.org")
    await _agents(app, bob="bob@example.org")
    error, body = await _read_fiche(app, space, "bob", {"type": "flux", "key": "FLX-AS"})
    assert not error, body
    assert body["content"]["source"] == "application/APP-A"
    error, body = await _read_fiche(app, space, "bob", {"type": "flux", "key": "FLX-SS"})
    assert error and _refusal(body) == ("kind_forbidden", "cartographie-relation:flux", "view")


async def test_mcp_la_liste_montre_toujours_l_objet_sans_le_contenu_de_sa_fiche(
    app: FastAPI, space: ApiSpace
) -> None:
    """Décision de Gael (06/12/2026) : « ce qui est interdit c'est de consulter la fiche,
    pas de le voir dans une liste »."""
    await _blind_to_servers(app, "cyd@example.org")
    await _agents(app, cyd="cyd@example.org")
    error, body = await _mcp(app, space, "cyd", "list_documents", document_type="carto_objet")
    assert not error, body
    listed = {(d["identity"]["type"], d["identity"]["key"]): d for d in body["documents"]}
    assert ("serveur", "SRV-1") in listed and ("application", "APP-A") in listed
    # Ce qu'une liste dit d'un objet : son identité, son nom, sa nature — pas sa fiche.
    assert set(listed[("serveur", "SRV-1")]) <= {
        "document_type",
        "identity",
        "name",
        "path",
        "version",
        "archimate",
        "nature",
        "viewable",
    }


def _listed(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f"{d['identity']['type']}/{d['identity']['key']}": d for d in body["documents"]}


async def test_mcp_la_liste_est_celle_de_l_ecran_relation_sans_extremite_visible_retiree(
    app: FastAPI, space: ApiSpace
) -> None:
    """Décision de Gael du 11/12/2026 (ticket 8200bc31) : `list_documents` rend à l'agent la
    liste de l'écran. La relation entre deux Serveurs disparaît, chaque objet est marqué
    `viewable` ; l'objet fermé reste listé (décision du 06/12/2026)."""
    await _blind_to_servers(app, "eve@example.org")
    await _agents(app, eve="eve@example.org")
    for token in ("eve", "eve-compagnon"):
        error, body = await _mcp(app, space, token, "list_documents", document_type="carto_objet")
        assert not error, body
        listed = _listed(body)
        assert "flux/FLX-SS" not in listed
        assert body["total"] == 4
        assert {ref: d["viewable"] for ref, d in listed.items()} == {
            "application/APP-A": True,
            "flux/FLX-AS": True,
            "serveur/SRV-1": False,
            "serveur/SRV-2": False,
        }
    # Les extrémités se cherchent dans toute la cartographie : filtrée sur les relations,
    # la liste garde celle que l'Application rend visible.
    error, body = await _mcp(
        app,
        space,
        "eve",
        "list_documents",
        document_type="carto_objet",
        filters={"nature": "relation"},
    )
    assert not error, body
    assert {ref: d["viewable"] for ref, d in _listed(body).items()} == {"flux/FLX-AS": True}


async def test_mcp_liste_sans_reglage_par_type_ou_par_cle_d_api_inchangee(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 2 du ticket 8200bc31 : sans réglage par type d'objet, ou par une clé d'API
    (qui n'agit pour personne), la liste est celle d'avant, sans `viewable`."""
    await _team_member(app, "fay@example.org", await _profile(app, READ, {}))
    await _agents(app, fay="fay@example.org")
    for token in ("fay", API_KEY):
        error, body = await _mcp(app, space, token, "list_documents", document_type="carto_objet")
        assert not error, body
        listed = _listed(body)
        assert set(listed) == {
            "application/APP-A",
            "flux/FLX-AS",
            "flux/FLX-SS",
            "serveur/SRV-1",
            "serveur/SRV-2",
        }
        assert not any("viewable" in d for d in listed.values())


async def test_mcp_sans_reglage_par_type_et_par_cle_d_api_rien_ne_change(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _team_member(app, "dan@example.org", await _profile(app, READ, {}))
    await _agents(app, dan="dan@example.org")
    # Sans réglage par type d'objet, la cartographie n'est pas relue pour décider.
    reads: list[Path] = []
    real = document_types.read_cartographie
    monkeypatch.setattr(
        document_types, "read_cartographie", lambda root: reads.append(root) or real(root)
    )
    server = {"type": "serveur", "key": "SRV-1"}
    error, body = await _read_fiche(app, space, "dan", server)
    assert not error, body
    assert body["content"]["cle"] == "SRV-1"
    # Une seule lecture : celle du registre, qui vérifie que le type existe.
    assert len(reads) == 1
    # Une clé d'API n'agit pour personne : aucun droit par type ne s'applique à elle.
    error, body = await _read_fiche(app, space, API_KEY, server)
    assert not error, body
    assert body["content"]["cle"] == "SRV-1"


# --- La règle seule, sans base -------------------------------------------------------


@dataclass(frozen=True)
class _Obj:
    type: str
    source: str | None = None
    target: str | None = None

    @property
    def is_relation(self) -> bool:
        return self.source is not None or self.target is not None


def _visibility(objects: dict[str, _Obj], kinds: dict[str, tuple[str, ...]]) -> CartoVisibility:
    grant = ProfileGrant(frozenset({"cartographie:read"}), kinds)
    return CartoVisibility(KindRights((grant,)), lambda v: objects.get(v) if v else None)


def test_visibility_relation_de_relation_suit_les_extremites() -> None:
    objects = {
        "serveur/S": _Obj("serveur"),
        "application/A": _Obj("application"),
        "flux/F": _Obj("flux", "serveur/S", "application/A"),
        "association/X": _Obj("association", "flux/F", "serveur/S"),
    }
    vis = _visibility(objects, {SRV: ()})
    assert vis.ref("flux/F") and vis.ref("association/X")
    assert not vis.ref("serveur/S")


def test_visibility_relations_circulaires_non_visibles_sans_debordement() -> None:
    objects = {
        "flux/A": _Obj("flux", "flux/B", "serveur/S"),
        "flux/B": _Obj("flux", "flux/A", "serveur/S"),
        "serveur/S": _Obj("serveur"),
    }
    assert not _visibility(objects, {SRV: ()}).ref("flux/A")


def test_visibility_extremite_absente_ne_rend_pas_visible() -> None:
    objects = {
        "flux/F": _Obj("flux", "serveur/S", "application/ABSENTE"),
        "serveur/S": _Obj("serveur"),
    }
    vis = _visibility(objects, {SRV: ()})
    assert not vis.ref("flux/F")
    with pytest.raises(ApiError) as refused:
        vis.require("flux/F")
    assert refused.value.code == "kind_forbidden"


def test_visibility_sans_reglage_par_type_tout_est_visible() -> None:
    vis = _visibility({}, {"cartographie-relation:flux": ()})
    assert not vis.active
    assert vis.ref("serveur/INCONNU")


async def test_mcp_fiche_produite_refusee_comme_la_fiche_de_son_objet(
    app: FastAPI, space: ApiSpace
) -> None:
    """Epic bc81f597, ticket 47a22a91 : lire la fiche produite d'un objet (type de document
    `carto_fiche`), c'est lire l'objet ; même refus que sa fiche à l'écran."""
    forge_edit(
        space,
        {
            "cartographie/generated/serveur/srv-1.indexation.gab.md": "# SRV-1\n",
            "cartographie/generated/application/app-a.indexation.gab.md": "# APP-A\n",
        },
    )
    await _blind_to_servers(app, "ana@example.org")
    await _agents(app, ana="ana@example.org")

    async def read(identity: dict[str, str], who: str = "ana") -> tuple[bool, dict[str, Any]]:
        return await _mcp(
            app, space, who, "read_document", document_type="carto_fiche", identity=identity
        )

    error, body = await read({"type": "serveur", "key": "SRV-1", "gabarit": "indexation"})
    assert error and _refusal(body) == ("kind_forbidden", SRV, "view")
    assert "content" not in body
    error, body = await read({"key": "SRV-1"})
    assert error and _refusal(body) == ("kind_forbidden", SRV, "view")
    error, body = await read({"type": "application", "key": "APP-A", "gabarit": "indexation"})
    assert not error and body["content"] == {"markdown": "# APP-A\n"}
    # Une clé d'API n'agit pour personne : aucun droit par type ne s'applique à elle.
    error, body = await read(
        {"type": "serveur", "key": "SRV-1", "gabarit": "indexation"}, who=API_KEY
    )
    assert not error, body


async def test_apercu_d_une_fiche_refuse_comme_la_fiche_de_son_objet(
    app: FastAPI, space: ApiSpace
) -> None:
    """Epic bc81f597, ticket 5e7cb508 : l'aperçu rend le contenu de l'objet, il est refusé
    comme sa fiche ; l'objet non visible reste cité (en lien) dans la fiche d'un objet
    visible, comme dans les listes."""
    await _blind_to_servers(app, "ana@example.org")
    draft = {"nom": "indexation", "reglage": {}}
    async with _as(app, "ana@example.org") as ana:
        base = f"{space.base}/cartographie/types"
        refused = await ana.post(
            f"{base}/serveur/gabarits/apercu", json={"objet": "SRV-1", **draft}
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"] == "kind_forbidden"
        assert "fiche" not in refused.json()
        allowed = await ana.post(
            f"{base}/application/gabarits/apercu", json={"objet": "APP-A", **draft}
        )
        assert allowed.status_code == 200, allowed.text
        assert "[SRV-1](" in allowed.json()["fiche"]
        # Un objet inconnu garde son 404.
        missing = await ana.post(
            f"{base}/serveur/gabarits/apercu", json={"objet": "SRV-9", **draft}
        )
        assert (missing.status_code, missing.json()["error"]) == (404, "carto_object_not_found")
