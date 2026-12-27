"""Copie en base des journaux (`logsink`) : un vidage qui échoue ne perd plus d'événements
en silence, et un événement non insérable n'emporte que lui (ticket 5c4b0905). Sans base :
pool et connexion simulés."""

from __future__ import annotations

import json
import queue
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI

from ossie_studio import logsink


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """File et état propres à chaque test : le module les garde au niveau du processus."""
    monkeypatch.setattr(logsink, "_queue", queue.SimpleQueue())
    monkeypatch.setattr(logsink.STATE, "enabled", True)
    monkeypatch.setattr(logsink.STATE, "dropped", 0)


class _Conn:
    """Connexion simulée : refuse en bloc tout lot qui contient une ligne « poison »
    (comme `executemany`, atomique) et, ligne à ligne, seulement cette ligne."""

    def __init__(self) -> None:
        self.rows: list[tuple[Any, ...]] = []

    async def execute(self, sql: str, *args: Any) -> str:
        if sql.startswith("INSERT"):
            self._check(args)
            self.rows.append(args)
        return "OK"

    async def executemany(self, sql: str, rows: list[tuple[Any, ...]]) -> None:
        for row in rows:
            self._check(row)
        self.rows.extend(rows)

    @staticmethod
    def _check(row: tuple[Any, ...]) -> None:
        if "poison" in row[2]:
            raise asyncpg.exceptions.DataError("ligne refusée par la base")
        if "coupure" in row[2]:
            raise OSError("connexion perdue")


class _Pool:
    def __init__(self, conn: _Conn | None = None) -> None:
        self.conn = conn

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[_Conn]:
        if self.conn is None:
            raise OSError("base injoignable")
        yield self.conn


def _log(name: str, **fields: Any) -> None:
    logsink.tap(None, "info", {"event": name, "level": "info", **fields})


async def test_un_lot_dont_l_ecriture_echoue_est_compte_comme_non_copie() -> None:
    for i in range(3):
        _log("evenement", i=i)
    with pytest.raises(OSError):
        await logsink.flush(_Pool())  # type: ignore[arg-type]
    assert logsink._queue.empty()
    assert logsink.STATE.dropped == 3


async def test_un_evenement_refuse_par_la_base_n_emporte_que_lui() -> None:
    _log("avant")
    _log("poison")
    _log("apres")
    conn = _Conn()
    assert await logsink.flush(_Pool(conn)) == 2  # type: ignore[arg-type]
    assert [r[2] for r in conn.rows] == ["avant", "apres"]
    assert logsink.STATE.dropped == 1


async def test_coupure_pendant_le_repli_ne_compte_que_le_reste() -> None:
    """Base coupée au milieu du repli ligne à ligne : seules les lignes ni écrites ni
    déjà comptées s'ajoutent au compteur (jamais deux fois la même)."""
    _log("avant")
    _log("poison")
    _log("coupure")
    _log("apres")
    conn = _Conn()
    with pytest.raises(OSError):
        await logsink.flush(_Pool(conn))  # type: ignore[arg-type]
    assert [r[2] for r in conn.rows] == ["avant"]
    # « poison » refusée (1), « coupure » et « apres » jamais écrites (2).
    assert logsink.STATE.dropped == 3


async def test_un_evenement_non_serialisable_n_emporte_que_lui() -> None:
    circular: dict[str, Any] = {}
    circular["self"] = circular
    _log("avant")
    _log("circulaire", data=circular)
    _log("cle", data={("a", "b"): 1})
    _log("apres")
    conn = _Conn()
    assert await logsink.flush(_Pool(conn)) == 2  # type: ignore[arg-type]
    assert [r[2] for r in conn.rows] == ["avant", "apres"]
    assert logsink.STATE.dropped == 2


def test_caractere_nul_et_texte_non_encodable_nettoyes() -> None:
    _at, _level, name, data = logsink._row(
        {"event": "mcp_call\x00", "level": "info", "primitive": "x\x00y", "bad": "a\ud800b"}
    )
    assert "\x00" not in name and "\\u0000" not in data
    data.encode("utf-8")
    # Remplacé, pas retiré : la règle du filtre commun (`db/text.py`, ticket bdc43b2a).
    assert json.loads(data) == {"primitive": "x\ufffdy", "bad": "a\ufffdb"}
    assert name == "mcp_call\ufffd"
    # Un antislash suivi de « u0000 » écrit tel quel n'est pas un caractère nul : gardé.
    assert json.loads(logsink._row({"event": "e", "path": "c:\\u0000"})[3])["path"] == "c:\\u0000"


def test_la_file_reste_bornee(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logsink, "QUEUE_MAX", 5)
    for i in range(8):
        _log("evenement", i=i)
    assert logsink._queue.qsize() == 5 and logsink.STATE.dropped == 3


async def test_ses_propres_evenements_ne_sont_pas_recopies() -> None:
    _log("logsink_failed", error="OSError")
    _log("logsink_dropped", count=3)
    assert logsink._queue.empty()


async def test_caractere_nul_ecrit_dans_la_vraie_base_sans_perdre_le_lot(app: FastAPI) -> None:
    """Sur PostgreSQL : `\\u0000` est refusé en `jsonb` et le caractère nul en `text`.
    Avant, l'événement d'un appel MCP à un outil au nom piégé faisait perdre tout le lot."""
    # Les journaux de l'application elle-même (démarrage, migrations) sont aussi copiés
    # pendant le test : la file est vidée avant les trois événements observés.
    logsink._queue = queue.SimpleQueue()
    _log("avant")
    _log("mcp_call", primitive="outil\x00inconnu", outcome="unknown_tool")
    _log("apres", bad="a\ud800b")
    assert await logsink.flush(app.state.pool) == 3
    assert logsink.STATE.dropped == 0
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT event, data FROM app_logs WHERE event IN ('avant', 'mcp_call', 'apres') "
            "ORDER BY event"
        )
    assert [r["event"] for r in rows] == ["apres", "avant", "mcp_call"]
    # Un objet, décodé par le pool (ticket c5166934) : plus une chaîne JSON à relire.
    assert rows[2]["data"]["primitive"] == "outil\ufffdinconnu"
    assert rows[0]["data"]["bad"] == "a\ufffdb"


async def test_copie_desactivee_vide_la_file_sans_ecrire_ni_compter() -> None:
    _log("evenement")
    logsink.STATE.enabled = False
    conn = _Conn()
    assert await logsink.flush(_Pool(conn)) == 0  # type: ignore[arg-type]
    assert logsink._queue.empty() and conn.rows == [] and logsink.STATE.dropped == 0


async def test_filtres_evenement_et_texte_litteraux_sans_jokers(app: FastAPI) -> None:
    """Ticket f1d77c93 : `_` et `%` saisis dans les filtres de `query_logs` (événement,
    texte) sont cherchés tels quels ; la casse reste ignorée."""
    logsink._queue = queue.SimpleQueue()
    _log("essai_ab", note="remise de 50% ici")
    _log("essaixab", note="remise de 50 euros")
    assert await logsink.flush(app.state.pool) == 2
    since = datetime.now(UTC) - timedelta(hours=1)
    async with app.state.pool.acquire() as conn:

        async def events(event: str = "", text: str = "") -> list[str]:
            rows = await logsink.query(
                conn, since=since, until=None, levels=[], event=event, text=text, limit=50
            )
            return sorted(r["event"] for r in rows if r["event"].startswith("essai"))

        assert await events(event="ESSAI_ab") == ["essai_ab"]
        assert await events(text="50%") == ["essai_ab"]
        # Barre finale : cherchée telle quelle, aucune erreur SQL.
        assert await events(event="essai\\") == []
        assert await events(text="ici\\") == []
        assert await events(event="essai") == ["essai_ab", "essaixab"]


async def test_donnees_rangees_en_objet_json_et_trouvees_par_la_recherche(app: FastAPI) -> None:
    """Ticket c5166934 : le pool encode déjà `jsonb` par `json.dumps` ; la chaîne JSON de
    `_row` était encodée une seconde fois et rangée comme une chaîne, où la recherche
    texte de `query_logs` voyait des `\\"` partout."""
    logsink._queue = queue.SimpleQueue()
    _log("objet_c5166934", code="x", note="ok")
    assert await logsink.flush(app.state.pool) == 1
    async with app.state.pool.acquire() as conn:
        kind = await conn.fetchval(
            "SELECT jsonb_typeof(data) FROM app_logs WHERE event = 'objet_c5166934'"
        )
        since = datetime.now(UTC) - timedelta(hours=1)
        rows = await logsink.query(
            conn, since=since, until=None, levels=[], event="", text='"code": "x"', limit=50
        )
    assert kind == "object"
    found = [r for r in rows if r["event"] == "objet_c5166934"]
    assert len(found) == 1 and found[0]["data"] == {"code": "x", "note": "ok"}


async def test_ligne_deja_rangee_en_chaine_relue_et_trouvee(app: FastAPI) -> None:
    """Ticket c5166934 : les lignes écrites avant la correction restent des chaînes JSON
    (aucune migration ne réécrit la table, elles partent avec la conservation). La
    lecture et la recherche texte les acceptent comme les nouvelles."""
    at = datetime.now(UTC)
    async with app.state.pool.acquire() as conn:
        await logsink.ensure_partition(conn, at.date())
        # Ce que l'ancienne écriture produisait : une chaîne JSON dans la colonne jsonb.
        await conn.execute(
            "INSERT INTO app_logs (logged_at, level, event, data) VALUES ($1, 'info', $2, $3)",
            at,
            "ancien_c5166934",
            json.dumps({"code": "y"}),
        )
        kind = await conn.fetchval(
            "SELECT jsonb_typeof(data) FROM app_logs WHERE event = 'ancien_c5166934'"
        )
        rows = await logsink.query(
            conn,
            since=at - timedelta(hours=1),
            until=None,
            levels=[],
            event="",
            text='"code": "y"',
            limit=50,
        )
    assert kind == "string"
    found = [r for r in rows if r["event"] == "ancien_c5166934"]
    assert len(found) == 1 and found[0]["data"] == {"code": "y"}


def test_log_exception_hors_terminal_ecrit_la_pile(capsys: pytest.CaptureFixture[str]) -> None:
    """Ticket 80ff1256, point 2 : hors terminal (rendu JSON), un `log.exception` écrit la
    pile dans la ligne JSON et dans la copie en base ; avant, seulement `exc_info: true`."""
    import structlog

    from ossie_studio.logging import setup_logging

    setup_logging()  # sous pytest, la sortie d'erreur n'est pas un terminal : rendu JSON
    log = structlog.get_logger("test-pile-80ff1256")
    try:
        raise ValueError("boum-80ff1256")
    except ValueError:
        log.exception("echec_de_test")
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["event"] == "echec_de_test"
    assert "Traceback" in line["exception"] and "boum-80ff1256" in line["exception"]
    copied = [e for e in _drain() if e.get("event") == "echec_de_test"]
    assert copied and "boum-80ff1256" in copied[0]["exception"]


def _drain() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while not logsink._queue.empty():
        out.append(logsink._queue.get_nowait())
    return out
