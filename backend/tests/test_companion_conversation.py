"""Conversation stockée avec un compagnon (volet, ticket 39c6c26c) : une par personne,
gardée en base, reprise par le moteur après un redémarrage, vidée sur demande ;
contexte d'écran joint au message ; refus nommés pour un message vide ou trop long."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI

from ossie_studio.api.companions import MAX_PROMPT_CHARS
from ossie_studio.app_settings.service import COMPANION_ATTACHMENT_MAX_BYTES, db_set
from ossie_studio.companions import errors
from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.conversation import (
    REPLAY_MAX_CHARS,
    StoredMessage,
    in_reply_order,
    replay_prefix,
)
from tests.test_companions import FakeRuntime, _accept, _events, _ready, _say

CONVERSATION = f"/api/companions/{GITHUB_COPILOT}/conversation"
MESSAGES = f"/api/companions/{GITHUB_COPILOT}/messages"


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


def _delta_text(events: list[dict[str, object]]) -> str:
    return "".join(str(e["text"]) for e in events if e["type"] == "delta")


async def test_la_conversation_est_stockee_et_relue(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"], token="gho_ana")
    _events(await _say(ana, "bonjour"))

    messages = (await ana.get(CONVERSATION)).json()["messages"]
    assert [(m["role"], m["content"]) for m in messages] == [
        ("user", "bonjour"),
        ("assistant", "gho_anabonjour"),
    ]


async def test_appels_d_outils_stockes_en_forme_compacte(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    _events(await _say(ana, "call resolve_merge"))
    reply = (await ana.get(CONVERSATION)).json()["messages"][-1]
    assert reply["tools"] == [{"tool": "resolve_merge", "success": False}]


async def test_personne_ne_lit_la_conversation_d_un_autre(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    bob = await _ready(app, "bob@example.org", ["spaces:read"])
    _events(await _say(ana, "secret d'ana"))
    assert (await bob.get(CONVERSATION)).json()["messages"] == []
    # Vider la sienne ne touche pas celle de l'autre.
    assert (await bob.delete(CONVERSATION)).status_code == 204
    assert len((await ana.get(CONVERSATION)).json()["messages"]) == 2


async def test_nouvelle_conversation_vide_et_repart_sans_les_echanges(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    _events(await _say(ana, "premier sujet"))
    assert (await ana.delete(CONVERSATION)).status_code == 204
    assert (await ana.get(CONVERSATION)).json()["messages"] == []
    assert fake_runtime.sessions[0].closed

    text = _delta_text(_events(await _say(ana, "second sujet")))
    assert "premier sujet" not in text
    assert len(fake_runtime.sessions) == 2


async def test_apres_un_redemarrage_le_moteur_recoit_les_echanges_precedents(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    _events(await _say(ana, "je travaille sur le CRM"))
    # Redémarrage simulé : toutes les sessions du moteur sont perdues, la base reste.
    await app.state.companion_sessions.close_all()

    text = _delta_text(_events(await _say(ana, "et ensuite ?")))
    assert "User: je travaille sur le CRM\n\nYou: gho_bonje travaille sur le CRM" in text
    assert "[Earlier messages of this conversation:]" in text
    assert text.endswith("et ensuite ?")
    # Seul le premier tour d'une session neuve rejoue l'historique.
    assert "Earlier" not in _delta_text(_events(await _say(ana, "encore")))


async def test_le_contexte_d_ecran_accompagne_le_message_sans_etre_stocke(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    context = {
        "screen": "/cartographie/types/application",
        "object": {"type": "application", "key": "CRM"},
    }
    response = await ana.post(MESSAGES, json={"text": "décris-le", "context": context})
    assert _delta_text(_events(response)).endswith(
        "[Ossie-studio context: no space selected; screen /cartographie/types/application "
        '(document carto_type {"slug": "application"}); selected application CRM]'
        "\n\ndécris-le"
    )
    # La page regardée est gardée pour get_current_page (08/12/2026).
    async with app.state.pool.acquire() as conn:
        page = await conn.fetchrow("SELECT path, selected FROM companion_pages")
    assert page["path"] == "/cartographie/types/application"
    assert json.loads(page["selected"]) == {"type": "application", "key": "CRM"}
    # Sans objet sélectionné : l'écran seul.
    response = await ana.post(
        MESSAGES, json={"text": "et ici ?", "context": {"screen": "/sources"}}
    )
    assert "[Ossie-studio context: no space selected; screen /sources]\n\net ici ?" in _delta_text(
        _events(response)
    )
    stored = [
        m["content"]
        for m in (await ana.get(CONVERSATION)).json()["messages"]
        if m["role"] == "user"
    ]
    assert stored == ["décris-le", "et ici ?"]


async def test_message_vide_ou_trop_long_refuse_jamais_tronque(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    for text, field in (
        ("   ", "companion_message_empty"),
        ("x" * (MAX_PROMPT_CHARS + 1), "companion_message_too_long"),
    ):
        response = await ana.post(MESSAGES, json={"text": text})
        assert response.status_code == 400
        assert response.json()["error_args"]["fields"] == [field]
    assert (await ana.get(CONVERSATION)).json()["messages"] == []
    # À la limite exacte : envoyé.
    _events(await ana.post(MESSAGES, json={"text": "x" * MAX_PROMPT_CHARS}))


async def test_compagnon_inconnu_conversation_404(app: FastAPI, fake_runtime: FakeRuntime) -> None:
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    assert (await ana.get("/api/companions/inconnu/conversation")).status_code == 404


def test_la_reprise_omet_les_echanges_les_plus_anciens_au_dela_de_la_borne() -> None:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    long = "a" * (REPLAY_MAX_CHARS // 2)
    history = [
        StoredMessage(i, "user" if i % 2 == 0 else "assistant", f"{i}:{long}", [], None, now)
        for i in range(4)
    ]
    prefix = replay_prefix(history)
    assert "(oldest ones omitted)" in prefix
    assert "3:" in prefix and "0:" not in prefix
    assert replay_prefix([]) == ""


async def test_fichiers_joints_recus_par_le_compagnon_seuls_nom_et_taille_gardes(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    files = [{"name": "clients.csv", "content": "id;nom\n1;Ana"}]
    response = await ana.post(MESSAGES, json={"text": "résume", "attachments": files})
    text = _delta_text(_events(response))
    assert "----- BEGIN ATTACHED FILE: clients.csv -----\nid;nom\n1;Ana\n" in text
    assert text.endswith("----- END ATTACHED FILE: clients.csv -----\n\nrésume")

    [stored, _reply] = (await ana.get(CONVERSATION)).json()["messages"]
    assert stored["content"] == "résume"
    assert stored["attachments"] == [{"name": "clients.csv", "size": 12}]


async def test_un_message_peut_n_etre_que_des_fichiers(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    files = [{"name": "a.md", "content": "# Titre"}]
    response = await ana.post(MESSAGES, json={"text": "", "attachments": files})
    assert "# Titre" in _delta_text(_events(response))


async def test_fichiers_refuses_avec_un_motif_nomme(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    limit = 200 * 1024
    cases = (
        (
            [{"name": "gros.txt", "content": "é" * (limit // 2 + 1)}],
            "companion_attachments_too_large",
        ),
        (
            [{"name": f"f{i}.txt", "content": "x"} for i in range(11)],
            "companion_attachments_too_many",
        ),
        ([{"name": "../etc/passwd", "content": "x"}], "companion_attachment_name_invalid"),
        ([{"name": "image.png", "content": "PNG\x00\x01"}], "companion_attachment_not_text"),
    )
    for files, field in cases:
        response = await ana.post(MESSAGES, json={"text": "lis", "attachments": files})
        assert response.status_code == 400, field
        assert response.json()["error_args"]["fields"] == [field]
    assert (await ana.get(CONVERSATION)).json()["messages"] == []
    # À la limite exacte (octets UTF-8 cumulés) : envoyé.
    files = [{"name": "a.txt", "content": "x" * (limit - 1)}, {"name": "b.txt", "content": "y"}]
    assert (await ana.post(MESSAGES, json={"text": "lis", "attachments": files})).status_code == 200


async def test_la_taille_maximale_se_regle_sur_la_page_parametres(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    async with app.state.pool.acquire() as conn:
        await db_set(conn, COMPANION_ATTACHMENT_MAX_BYTES, 2048, None)
    [available] = (await ana.get("/api/companions")).json()
    assert available["max_attachment_bytes"] == 2048
    files = [{"name": "a.txt", "content": "x" * 2049}]
    response = await ana.post(MESSAGES, json={"text": "lis", "attachments": files})
    assert response.json()["error_args"] == {
        "fields": ["companion_attachments_too_large"],
        "max_kb": 2,
        "max_files": 10,
    }


def test_la_reprise_ne_rejoue_que_ce_que_le_moteur_a_recu() -> None:
    """Second tour de revue de Gael (11/12/2026, point 2) : un message jamais envoyé au
    moteur (refusé, retiré de la file, abandonné) et la réponse vide qui porte son erreur
    ne sont pas rejoués ; un tour réellement envoyé, même en échec, l'est comme avant."""
    now = datetime.now(UTC)
    history = [
        StoredMessage(1, "user", "envoyé", [], None, now),
        StoredMessage(2, "assistant", "réponse partielle", [], errors.COMPANION_TURN_FAILED, now),
        StoredMessage(3, "user", "jamais parti", [], None, now, unsent=True),
        StoredMessage(4, "assistant", "", [], errors.COMPANION_QUEUE_FULL, now, unsent=True),
    ]
    prefix = replay_prefix(history)
    assert "User: envoyé" in prefix and "You: réponse partielle" in prefix
    assert "jamais parti" not in prefix
    # Les messages écartés ne sont pas des échanges « omis » faute de place.
    assert "(oldest ones omitted)" not in prefix
    assert replay_prefix(history[2:]) == ""


def test_chaque_reponse_suit_sa_question_le_reste_dans_l_ordre_d_ecriture() -> None:
    """Troisième tour de revue de Gael (11/12/2026) : une réponse suit toujours sa
    question. Les messages d'avant (sans question liée) gardent l'ordre d'écriture, et une
    réponse dont la question a été vidée garde sa place."""
    now = datetime.now(UTC)

    def message(i: int, role: str, reply_to: int | None = None) -> StoredMessage:
        return StoredMessage(i, role, f"m{i}", [], None, now, reply_to=reply_to)

    written = [
        message(1, "user"),
        message(2, "assistant"),  # d'avant : sans question liée
        message(3, "user"),
        message(4, "user"),  # refusé pendant le tour de 3…
        message(5, "assistant", reply_to=4),
        message(6, "assistant", reply_to=3),  # … dont la réponse arrive après
        message(7, "assistant", reply_to=99),  # question vidée entre-temps
    ]
    assert [m.id for m in in_reply_order(written)] == [1, 2, 3, 6, 4, 5, 7]


def test_la_reprise_cite_les_fichiers_joints_sans_leur_contenu() -> None:
    message = StoredMessage(
        1, "user", "résume", [], None, datetime.now(UTC), [{"name": "a.csv", "size": 3}]
    )
    assert "(attached files, content no longer available: a.csv)" in replay_prefix([message])


async def test_les_messages_anterieurs_aux_fichiers_joints_se_relisent(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    """Régression du 07/12/2026 : un message écrit avant la migration 0085 a la valeur
    par défaut de la colonne (une liste jsonb, pas un texte) ; la conversation doit
    rester lisible et accepter un nouveau message."""
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
        await conn.execute(
            "INSERT INTO companion_messages (user_id, companion_id, role, content) "
            "VALUES ($1, $2, 'user', 'ancien message')",
            user_id,
            GITHUB_COPILOT,
        )
    response = await ana.get(CONVERSATION)
    assert response.status_code == 200
    [old] = response.json()["messages"]
    assert (old["content"], old["tools"], old["attachments"]) == ("ancien message", [], [])
    assert (await ana.post(MESSAGES, json={"text": "et maintenant ?"})).status_code == 200
