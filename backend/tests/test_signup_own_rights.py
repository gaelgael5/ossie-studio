"""Inscriptions : qui n'a que `settings:write` ne fait pas naître des comptes plus puissants
que lui (ticket 6f6c2eb4 ; prolonge fe7a46f9 et H2 68fd9409).

La règle est dans le service (`signup/settings.py`, `signup/configs.py`) : après
l'enregistrement, une adresse qui reçoit autre chose qu'avant (un accès là où elle était
refusée, une autre équipe, un autre profil) reçoit quelque chose que l'auteur a le droit de
donner. Rouvrir les inscriptions relit chaque configuration en place ; retirer une
restriction de domaine est un élargissement. Rien ne change pour un administrateur.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.auth.service import db_get_user_by_id
from ossie_studio.signup import configs as configs_service
from ossie_studio.signup import settings as settings_service
from ossie_studio.signup.arrival import db_resolve_arrival
from ossie_studio.signup.configs import (
    OTHER_DOMAINS,
    ConfigInput,
    Received,
    newly_given,
    received_by_domain,
)
from ossie_studio.signup.own_rights import OwnRightsError
from ossie_studio.signup.settings import SignupSettings
from tests.conftest import bootstrap_admin, db_fetchval
from tests.fake_listmonk import FakeListmonk, configure
from tests.test_grant_inclusion import (
    _SIGNUP_MANAGER,
    _attach,
    _manager,
    _profile,
    _refused,
    _signup_configs,
    _space,
    _team,
)

_WIDER = ["users:write", "secrets:read"]
_CODE = "grant_exceeds_own_rights"


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


async def _mail_ready(admin: AsyncClient, app: FastAPI) -> None:
    """Ce qu'il faut pour accepter les inscriptions : serveur de mail et adresse publique."""
    await configure(admin, FakeListmonk(), app)
    public = await admin.put("/api/public-url", json={"public_url": "https://studio.example.org"})
    assert public.status_code == 200, public.text


async def _saved(client: AsyncClient, path: str, body: Mapping[str, object]) -> None:
    response = await client.put(path, json=body)
    assert response.status_code == 200, response.text


async def _configs(client: AsyncClient, *configs: Mapping[str, object]) -> None:
    await _saved(client, "/api/signup/configs", {"configs": list(configs)})


async def _domains(client: AsyncClient) -> list[object]:
    return [c["domains"] for c in await _signup_configs(client)]


async def _audit_lines(app: FastAPI) -> int:
    """Les lignes de l'historique écrites par la page Inscriptions."""
    count = await db_fetchval(
        app, "SELECT count(*) FROM audit_log WHERE object_type = 'signup_settings'"
    )
    assert isinstance(count, int)
    return count


def _logged(capsys: pytest.CaptureFixture[str], event: str) -> list[dict[str, Any]]:
    lines = capsys.readouterr().out.splitlines()
    return [json.loads(line) for line in lines if f'"{event}"' in line]


# --- Reproduction du ticket : (a) réouverture, (b) retrait de la restriction de domaine ------


async def test_rouvrir_les_inscriptions_avec_une_configuration_en_place_plus_large_est_refuse(
    admin: AsyncClient, app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cas (a) : un administrateur a posé « tous les domaines → équipe Gestionnaires » et
    fermé les inscriptions. Le « Profil attribué » ne donne rien ; c'est l'équipe de la
    configuration qui dépasse les droits du compte de réglages."""
    await _mail_ready(admin, app)
    managers = await _team(app, await _profile(app, _WIDER))
    guest = await _profile(app, [])
    await _configs(admin, {"domains": [], "team_id": str(managers)})
    closed = {"profile_id": str(guest), "signup_enabled": False, "link_minutes": 30}
    await _saved(admin, "/api/signup/settings", closed)
    await _manager(app, admin, _SIGNUP_MANAGER)
    # Témoin : poser lui-même cette configuration lui est déjà refusé (ticket fe7a46f9).
    posed = {"configs": [{"domains": ["example.org"], "team_id": str(managers)}]}
    _refused(await admin.put("/api/signup/configs", json=posed), _CODE)
    written = await _audit_lines(app)
    capsys.readouterr()

    reopened = await admin.put("/api/signup/settings", json={**closed, "signup_enabled": True})

    _refused(reopened, _CODE)
    assert await db_fetchval(app, "SELECT signup_enabled FROM signup_settings") is False
    # Le refus est journalisé, sans ligne dans l'historique.
    [refusal] = _logged(capsys, "signup_config_refused")
    assert (refusal["level"], refusal["reason"]) == ("warning", _CODE)
    assert (refusal["team"], refusal["profile"]) == (str(managers), None)
    assert await _audit_lines(app) == written


async def test_retirer_la_restriction_de_domaine_est_refuse(
    admin: AsyncClient, app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cas (b) : inscriptions ouvertes au seul domaine example.com, avec un « Profil
    attribué » plus large que les droits du compte de réglages. Sans configuration, toute
    adresse serait admise et recevrait ce profil."""
    await _mail_ready(admin, app)
    wider = await _profile(app, _WIDER)
    await _configs(admin, {"domains": ["example.com"]})
    opened = {"profile_id": str(wider), "signup_enabled": True, "link_minutes": 30}
    await _saved(admin, "/api/signup/settings", opened)
    await _manager(app, admin, _SIGNUP_MANAGER)
    written = await _audit_lines(app)
    capsys.readouterr()

    emptied = await admin.put("/api/signup/configs", json={"configs": []})

    _refused(emptied, _CODE)
    assert await _domains(admin) == [["example.com"]]
    [refusal] = _logged(capsys, "signup_config_refused")
    assert (refusal["level"], refusal["reason"]) == ("warning", _CODE)
    assert (refusal["team"], refusal["profile"]) == (None, str(wider))
    assert await _audit_lines(app) == written


# --- Rouvrir : chaque configuration en place est relue --------------------------------------


@pytest.mark.parametrize("target", ["profil", "equipe_rattachee_a_un_espace"])
async def test_rouvrir_relit_le_profil_et_les_rattachements_des_configurations_en_place(
    admin: AsyncClient, app: FastAPI, target: str
) -> None:
    await _mail_ready(admin, app)
    if target == "profil":
        in_place = {"domains": ["example.com"], "profile_id": str(await _profile(app, _WIDER))}
    else:
        team = await _team(app)
        await _attach(app, await _space(app), team, await _profile(app, ["sources:declare"]))
        in_place = {"domains": ["example.com"], "team_id": str(team)}
    included = await _profile(app, ["users:read"])
    await _configs(admin, in_place)
    closed = {"profile_id": str(included), "signup_enabled": False}
    await _saved(admin, "/api/signup/settings", closed)
    await _manager(app, admin, _SIGNUP_MANAGER)

    reopened = await admin.put("/api/signup/settings", json={**closed, "signup_enabled": True})

    _refused(reopened, _CODE)
    assert await db_fetchval(app, "SELECT signup_enabled FROM signup_settings") is False


async def test_rouvrir_reste_permis_quand_tout_ce_qui_est_en_place_peut_etre_donne(
    admin: AsyncClient, app: FastAPI
) -> None:
    """Sans aucune configuration d'abord, puis avec des configurations que l'auteur aurait
    le droit de poser (une équipe au profil inclus, une configuration sans cible)."""
    await _mail_ready(admin, app)
    included = await _profile(app, ["users:read"])
    closed = {"profile_id": str(included), "signup_enabled": False}
    opened = {**closed, "signup_enabled": True}
    await _saved(admin, "/api/signup/settings", closed)
    mallory = await _manager(app, admin, _SIGNUP_MANAGER)
    await _saved(admin, "/api/signup/settings", opened)
    await _saved(admin, "/api/signup/settings", closed)
    readers = await _team(app, await _profile(app, ["spaces:read"]))
    await _configs(admin, {"domains": ["example.com"], "team_id": str(readers)}, {"domains": []})

    await _saved(admin, "/api/signup/settings", opened)

    assert await db_fetchval(app, "SELECT signup_enabled FROM signup_settings") is True
    assert await db_fetchval(app, "SELECT updated_by FROM signup_settings") == mallory


# --- Configurations : retirer une restriction est un élargissement --------------------------


async def test_supprimer_un_domaine_qui_tombe_dans_tous_les_domaines_est_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    """Les adresses du domaine recevaient un profil sans droits ; sans leur configuration,
    elles entrent dans l'équipe de « tous les domaines », que l'auteur ne peut pas donner."""
    managers = await _team(app, await _profile(app, _WIDER))
    guest = await _profile(app, [])
    own = {"domains": ["example.com"], "profile_id": str(guest)}
    everyone = {"domains": [], "team_id": str(managers)}
    await _configs(admin, own, everyone)
    await _manager(app, admin, _SIGNUP_MANAGER)

    removed = await admin.put("/api/signup/configs", json={"configs": [everyone]})

    _refused(removed, _CODE)
    assert await _domains(admin) == [["example.com"], []]
    # Même refus en ne retirant que le domaine, la configuration gardée pour un autre.
    moved = {**own, "domains": ["example.net"]}
    _refused(await admin.put("/api/signup/configs", json={"configs": [moved, everyone]}), _CODE)
    assert await _domains(admin) == [["example.com"], []]


async def test_admettre_un_domaine_qui_recevrait_un_profil_attribue_plus_large_est_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    """Une configuration sans équipe ni profil ne nomme rien, mais ses adresses reçoivent
    le « Profil attribué » : admettre un domaine jusque-là refusé, c'est le lui donner."""
    wider = await _profile(app, _WIDER)
    await _saved(admin, "/api/signup/settings", {"profile_id": str(wider)})
    restricted = {"domains": ["example.com"]}
    await _configs(admin, restricted)
    await _manager(app, admin, _SIGNUP_MANAGER)

    another_domain, every_domain = ["example.org"], list[str]()
    for domains in (another_domain, every_domain):
        widened = {"configs": [restricted, {"domains": domains}]}
        _refused(await admin.put("/api/signup/configs", json=widened), _CODE)
    # Le domaine ajouté à la configuration en place : même élargissement.
    extended = {"configs": [{"domains": ["example.com", "example.org"]}]}
    _refused(await admin.put("/api/signup/configs", json=extended), _CODE)
    assert await _domains(admin) == [["example.com"]]


async def test_retirer_le_profil_d_une_configuration_donne_le_profil_attribue(
    admin: AsyncClient, app: FastAPI
) -> None:
    wider = await _profile(app, _WIDER)
    included = await _profile(app, ["users:read"])
    await _saved(admin, "/api/signup/settings", {"profile_id": str(wider)})
    await _configs(admin, {"domains": ["example.com"], "profile_id": str(included)})
    await _manager(app, admin, _SIGNUP_MANAGER)

    bare = await admin.put("/api/signup/configs", json={"configs": [{"domains": ["example.com"]}]})

    _refused(bare, _CODE)
    assert (await _signup_configs(admin))[0]["profile_id"] == str(included)


async def test_retirer_la_restriction_compte_aussi_le_profil_par_defaut(
    admin: AsyncClient, app: FastAPI
) -> None:
    """Un compte né d'une première connexion OIDC reçoit le profil par défaut quand sa
    configuration n'en porte pas : il compte comme le « Profil attribué »."""
    await _configs(admin, {"domains": ["example.com"]})
    await db_fetchval(
        app, "UPDATE profiles SET capabilities = $1 WHERE is_default RETURNING 1", _WIDER
    )
    await _manager(app, admin, _SIGNUP_MANAGER)

    _refused(await admin.put("/api/signup/configs", json={"configs": []}), _CODE)
    assert await _domains(admin) == [["example.com"]]


# --- Cas limites acceptés --------------------------------------------------------------------


async def test_liste_vide_quand_aucune_configuration_n_existait(
    admin: AsyncClient, app: FastAPI
) -> None:
    await _saved(admin, "/api/signup/settings", {"profile_id": str(await _profile(app, _WIDER))})
    await _manager(app, admin, _SIGNUP_MANAGER)

    await _configs(admin)

    assert await _domains(admin) == []


async def test_suppression_qui_restreint_est_acceptee(admin: AsyncClient, app: FastAPI) -> None:
    """Les adresses concernées deviennent refusées : personne ne reçoit rien de plus, même
    si ce qui reste en place dépasse les droits de l'auteur."""
    managers = await _team(app, await _profile(app, _WIDER))
    await _saved(admin, "/api/signup/settings", {"profile_id": str(await _profile(app, _WIDER))})
    kept = {"domains": ["example.com"], "team_id": str(managers)}
    await _configs(admin, kept, {"domains": ["example.org"]}, {"domains": []})
    await _manager(app, admin, _SIGNUP_MANAGER)

    # « Tous les domaines » retiré : seuls les deux domaines nommés restent admis.
    await _configs(admin, kept, {"domains": ["example.org"]})
    assert await _domains(admin) == [["example.com"], ["example.org"]]
    # Puis la configuration d'un domaine : ses adresses sont refusées.
    await _configs(admin, kept)
    assert await _domains(admin) == [["example.com"]]
    async with app.state.pool.acquire() as conn:
        assert await db_resolve_arrival(conn, "a@example.org", verified=True) is None


async def test_profil_attribue_vide(admin: AsyncClient, app: FastAPI) -> None:
    """Sans « Profil attribué », une adresse nouvellement admise ne reçoit que le profil par
    défaut, sans droits à l'installation. Et le vider reste permis, inscriptions fermées,
    même avec une configuration d'administrateur plus large en place."""
    managers = await _team(app, await _profile(app, _WIDER))
    wider = await _profile(app, _WIDER)
    await _configs(admin, {"domains": ["example.com"]}, {"domains": [], "team_id": str(managers)})
    await _saved(admin, "/api/signup/settings", {"profile_id": str(wider), "link_minutes": 30})
    await _manager(app, admin, _SIGNUP_MANAGER)

    await _saved(admin, "/api/signup/settings", {"profile_id": None, "link_minutes": 30})

    assert await db_fetchval(app, "SELECT profile_id FROM signup_settings") is None
    # Retirer « tous les domaines → équipe » restreint ; puis la dernière restriction :
    # toute adresse est admise, sans équipe ni profil attribué.
    await _configs(admin, {"domains": ["example.com"]})
    await _configs(admin)
    assert await _domains(admin) == []


# --- Le reste de la page, la fermeture, l'administrateur -------------------------------------


async def test_le_reste_de_la_page_et_la_fermeture_restent_permis(
    admin: AsyncClient, app: FastAPI
) -> None:
    """Une configuration d'administrateur qui dépasse les droits du compte de réglages ne
    l'empêche ni de corriger la durée du lien, ni de proposer « Mot de passe oublié », ni
    de fermer les inscriptions. Les rouvrir ensuite lui est refusé."""
    await _mail_ready(admin, app)
    managers = await _team(app, await _profile(app, _WIDER))
    guest = await _profile(app, [])
    await _configs(admin, {"domains": [], "team_id": str(managers)})
    opened = {"profile_id": str(guest), "signup_enabled": True, "link_minutes": 30}
    await _saved(admin, "/api/signup/settings", opened)
    await _manager(app, admin, _SIGNUP_MANAGER)

    edited = {**opened, "link_minutes": 45, "reset_enabled": True}
    await _saved(admin, "/api/signup/settings", edited)
    closed = {**edited, "signup_enabled": False}
    await _saved(admin, "/api/signup/settings", closed)

    row = "SELECT signup_enabled, reset_enabled, link_minutes FROM signup_settings"
    async with app.state.pool.acquire() as conn:
        assert tuple(await conn.fetchrow(row)) == (False, True, 45)
    _refused(await admin.put("/api/signup/settings", json=edited), _CODE)
    assert await db_fetchval(app, "SELECT signup_enabled FROM signup_settings") is False


async def test_refus_du_profil_attribue_journalise_sans_ligne_d_historique(
    admin: AsyncClient, app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    wider = await _profile(app, _WIDER)
    await _manager(app, admin, _SIGNUP_MANAGER)
    written = await _audit_lines(app)
    capsys.readouterr()

    _refused(await admin.put("/api/signup/settings", json={"profile_id": str(wider)}), _CODE)

    [refusal] = _logged(capsys, "signup_profile_refused")
    assert (refusal["level"], refusal["reason"]) == ("warning", _CODE)
    assert refusal["profile"] == str(wider)
    assert await _audit_lines(app) == written


async def test_l_administrateur_rouvre_et_retire_les_restrictions_comme_avant(
    admin: AsyncClient, app: FastAPI
) -> None:
    await _mail_ready(admin, app)
    managers = await _team(app, await _profile(app, _WIDER))
    wider = await _profile(app, _WIDER)
    await _configs(admin, {"domains": ["example.com"], "team_id": str(managers)})
    closed = {"profile_id": str(wider), "signup_enabled": False}
    await _saved(admin, "/api/signup/settings", closed)
    written = await _audit_lines(app)

    await _saved(admin, "/api/signup/settings", {**closed, "signup_enabled": True})
    await _configs(admin)

    assert await db_fetchval(app, "SELECT signup_enabled FROM signup_settings") is True
    assert await _domains(admin) == []
    assert await _audit_lines(app) == written + 2


# --- La règle est dans le service : aucun appelant ne l'évite --------------------------------


async def test_le_service_refuse_sans_passer_par_la_route(admin: AsyncClient, app: FastAPI) -> None:
    managers = await _team(app, await _profile(app, _WIDER))
    guest, wider = await _profile(app, []), await _profile(app, _WIDER)
    await _configs(admin, {"domains": ["example.com"], "team_id": str(managers)})
    await _saved(admin, "/api/signup/settings", {"profile_id": str(guest)})
    mallory = await _manager(app, admin, _SIGNUP_MANAGER)
    async with app.state.pool.acquire() as conn:
        author = await db_get_user_by_id(conn, mallory)
        assert author is not None
        reopened = SignupSettings(signup_enabled=True, profile_id=guest)
        with pytest.raises(OwnRightsError) as refused:
            await settings_service.db_save(conn, reopened, author)
        assert refused.value.code == _CODE
        # Le « Profil attribué » plus large : retirer la restriction le donnerait à tous.
        await conn.execute("UPDATE signup_settings SET profile_id = $1", wider)
        with pytest.raises(OwnRightsError) as refused:
            await configs_service.db_replace_configs(conn, [], author)
        assert refused.value.code == _CODE
        # Ce que l'auteur a le droit de faire passe par les mêmes fonctions.
        await settings_service.db_save(
            conn, SignupSettings(profile_id=wider, link_minutes=45), author
        )
        kept = ConfigInput(("example.com",), managers, None)
        await configs_service.db_replace_configs(conn, [kept], author)
    assert await db_fetchval(app, "SELECT signup_enabled FROM signup_settings") is False
    assert await db_fetchval(app, "SELECT link_minutes FROM signup_settings") == 45
    assert await _domains(admin) == [["example.com"]]


# --- Le modèle : ce que reçoit chaque adresse ------------------------------------------------


async def _pose(app: FastAPI, configs: list[ConfigInput]) -> None:
    """Des configurations posées directement en base, à la place de celles en place."""
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM signup_configs")
        for position, config in enumerate(configs):
            config_id = await conn.fetchval(
                "INSERT INTO signup_configs (position, team_id, profile_id) "
                "VALUES ($1, $2, $3) RETURNING id",
                position,
                config.team_id,
                config.profile_id,
            )
            await conn.executemany(
                "INSERT INTO signup_config_domains (domain, config_id) VALUES ($1, $2)",
                [(domain, config_id) for domain in config.domains],
            )


async def test_le_modele_suit_le_choix_fait_a_l_arrivee(app: FastAPI) -> None:
    """`received_by_domain` ne décide rien : il redit `db_resolve_arrival`, pour une adresse
    vérifiée de chaque domaine et pour une adresse non vérifiée (jamais un domaine)."""
    team, profile = await _team(app), await _profile(app, [])
    fallback = frozenset({uuid.uuid4()})
    states = [
        [],
        [ConfigInput(("example.com",), team, None)],
        [ConfigInput(("example.com", "example.net"), None, None)],
        [ConfigInput(("example.com",), team, None), ConfigInput((), None, profile)],
        [ConfigInput((), team, None)],
    ]
    for state in states:
        await _pose(app, state)
        async with app.state.pool.acquire() as conn:
            model = received_by_domain(await configs_service.db_current_configs(conn), fallback)
            cases = [
                (d, True, model.get(d, model.get(OTHER_DOMAINS)))
                for d in ("example.com", "example.org")
            ]
            cases.append(("example.com", False, model.get(OTHER_DOMAINS)))
            for domain, verified, received in cases:
                arrival = await db_resolve_arrival(conn, f"a@{domain}", verified=verified)
                if arrival is None:
                    assert received is None, (state, domain, verified)
                    continue
                profiles = frozenset({arrival.profile_id}) if arrival.profile_id else fallback
                assert received == Received(arrival.team_id, profiles), (state, domain, verified)


def test_restreindre_ne_donne_rien_a_verifier() -> None:
    team, profile, fallback = uuid.uuid4(), uuid.uuid4(), frozenset({uuid.uuid4()})
    both = ConfigInput(("example.com", "example.org"), team, None)
    everyone = ConfigInput((), None, profile)
    narrowed: list[tuple[list[ConfigInput], list[ConfigInput]]] = [
        ([both, everyone], [both]),  # « tous les domaines » retiré
        ([both], [ConfigInput(("example.com",), team, None)]),  # un domaine retiré
        ([everyone], [ConfigInput(("example.com",), None, profile)]),  # réduit à un domaine
        ([], [ConfigInput(("example.com",), None, None)]),  # première restriction
        ([both], [both]),  # rien ne change
        ([], []),
    ]
    for before, after in narrowed:
        given = newly_given(
            received_by_domain(before, fallback), received_by_domain(after, fallback)
        )
        assert given == ([], []), (before, after)


def test_elargir_donne_ce_que_recoivent_les_adresses_concernees() -> None:
    team, other_team, profile = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assigned = uuid.uuid4()
    fallback = frozenset({assigned})
    own = ConfigInput(("example.com",), team, None)
    everyone = ConfigInput((), other_team, None)

    def given(
        before: list[ConfigInput], after: list[ConfigInput]
    ) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
        return newly_given(
            received_by_domain(before, fallback), received_by_domain(after, fallback)
        )

    # Dernière restriction retirée : toute adresse reçoit le profil de repli.
    assert given([ConfigInput(("example.com",), None, profile)], []) == ([], [assigned])
    # Le domaine privé de sa configuration tombe dans « tous les domaines ».
    assert given([own, everyone], [everyone]) == ([other_team], [])
    # Un domaine jusque-là refusé : l'équipe, et le profil de repli.
    wider = ConfigInput(("example.com", "example.org"), team, None)
    assert given([own], [wider]) == ([team], [assigned])
    # Le profil de la configuration retiré : le profil de repli à sa place.
    bare = ConfigInput(("example.com",), None, None)
    assert given([ConfigInput(("example.com",), None, profile)], [bare]) == ([], [assigned])
    # Une autre cible pour les mêmes adresses.
    assert given([own], [ConfigInput(("example.com",), other_team, None)]) == ([other_team], [])
