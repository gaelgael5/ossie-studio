"""Bases PostgreSQL des tests : une base modèle migrée une fois, copiée pour chaque test.

Pourquoi (ticket 1d21cf28, mesures du 06/12/2026 sur la machine de test) : jouer les 81 migrations
coûtait environ 1,8 s par test, soit l'essentiel de la préparation ; copier une base
déjà migrée (``CREATE DATABASE … TEMPLATE``) coûte environ 0,2 s, et l'application
démarre alors en 0,04 s (ses migrations sont déjà jouées). Vider les tables par
``TRUNCATE`` a été mesuré et écarté : environ 1 s, et il aurait fallu reposer les lignes
des migrations et deviner ce qu'un test a abîmé (schéma, verrous). Une copie neuve par
test répond à tout cela : chaque test part de l'état exact d'une base qui vient d'être
migrée, et ce qu'il laisse disparaît avec sa copie. Aucune donnée n'est partagée entre
deux tests (décision de Gael « 1.ok »).

Noms des bases (tous commencent par ``otest_``) :
- ``otest_tpl_<empreinte>`` : la base modèle. L'empreinte couvre les fichiers de
  migration et le code qui les joue : tant qu'ils ne changent pas, le modèle est
  réutilisé d'un lancement à l'autre (un test seul ne paie donc plus les migrations).
  Elle refuse toute connexion (``ALLOW_CONNECTIONS false``) : personne ne peut y écrire ;
- ``otest_<machine>_<pid>_<hasard>`` : la base d'un test (ou un modèle en construction).
  La machine et le numéro du processus disent à qui elle appartient : au lancement
  suivant, celles d'un processus mort de la même machine sont supprimées (arrêt brutal,
  Ctrl-C). On ne touche jamais aux bases d'un processus vivant : plusieurs lancements
  partagent le même PostgreSQL (bancs des agents, et plusieurs lanceurs au ticket 131ead21).
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import re
import socket
import threading
import uuid
import warnings
from collections.abc import Coroutine
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg

from ossie_studio.db import create_pool
from ossie_studio.db import migrate as migrate_module

# Base d'admin pour créer/supprimer les bases jetables. Surchargée par
# l'environnement sur une machine de test ; défaut = Postgres local de dev.
ADMIN_DSN = os.environ.get(
    "OSSIE_TEST_ADMIN_DSN", "postgresql://ossie:ossie@127.0.0.1:5432/postgres"
)
_BASE_DSN = ADMIN_DSN.rsplit("/", 1)[0]

PREFIX = "otest_"
TEMPLATE_PREFIX = f"{PREFIX}tpl_"
_HOST = hashlib.sha256(socket.gethostname().encode()).hexdigest()[:8]
_OWNED = re.compile(rf"^{PREFIX}([0-9a-f]{{8}})_(\d+)_[0-9a-z]+$")


def dsn_of(name: str) -> str:
    return f"{_BASE_DSN}/{name}"


def run_isolated[T](coro: Coroutine[Any, Any, T]) -> T:
    """Exécute `coro` dans un fil et une boucle à elle.

    Les fixtures de session sont synchrones et peuvent être demandées pendant que la
    boucle de pytest-asyncio d'un test tourne : un fil à part évite tout conflit de boucle.
    """
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def template_name() -> str:
    """Nom du modèle : change dès qu'une migration, ou la façon de les jouer, change."""
    digest = hashlib.sha256(Path(migrate_module.__file__).read_bytes())
    for path in sorted(migrate_module.MIGRATIONS_DIR.glob("*.sql")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return f"{TEMPLATE_PREFIX}{digest.hexdigest()[:16]}"


def _owned_name(kind: str = "") -> str:
    return f"{PREFIX}{_HOST}_{os.getpid()}_{kind}{uuid.uuid4().hex[:12]}"


async def _admin_execute(sql: str) -> None:
    conn = await asyncpg.connect(ADMIN_DSN)
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


async def drop_database(name: str) -> None:
    # FORCE déconnecte les sessions restantes au moment du drop (connexion, transaction
    # ou verrou laissés par le test), sans avoir à terminer des backends un par un.
    await _admin_execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


class BackgroundDropper:
    """Supprime les bases des tests finis dans un fil à part, pendant que le test suivant tourne.

    Pourquoi : sur la machine de test chargée, un ``DROP DATABASE`` prend 0,2 à 0,7 s (mesuré le
    06/12/2026), autant que la copie du modèle ; le test suivant n'a pas à l'attendre.
    Au plus `max_pending` suppressions en attente : au-delà, le test attend, pour ne pas
    remplir le disque si PostgreSQL supprime moins vite que les tests ne passent.
    Un échec de suppression n'est qu'un avertissement : la base reste, et le lancement
    suivant la supprime (``drop_leftovers``).
    """

    def __init__(self, max_pending: int = 4) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="otest-drop")
        self._slots = threading.BoundedSemaphore(max_pending)

    def submit(self, name: str) -> None:
        self._slots.acquire()
        future = self._executor.submit(asyncio.run, drop_database(name))
        future.add_done_callback(lambda f: self._done(name, f))

    def _done(self, name: str, future: Future[None]) -> None:
        self._slots.release()
        error = future.exception()
        if error is not None:
            warnings.warn(f"base de test {name} non supprimée : {error}", stacklevel=1)

    def close(self) -> None:
        """Attend la fin des suppressions en cours."""
        self._executor.shutdown(wait=True)


async def create_database(template: str | None) -> str:
    """Crée la base d'un test : copie de `template`, ou base vide (comme avant) si None."""
    name = _owned_name()
    if template is None:
        await _admin_execute(f'CREATE DATABASE "{name}"')
    else:
        await _admin_execute(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
    return name


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # processus d'un autre utilisateur : vivant
    return True


async def drop_leftovers() -> list[str]:
    """Supprime les bases laissées par un lancement mort de cette machine ; rend leurs noms.

    Seules les bases ``otest_<cette machine>_<pid>_…`` dont le processus n'existe plus
    sont supprimées. Les modèles, les bases d'une autre machine et l'ancien nommage
    (``test_<hasard>``) ne sont jamais touchés ici : le runbook « Tests du serveur : quoi
    lancer, et quand » (docflow ossie-studio, Documentation) dit comment les supprimer à
    la main.
    """
    conn = await asyncpg.connect(ADMIN_DSN)
    try:
        names = [
            r["datname"]
            for r in await conn.fetch(
                "SELECT datname FROM pg_database WHERE datname LIKE $1", PREFIX + "%"
            )
        ]
    finally:
        await conn.close()
    dropped = []
    for name in names:
        match = _OWNED.match(name)
        if match is None or match.group(1) != _HOST:
            continue
        pid = int(match.group(2))
        if pid == os.getpid() or _process_alive(pid):
            continue
        await drop_database(name)
        dropped.append(name)
    return dropped


async def migrate_database(name: str) -> None:
    """Joue toutes les migrations sur `name`, avec le code même de l'application."""
    pool = await create_pool(dsn_of(name))
    try:
        await migrate_module.run_migrations(pool)
    finally:
        await pool.close()


async def ensure_template() -> tuple[str, bool]:
    """Rend (nom du modèle, construit maintenant ?) ; le construit s'il n'existe pas.

    Construction sous un nom à soi, puis renommage : un autre lancement qui construit le
    même modèle en même temps ne voit jamais un modèle à moitié migré. Si le renommage
    trouve le nom déjà pris, l'autre a gagné : on jette notre construction.
    """
    final = template_name()
    conn = await asyncpg.connect(ADMIN_DSN)
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", final)
    finally:
        await conn.close()
    if exists:
        return final, False
    building = _owned_name("b")
    await _admin_execute(f'CREATE DATABASE "{building}"')
    try:
        await migrate_database(building)
        await _admin_execute(f'ALTER DATABASE "{building}" ALLOW_CONNECTIONS false')
        await _admin_execute(f'ALTER DATABASE "{building}" RENAME TO "{final}"')
    except asyncpg.DuplicateDatabaseError:
        await drop_database(building)
        return final, False
    except BaseException:
        await drop_database(building)
        raise
    return final, True


# Empreinte du schéma : tout objet créé après la base (oid >= 16384, premier oid
# « utilisateur » de PostgreSQL), avec ce qui change quand un test le modifie. Les
# statistiques (reltuples, relpages) et le fichier physique (relfilenode, changé par un
# TRUNCATE) sont exclus : ils changent sans que le schéma change.
_FINGERPRINT_SQL = """
SELECT md5(coalesce(string_agg(x, E'\\n' ORDER BY x), '')) FROM (
  SELECT concat_ws('|', 'n', oid, nspname, nspacl) FROM pg_namespace WHERE oid >= 16384
  UNION ALL SELECT concat_ws('|', 'c', oid, relname, relkind, relnamespace, relpersistence,
                             relrowsecurity, relacl, reloptions)
    FROM pg_class WHERE oid >= 16384
  UNION ALL SELECT concat_ws('|', 'a', attrelid, attnum, attname, atttypid, atttypmod,
                             attnotnull, attisdropped, atthasdef, attidentity, attgenerated)
    FROM pg_attribute WHERE attrelid >= 16384 AND attnum > 0
  UNION ALL SELECT concat_ws('|', 'd', oid, adrelid, adnum, md5(adbin::text))
    FROM pg_attrdef WHERE oid >= 16384
  UNION ALL SELECT concat_ws('|', 'k', oid, conname, convalidated,
                             md5(pg_get_constraintdef(oid)))
    FROM pg_constraint WHERE oid >= 16384
  UNION ALL SELECT concat_ws('|', 'i', indexrelid, indisvalid, indisready)
    FROM pg_index WHERE indexrelid >= 16384
  UNION ALL SELECT concat_ws('|', 't', oid, tgname, tgenabled) FROM pg_trigger WHERE oid >= 16384
  UNION ALL SELECT concat_ws('|', 'p', oid, proname, md5(prosrc), proconfig)
    FROM pg_proc WHERE oid >= 16384
  UNION ALL SELECT concat_ws('|', 'y', oid, typname) FROM pg_type WHERE oid >= 16384
  UNION ALL SELECT concat_ws('|', 'e', oid, enumlabel, enumsortorder) FROM pg_enum
    WHERE oid >= 16384
  UNION ALL SELECT concat_ws('|', 'r', oid, md5(ev_action::text)) FROM pg_rewrite
    WHERE oid >= 16384
  UNION ALL SELECT concat_ws('|', 'x', oid, extname, extversion) FROM pg_extension
    WHERE oid >= 16384
  UNION ALL SELECT concat_ws('|', 'v', oid, polname) FROM pg_policy
  UNION ALL SELECT concat_ws('|', 'u', oid, evtname, evtenabled) FROM pg_event_trigger
  UNION ALL SELECT concat_ws('|', 'o', oid) FROM pg_largeobject_metadata
  UNION ALL SELECT concat_ws('|', 's', setrole, setconfig) FROM pg_db_role_setting
    WHERE setdatabase = (SELECT oid FROM pg_database WHERE datname = current_database())
  UNION ALL SELECT concat_ws('|', 'q', gid) FROM pg_prepared_xacts
    WHERE database = current_database()
) s(x)
"""

_TABLES_SQL = """
SELECT format('%I.%I', n.nspname, c.relname) AS qualified, n.nspname, c.relname
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p') AND c.oid >= 16384
  AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
ORDER BY 1
"""

_SEQUENCES_SQL = """
SELECT format('%I.%I', schemaname, sequencename) AS qualified,
       coalesce(last_value, start_value) AS value, last_value IS NOT NULL AS called
FROM pg_sequences ORDER BY 1
"""


@dataclass(frozen=True)
class _MigratedState:
    """Ce qu'est une base qui vient d'être migrée, relevé une fois sur une copie neuve."""

    fingerprint: str
    tables: tuple[str, ...]
    # Lignes posées par les migrations : (schéma, table, contenu au format COPY binaire).
    seed: tuple[tuple[str, str, bytes], ...]
    sequences: tuple[tuple[str, int, bool], ...]


class _SchemaChangedError(Exception):
    """Le schéma de la base de travail n'est plus celui du modèle."""


class WorkingDatabase:
    """La base de travail d'un lancement : copiée une fois du modèle, vidée avant chaque test.

    Pourquoi pas une copie par test : sur la machine de test chargée, créer puis supprimer
    une base coûte plus d'une seconde par test (la suppression attend un point de contrôle
    de tout PostgreSQL), quand vider les tables en coûte quelques dizaines de millisecondes
    (mesures dans la « Réalisation » du ticket 1d21cf28).

    Avant de donner la base à un test, si un test l'a eue avant lui :
    1. les connexions restantes sont coupées (transaction ou verrou laissés ouverts) ;
    2. l'empreinte du schéma est comparée à celle du modèle : si un test a supprimé une
       table, modifié une colonne, laissé une transaction préparée…, la base est jetée et
       recopiée du modèle (``rebuilt`` les compte) ;
    3. sinon toutes les tables sont vidées, les lignes posées par les migrations remises
       telles quelles et les compteurs d'identifiants remis à leur valeur de départ, dans
       une transaction, déclencheurs coupés (``session_replication_role = replica``) : le
       journal d'audit refuse les suppressions, et l'ordre des clés étrangères n'importe plus.
    Tout échec pendant ce vidage mène aussi à la recopie : jamais de base douteuse.

    Une instance par lancement (par lanceur au ticket 131ead21 : chacun la sienne).
    """

    def __init__(self, template: str) -> None:
        self.template = template
        self.name = ""
        self._state: _MigratedState | None = None
        self._dirty = False
        self.resets = 0
        self.rebuilt = 0
        # Qui avait la base avant chaque recopie, et pourquoi : affiché en fin de lancement.
        self.rebuilt_after: list[str] = []
        self._holder = ""
        # Toutes les bases de travail de ce lancement (une, plus une par recopie) : gardées
        # après close() pour le résultat, qui montre qu'aucun lanceur n'a celle d'un autre.
        self.copies: list[str] = []

    async def _copy(self) -> None:
        self.name = await create_database(self.template)
        self.copies.append(self.name)
        if self._state is None:
            self._state = await _read_state(self.name)

    async def acquire(self, holder: str = "") -> str:
        """Rend le DSN d'une base dans l'état exact d'une base qui vient d'être migrée.

        `holder` : le nom du test qui la reçoit, pour dire lequel a abîmé le schéma.
        """
        if not self.name:
            await self._copy()
        elif self._dirty:
            try:
                await self._reset()
                self.resets += 1
            except Exception as error:
                await drop_database(self.name)
                await self._copy()
                self.rebuilt += 1
                reason = "schéma modifié" if isinstance(error, _SchemaChangedError) else repr(error)
                self.rebuilt_after.append(f"{self._holder} ({reason})")
        self._dirty = True
        self._holder = holder
        return dsn_of(self.name)

    async def _reset(self) -> None:
        state = self._state
        assert state is not None
        await _terminate_sessions(self.name)
        conn = await asyncpg.connect(dsn_of(self.name))
        try:
            if await conn.fetchval(_FINGERPRINT_SQL) != state.fingerprint:
                raise _SchemaChangedError
            async with conn.transaction():
                await conn.execute("SET LOCAL session_replication_role = replica")
                # Noms relevés dans le catalogue, entre guillemets (format %I).
                await conn.execute("".join(f"DELETE FROM {t};" for t in state.tables))  # noqa: S608
                for schema, table, data in state.seed:
                    await conn.copy_to_table(
                        table, schema_name=schema, source=io.BytesIO(data), format="binary"
                    )
                for seq, value, called in state.sequences:
                    await conn.execute("SELECT setval($1::regclass, $2, $3)", seq, value, called)
        finally:
            await conn.close()

    async def close(self) -> None:
        if self.name:
            await drop_database(self.name)
            self.name = ""


async def _terminate_sessions(name: str) -> None:
    conn = await asyncpg.connect(ADMIN_DSN)
    try:
        # Attend jusqu'à 5 s la fin de chaque session coupée : ses verrous sont alors levés.
        await conn.execute(
            "SELECT pg_terminate_backend(pid, 5000) FROM pg_stat_activity "
            "WHERE datname = $1 AND pid <> pg_backend_pid()",
            name,
        )
    finally:
        await conn.close()


async def _read_state(name: str) -> _MigratedState:
    conn = await asyncpg.connect(dsn_of(name))
    try:
        fingerprint = await conn.fetchval(_FINGERPRINT_SQL)
        tables = await conn.fetch(_TABLES_SQL)
        seed = []
        for row in tables:
            # Noms tirés du catalogue, déjà entre guillemets (format %I) : pas d'entrée extérieure.
            query = f"SELECT EXISTS (SELECT 1 FROM {row['qualified']})"  # noqa: S608
            if await conn.fetchval(query):
                out = io.BytesIO()
                await conn.copy_from_table(
                    row["relname"], schema_name=row["nspname"], output=out, format="binary"
                )
                seed.append((row["nspname"], row["relname"], out.getvalue()))
        sequences = await conn.fetch(_SEQUENCES_SQL)
    finally:
        await conn.close()
    return _MigratedState(
        fingerprint=fingerprint,
        tables=tuple(r["qualified"] for r in tables),
        seed=tuple(seed),
        sequences=tuple((r["qualified"], r["value"], r["called"]) for r in sequences),
    )


async def snapshot(name: str, volatile: dict[str, tuple[str, ...]] | None = None) -> dict[str, Any]:
    """État d'une base : schéma, lignes de chaque table et compteurs d'identifiants.

    `volatile` : colonnes ignorées par table (une date d'application, par exemple).

    Sert à prouver qu'une base donnée à un test est dans l'état exact d'une base qui
    vient d'être migrée (critère 3 du ticket 1d21cf28).
    """
    conn = await asyncpg.connect(dsn_of(name))
    try:
        columns = await conn.fetch(
            "SELECT table_name, column_name, data_type, column_default, is_nullable "
            "FROM information_schema.columns WHERE table_schema = 'public' "
            "ORDER BY table_name, column_name"
        )
        constraints = await conn.fetch(
            "SELECT conrelid::regclass::text AS tbl, conname, pg_get_constraintdef(oid) AS def "
            "FROM pg_constraint WHERE connamespace = 'public'::regnamespace "
            "ORDER BY 1, 2"
        )
        indexes = await conn.fetch(
            "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1"
        )
        routines = await conn.fetch(
            "SELECT p.proname, pg_get_functiondef(p.oid) AS def FROM pg_proc p "
            "WHERE p.pronamespace = 'public'::regnamespace AND p.prokind = 'f' ORDER BY 1, 2"
        )
        triggers = await conn.fetch(
            "SELECT tgrelid::regclass::text AS tbl, tgname FROM pg_trigger "
            "WHERE NOT tgisinternal ORDER BY 1, 2"
        )
        sequences = {}
        for r in await conn.fetch(
            "SELECT schemaname, sequencename FROM pg_sequences WHERE schemaname = 'public'"
        ):
            seq = f'"{r["sequencename"]}"'
            # Noms tirés du catalogue de la base, entre guillemets : pas d'entrée extérieure.
            row = await conn.fetchrow(f"SELECT last_value, is_called FROM {seq}")  # noqa: S608
            sequences[r["sequencename"]] = (row["last_value"], row["is_called"])
        tables = [
            r["tablename"]
            for r in await conn.fetch(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"
            )
        ]
        rows = {}
        for table in tables:
            # Tri par la représentation texte de la ligne : ordre stable sans connaître la clé.
            ignored = list((volatile or {}).get(table, ()))
            rows[table] = [
                r["line"]
                for r in await conn.fetch(
                    f'SELECT (to_jsonb(t) - $1::text[])::text AS line FROM "{table}" t '  # noqa: S608
                    "ORDER BY 1",
                    ignored,
                )
            ]
    finally:
        await conn.close()
    return {
        "columns": [tuple(r) for r in columns],
        "constraints": [tuple(r) for r in constraints],
        "indexes": [tuple(r) for r in indexes],
        "routines": [tuple(r) for r in routines],
        "triggers": [tuple(r) for r in triggers],
        "sequences": sequences,
        "rows": rows,
    }
