"""Ce que PostgreSQL refuse dans un texte (`db/text.py`, ticket bdc43b2a) : la règle, dite
une seule fois, et vérifiée contre une vraie base. Puis le refus d'une valeur à
l'écriture (`db/refusal.py`) : à quoi il se reconnaît, et ce qu'il laisse intact."""

from __future__ import annotations

from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI

from ossie_studio.db.refusal import VALUE_REFUSED, undoable
from ossie_studio.db.text import (
    REPLACEMENT,
    is_storable,
    is_storable_json,
    storable_json,
    storable_text,
)

R = REPLACEMENT

# Texte refusé → ce que le filtre en rend.
_REFUSED = {
    "nul": ("fin de champ \x00", f"fin de champ {R}"),
    "nul-au-milieu": ("Acme\x00API", f"Acme{R}API"),
    "demi-haut": ("Commande \ud83d", f"Commande {R}"),
    "demi-bas": ("r\udce9sum\udce9.txt", f"r{R}sum{R}.txt"),
    "demi-haut-au-milieu": ("a\ud83db", f"a{R}b"),
    "bas-puis-haut": ("\ude00\ud83d", f"{R}{R}"),
    # Deux moitiés dans l'ordre forment un vrai caractère : recomposé, pas remplacé.
    "paire": ("sourire \ud83d\ude00 !", "sourire \U0001f600 !"),
    "paire-entouree-de-moities": ("\ud83d\ud83d\ude00\ude00", f"{R}\U0001f600{R}"),
    "nul-entre-deux-moities": ("\ud83d\x00\ude00", f"{R}{R}{R}"),
}
# Textes que la base range tels quels, même inhabituels.
_ACCEPTED = [
    "",
    "Livre",
    "résumé — « été »",
    "sourire \U0001f600",
    "\ufffd déjà remplacé",
    "contrôles \x01\x1f\x7f\x80 et bornes \uffff\U0010ffff",
    # Un antislash suivi de « u0000 », écrit tel quel, n'est pas un caractère nul.
    "c:\\u0000",
]


@pytest.mark.parametrize("text", _ACCEPTED)
def test_un_texte_que_la_base_range_est_rendu_tel_quel(text: str) -> None:
    assert is_storable(text)
    assert storable_text(text) is text


@pytest.mark.parametrize(("text", "expected"), _REFUSED.values(), ids=_REFUSED.keys())
def test_un_texte_refuse_est_remplace_jamais_retire(text: str, expected: str) -> None:
    assert not is_storable(text)
    cleaned = storable_text(text)
    assert cleaned == expected
    assert is_storable(cleaned)
    cleaned.encode("utf-8")
    # Déjà rangeable : le filtre ne change plus rien.
    assert storable_text(cleaned) is cleaned


def test_valeur_json_cles_comprises() -> None:
    value = {
        "titre\x00": "Acme\x00API",
        "liste": ["a\ud83d", ("b\udce9", 1), {"c\x00": None}],
        "sain": {"n": 1, "f": 1.5, "b": True, "v": None, "t": "résumé"},
        3: "clé non textuelle",
    }
    assert not is_storable_json(value)
    cleaned = storable_json(value)
    assert cleaned == {
        f"titre{R}": f"Acme{R}API",
        "liste": [f"a{R}", [f"b{R}", 1], {f"c{R}": None}],
        "sain": {"n": 1, "f": 1.5, "b": True, "v": None, "t": "résumé"},
        3: "clé non textuelle",
    }
    assert is_storable_json(cleaned)
    assert storable_json(cleaned) is cleaned


@pytest.mark.parametrize("value", [None, 1, "Livre", ["a", {"b": ("c", None)}], {"a": {"b": []}}])
def test_valeur_json_sans_rien_a_remplacer_rendue_telle_quelle(value: Any) -> None:
    assert is_storable_json(value)
    assert storable_json(value) is value


def test_deux_cles_devenues_identiques_la_derniere_l_emporte() -> None:
    assert storable_json({"id\x00": 1, f"id{R}": 2}) == {f"id{R}": 2}
    # Remplacer plutôt que retirer : la clé voisine, saine, n'est pas écrasée.
    assert storable_json({"id": 1, "id\x00": 2}) == {"id": 1, f"id{R}": 2}


# --- La règle, contre une vraie base ---------------------------------------------------------


@pytest.fixture
async def conn(app: FastAPI) -> asyncpg.Connection:
    async with app.state.pool.acquire() as connection:
        yield connection


@pytest.mark.parametrize(("text", "expected"), _REFUSED.values(), ids=_REFUSED.keys())
async def test_postgresql_refuse_le_texte_et_range_ce_que_le_filtre_rend(
    conn: asyncpg.Connection, text: str, expected: str
) -> None:
    """Colonne `text` : tout ce que le filtre dit refusé l'est, et ce qu'il rend revient
    identique."""
    with pytest.raises(asyncpg.DataError):
        await conn.fetchval("SELECT $1::text", text)
    assert await conn.fetchval("SELECT $1::text", storable_text(text)) == expected


@pytest.mark.parametrize(("text", "expected"), _REFUSED.values(), ids=_REFUSED.keys())
async def test_postgresql_range_la_valeur_json_que_le_filtre_rend(
    conn: asyncpg.Connection, text: str, expected: str
) -> None:
    """Valeur `jsonb`, en valeur comme en clé. PostgreSQL recompose lui-même une paire :
    le filtre rend alors ce que la base aurait rangé."""
    value = {"valeur": text, text: ["clé"]}
    stored = await conn.fetchval("SELECT $1::jsonb", storable_json(value))
    assert stored == {"valeur": expected, expected: ["clé"]}
    if R in expected:
        with pytest.raises(asyncpg.DataError):
            await conn.fetchval("SELECT $1::jsonb", value)
    else:
        assert await conn.fetchval("SELECT $1::jsonb", value) == stored


@pytest.mark.parametrize("text", _ACCEPTED)
async def test_postgresql_range_tel_quel_ce_que_le_filtre_laisse_passer(
    conn: asyncpg.Connection, text: str
) -> None:
    assert await conn.fetchval("SELECT $1::text", text) == text
    assert await conn.fetchval("SELECT $1::jsonb", {text: [text]}) == {text: [text]}


# --- Le refus d'une valeur à l'écriture ------------------------------------------------------


@pytest.mark.parametrize(
    ("cast", "value"),
    [
        ("text", "a\x00b"),
        ("text", "a\ud83db"),
        ("jsonb", {"a\x00": 1}),
        ("jsonb", ["a\udce9"]),
        # Aucun texte en cause : un nombre qui n'est pas fini, une valeur qui ne s'encode pas.
        ("jsonb", {"prix": float("nan")}),
        ("jsonb", {"prix": float("inf")}),
        ("jsonb", {"quand": object()}),
        ("int", "douze"),
    ],
    ids=["nul", "moitie", "cle-nul", "json-moitie", "nan", "infini", "non-encodable", "type"],
)
async def test_une_valeur_refusee_se_reconnait(
    conn: asyncpg.Connection, cast: str, value: Any
) -> None:
    with pytest.raises(VALUE_REFUSED):
        await conn.fetchval(f"SELECT $1::{cast}", value)


@pytest.mark.parametrize(
    "error",
    [
        asyncpg.PostgresConnectionError,
        asyncpg.DeadlockDetectedError,
        asyncpg.QueryCanceledError,
        asyncpg.LockNotAvailableError,
        asyncpg.UniqueViolationError,
        OSError,
        TimeoutError,
    ],
)
def test_une_base_qui_manque_ne_designe_aucune_valeur(error: type[Exception]) -> None:
    assert not issubclass(error, VALUE_REFUSED)


async def test_un_refus_dans_une_transaction_n_emporte_que_son_ecriture(
    conn: asyncpg.Connection,
) -> None:
    async with conn.transaction():
        await conn.execute("CREATE TEMP TABLE essai (valeur jsonb) ON COMMIT DROP")
        await conn.execute("INSERT INTO essai VALUES ($1)", {"a": 1})
        with pytest.raises(VALUE_REFUSED):
            async with undoable(conn):
                await conn.execute("INSERT INTO essai VALUES ($1)", {"b": 2})
                await conn.execute("INSERT INTO essai VALUES ($1)", {"c\x00": 3})
        # La transaction reste utilisable ; seule l'écriture tentée est annulée.
        async with undoable(conn):
            await conn.execute("INSERT INTO essai VALUES ($1)", {"d": 4})
        rows = await conn.fetch("SELECT valeur FROM essai ORDER BY valeur::text")
        assert [r["valeur"] for r in rows] == [{"a": 1}, {"d": 4}]


async def test_hors_transaction_la_tentative_n_en_ouvre_pas(conn: asyncpg.Connection) -> None:
    async with undoable(conn):
        assert not conn.is_in_transaction()
    with pytest.raises(VALUE_REFUSED):
        async with undoable(conn):
            await conn.fetchval("SELECT $1::text", "a\x00b")
    assert await conn.fetchval("SELECT 1") == 1
