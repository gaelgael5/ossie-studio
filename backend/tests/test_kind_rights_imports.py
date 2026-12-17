"""L'import d'un type de cartographie respecte les droits par type (ticket 7c2b2a5e) :
« créer » pour un objet créé, « modifier » pour un objet modifié, « supprimer » pour un
objet que la stratégie retire, contrôlés ensemble avant toute écriture ; l'essai n'est
jamais refusé, il annonce ce qui le serait. Exemples inventés (une librairie)."""

from __future__ import annotations

import base64
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace
from tests.test_cartographie_imports import APP_TEMPLATE, REL_TEMPLATE, _apps, _url
from tests.test_cartographie_imports import space as import_space  # noqa: F401
from tests.test_kind_rights_cartographie import WRITE, _as, _profile, _team_member

APP = "cartographie-objet:application"
ACCES = "cartographie-relation:acces"
PRC_TEMPLATE = '{"cle": $.cle, "nom": $.nom}'


async def _declare(client: AsyncClient, space: ApiSpace, type_slug: str, template: str) -> None:
    """L'import déclaré dans le brouillon de la personne qui importe (chacun le sien)."""
    created = await client.post(
        _url(space, type_slug), json={"label": "Fichier", "slug": "fichier", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    await client.put(
        _url(space, type_slug, "/fichier/lecture"),
        json={"separator": ";", "encoding": "utf-8", "header": True},
    )
    saved = await client.put(
        _url(space, type_slug, "/fichier/template"), json={"template": template}
    )
    assert saved.json()["template_problems"] == []


async def _import(client: AsyncClient, space: ApiSpace, type_slug: str, content: bytes) -> Any:
    return await client.post(
        _url(space, type_slug, "/fichier/import"),
        files={"file": ("f.csv", content, "text/csv")},
    )


async def _exists(client: AsyncClient, space: ApiSpace, ref: str) -> bool:
    answer = await client.get(f"{space.base}/cartographie/objets/{ref}")
    return answer.status_code == 200


async def _member(app: FastAPI, email: str, kinds: dict[str, list[str]]) -> None:
    await _team_member(app, email, await _profile(app, WRITE, kinds))


async def test_critere_1_voir_seulement_refuse_l_import_du_type(
    app: FastAPI,
    import_space: ApiSpace,  # noqa: F811
) -> None:
    """`cartographie:write` mais « voir » seulement sur Application : l'import d'Applications
    est refusé (403, code de `require_carto_action`) et rien n'est écrit ; l'import d'un
    autre type, que le profil ne nomme pas, passe."""
    await _member(app, "ana@example.org", {APP: ["view"]})
    async with _as(app, "ana@example.org") as ana:
        await _declare(ana, import_space, "application", APP_TEMPLATE)
        refused = await _import(ana, import_space, "application", _apps(2))
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"] == "kind_forbidden"
        assert refused.json()["error_args"] == {"kind": APP, "action": "create"}
        assert not await _exists(ana, import_space, "application/APP-01")
        await _declare(ana, import_space, "processus", PRC_TEMPLATE)
        other = await _import(ana, import_space, "processus", b"cle;nom\nPRC-LIVRE;Livrer\n")
        assert other.status_code == 200, other.text
        assert other.json()["new"] == 1
        assert await _exists(ana, import_space, "processus/PRC-LIVRE")


async def test_critere_2_creer_sans_modifier(
    app: FastAPI,
    import_space: ApiSpace,  # noqa: F811
) -> None:
    """« voir » et « créer » sur Application : un import qui ne fait que créer passe ; un
    import mixte (une création, une modification d'un objet existant) est refusé sur
    « modifier » sans rien écrire, pas même la création permise."""
    await _member(app, "bob@example.org", {APP: ["view", "create"]})
    async with _as(app, "bob@example.org") as bob:
        await _declare(bob, import_space, "application", APP_TEMPLATE)
        created = await _import(bob, import_space, "application", _apps(1))
        assert created.status_code == 200, created.text
        assert (created.json()["new"], created.json()["modified"]) == (1, 0)
        mixed = b"cle;nom;criticite\nAPP-01;Catalogue renomme;haute\nAPP-02;Panier;haute\n"
        refused = await _import(bob, import_space, "application", mixed)
        assert refused.status_code == 403, refused.text
        assert refused.json()["error_args"] == {"kind": APP, "action": "update"}
        assert not await _exists(bob, import_space, "application/APP-02")
        kept = await bob.get(f"{import_space.base}/cartographie/objets/application/APP-01")
        assert kept.json()["name"] == "Application 1"


async def test_essai_jamais_refuse_annonce_les_actions_refusees(
    app: FastAPI,
    import_space: ApiSpace,  # noqa: F811
) -> None:
    """Piège 1 : l'essai n'écrit rien ; il se lance avec « voir » seulement et dit ce que
    l'import refuserait."""
    await _member(app, "cleo@example.org", {APP: ["view"]})
    example = base64.b64encode(_apps(2)).decode()
    async with _as(app, "cleo@example.org") as cleo:
        await _declare(cleo, import_space, "application", APP_TEMPLATE)
        trial = await cleo.post(
            _url(import_space, "application", "/fichier/essai"),
            json={"template": APP_TEMPLATE, "example": example},
        )
        assert trial.status_code == 200, trial.text
        assert trial.json()["new"] == 2
        assert trial.json()["forbidden_actions"] == ["create"]


async def test_suppression_par_la_strategie_demande_supprimer(
    app: FastAPI,
    import_space: ApiSpace,  # noqa: F811
) -> None:
    """Un import dont la stratégie retire un absent demande « supprimer », en plus de ce
    qu'il crée : refusé d'un bloc, l'objet absent reste."""
    await _member(app, "dan@example.org", {APP: ["view", "create", "update"]})
    async with _as(app, "dan@example.org") as dan:
        await _declare(dan, import_space, "application", APP_TEMPLATE)
        strategy = await dan.put(
            _url(import_space, "application", "/fichier/suppression"), json={"deletion": "all"}
        )
        assert strategy.status_code == 200, strategy.text
        refused = await _import(dan, import_space, "application", _apps(1))
        assert refused.status_code == 403, refused.text
        assert refused.json()["error_args"] == {"kind": APP, "action": "delete"}
        assert await _exists(dan, import_space, "application/APP-OLD")
        assert not await _exists(dan, import_space, "application/APP-01")


async def test_supprimer_les_elements_crees_demande_supprimer(
    app: FastAPI,
    import_space: ApiSpace,  # noqa: F811
) -> None:
    await _member(app, "eve@example.org", {"cartographie-objet:processus": ["view", "create"]})
    async with _as(app, "eve@example.org") as eve:
        await _declare(eve, import_space, "processus", PRC_TEMPLATE)
        done = await _import(eve, import_space, "processus", b"cle;nom\nPRC-A;Relier\n")
        assert done.status_code == 200, done.text
        purge = await eve.delete(_url(import_space, "processus", "/fichier/elements-crees"))
        assert purge.status_code == 403, purge.text
        assert purge.json()["error_args"] == {
            "kind": "cartographie-objet:processus",
            "action": "delete",
        }
        assert await _exists(eve, import_space, "processus/PRC-A")


async def test_type_de_relation_controle_par_sa_cle_de_relation(
    app: FastAPI,
    import_space: ApiSpace,  # noqa: F811
) -> None:
    """Piège 3 : l'import d'un type de relation relève de `cartographie-relation:<type>`."""
    await _member(app, "fred@example.org", {ACCES: []})
    async with _as(app, "fred@example.org") as fred:
        await _declare(fred, import_space, "acces", REL_TEMPLATE)
        refused = await _import(
            fred, import_space, "acces", b"cle;nom;source;cible\nREL-1;Lit;PRC-X;DOC-Y\n"
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["error_args"] == {"kind": ACCES, "action": "create"}
    await _member(app, "gus@example.org", {ACCES: ["create"]})
    async with _as(app, "gus@example.org") as gus:
        await _declare(gus, import_space, "acces", REL_TEMPLATE)
        done = await _import(
            gus, import_space, "acces", b"cle;nom;source;cible\nREL-1;Lit;PRC-X;DOC-Y\n"
        )
        assert done.status_code == 200, done.text


async def test_sans_reglage_par_type_comme_avant(
    app: FastAPI,
    import_space: ApiSpace,  # noqa: F811
) -> None:
    """Piège 5 : un profil `cartographie:write` sans réglage crée, modifie et supprime
    par import, comme avant (l'administrateur : les autres tests d'import)."""
    await _member(app, "hugo@example.org", {})
    async with _as(app, "hugo@example.org") as hugo:
        await _declare(hugo, import_space, "application", APP_TEMPLATE)
        await hugo.put(
            _url(import_space, "application", "/fichier/suppression"), json={"deletion": "all"}
        )
        done = await _import(hugo, import_space, "application", _apps(1))
        assert done.status_code == 200, done.text
        assert (done.json()["new"], done.json()["deleted"]) == (1, 1)
        trial = await hugo.post(
            _url(import_space, "application", "/fichier/essai"),
            json={"template": APP_TEMPLATE, "example": base64.b64encode(_apps(1)).decode()},
        )
        assert trial.json()["forbidden_actions"] == []
