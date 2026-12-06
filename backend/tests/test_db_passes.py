"""Mécanisme des bases de test et des deux passes (ticket 1d21cf28).

Les tests de passes lancent un pytest à part, dans un dossier temporaire, avec le seul
plugin des passes et les fixtures de ``tests/conftest.py`` : c'est la seule façon de voir
ce qu'un lancement entier affiche et rend. Chacun coûte quelques secondes.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import asyncpg

from tests.databases import (
    _HOST,
    ADMIN_DSN,
    PREFIX,
    WorkingDatabase,
    create_database,
    drop_database,
    drop_leftovers,
    migrate_database,
    snapshot,
)
from tests.passes_plugin import RESULT_FILE

BACKEND = Path(__file__).resolve().parent.parent

_INI = """\
[pytest]
asyncio_mode = auto
asyncio_default_fixture_loop_scope = function
addopts = -p tests.passes_plugin -p tests.parallel_plugin
"""


def _run(tmp_path: Path, source: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Lance pytest sur `source` (un fichier de tests) dans un dossier à part."""
    (tmp_path / "pytest.ini").write_text(_INI, encoding="utf-8")
    # Les fixtures (base, application, client) sont celles de la vraie suite.
    (tmp_path / "conftest.py").write_text('pytest_plugins = ["tests.conftest"]\n', "utf-8")
    (tmp_path / "test_interne.py").write_text(textwrap.dedent(source), encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(BACKEND), "MARK_DIR": str(tmp_path)}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rA", *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
    )


def _summary(out: str) -> str:
    # Ce qui suit l'en-tête « Deux passes : résultat ».
    return out.split("Deux passes : résultat", 1)[-1]


def test_deux_tests_qui_creent_le_premier_admin_reussissent_a_la_premiere_passe(
    tmp_path: Path,
) -> None:
    # Critères 4 et 9 : données vidées entre deux tests ; sans échec, pas de 2e passe.
    run = _run(
        tmp_path,
        """
        from tests.conftest import bootstrap_admin

        async def test_premier_admin_un(client):
            await bootstrap_admin(client)

        async def test_premier_admin_deux(client):
            await bootstrap_admin(client)
        """,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "2 passed" in run.stdout
    assert "MIS DE CÔTÉ" not in run.stdout and "mis de côté" not in run.stdout
    assert "Deuxième passe non lancée" in run.stdout
    assert "Réussis à la première passe : 2" in run.stdout
    result = (tmp_path / RESULT_FILE).read_text(encoding="utf-8")
    assert "test_interne.py::test_premier_admin_un" in result
    assert "test_interne.py::test_premier_admin_deux" in result


def test_un_test_sans_base_ne_construit_ni_ne_copie_de_base(tmp_path: Path) -> None:
    # Critère 14.
    run = _run(
        tmp_path,
        """
        def test_sans_base():
            assert 1 + 1 == 2
        """,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "Base modèle" not in run.stdout


def test_un_test_qui_abime_sa_base_ne_gene_pas_le_suivant(tmp_path: Path) -> None:
    # Critère 6 : table supprimée, schéma modifié, transaction et verrou laissés ouverts.
    run = _run(
        tmp_path,
        """
        import asyncpg
        from tests.conftest import bootstrap_admin

        LAISSEES = []

        async def test_abime(test_database):
            conn = await asyncpg.connect(test_database)
            await conn.execute("DROP TABLE users CASCADE")
            await conn.execute("ALTER TABLE schema_migrations ADD COLUMN abime int")
            tr = conn.transaction()
            await tr.start()
            await conn.execute("LOCK TABLE schema_migrations IN ACCESS EXCLUSIVE MODE")
            LAISSEES.append(conn)  # ni commit ni fermeture

        async def test_suivant(client):
            await bootstrap_admin(client)
        """,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "2 passed" in run.stdout
    assert "Deuxième passe non lancée" in run.stdout


_EMPTY_DB_TEST = """
import asyncpg

async def test_base_vide_au_depart(test_database):
    conn = await asyncpg.connect(test_database)
    try:
        n = await conn.fetchval(
            "SELECT count(*) FROM pg_tables WHERE tablename = 'schema_migrations'"
        )
    finally:
        await conn.close()
    assert n == 0, "base déjà migrée"
"""


def test_un_test_rattrape_a_la_deuxieme_passe_est_nomme(tmp_path: Path) -> None:
    # Critère 7, et la deuxième passe donne bien une base neuve (vide, non migrée).
    run = _run(tmp_path, _EMPTY_DB_TEST)
    assert run.returncode == 0, run.stdout + run.stderr
    summary = _summary(run.stdout)
    assert "Réussis seulement à la deuxième passe (1)" in summary
    assert "test_interne.py::test_base_vide_au_depart" in summary
    assert "base déjà migrée" in summary  # l'erreur de la 1re passe, en une ligne
    result = (tmp_path / RESULT_FILE).read_text(encoding="utf-8")
    rescued = result.split("## Réussis seulement à la deuxième passe (1)", 1)[1]
    assert rescued.split("##", 1)[0].strip() == "test_interne.py::test_base_vide_au_depart"


def test_option_base_neuve_redonne_l_ancien_comportement(tmp_path: Path) -> None:
    # Critère 11 : base neuve pour chaque test, une seule passe.
    run = _run(tmp_path, _EMPTY_DB_TEST, "--base-neuve")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "1 passed" in run.stdout
    assert "--base-neuve : base neuve pour chaque test" in run.stdout
    assert "Deuxième passe :" not in run.stdout


def test_un_echec_aux_deux_passes_fait_echouer_le_lancement(tmp_path: Path) -> None:
    # Critère 8 : erreur affichée = celle de la 2e passe ; celle de la 1re est consultable.
    run = _run(
        tmp_path,
        """
        import os
        import pathlib

        COMPTE = pathlib.Path(os.environ["MARK_DIR"]) / "compte"

        def test_toujours_faux():
            n = int(COMPTE.read_text()) + 1 if COMPTE.exists() else 1
            COMPTE.write_text(str(n))
            assert False, f"echec numero {n}"
        """,
    )
    assert run.returncode == 1, run.stdout + run.stderr
    assert "echec numero 2" in run.stdout
    assert "echec numero 1" not in run.stdout
    assert "Échoués aux deux passes (1)" in run.stdout
    assert "1 failed" in run.stdout
    result = (tmp_path / RESULT_FILE).read_text(encoding="utf-8")
    assert "echec numero 1" in result


async def _write_everywhere(dsn: str) -> asyncpg.Connection:
    """Ce que ferait un test : écrire, consommer des identifiants, retoucher les lignes
    des migrations, écrire au journal d'audit (qui refuse les suppressions), puis laisser
    une transaction ouverte avec un verrou. Rend la connexion laissée ouverte."""
    conn = await asyncpg.connect(dsn)
    await conn.execute(
        "INSERT INTO users (email, password_hash, role) VALUES ('x@example.org', 'h', 'admin')"
    )
    await conn.execute("UPDATE profiles SET name = name || ' abîmé'")
    await conn.execute("DELETE FROM agent_profiles")
    await conn.execute(
        "INSERT INTO audit_log (actor_label, action, object_type, object_id) "
        "VALUES ('test', 'created', 'user', 'x')"
    )
    for (seq,) in await conn.fetch(
        "SELECT format('%I.%I', schemaname, sequencename) FROM pg_sequences"
    ):
        await conn.execute("SELECT nextval($1::regclass)", seq)
    tr = conn.transaction()
    await tr.start()
    await conn.execute("LOCK TABLE users IN ACCESS EXCLUSIVE MODE")
    return conn


async def _assert_like_freshly_migrated(name: str) -> None:
    fresh = await create_database(None)
    try:
        await migrate_database(fresh)
        # Seules diffèrent, par nature, les valeurs tirées au hasard ou à l'heure par
        # PostgreSQL (gen_random_uuid(), now()) : deux bases neuves diffèrent pareil.
        # Les colonnes concernées sont repérées par leur valeur par défaut.
        schema = await snapshot(fresh)
        volatile: dict[str, tuple[str, ...]] = {}
        for table, column, _type, default, _null in schema["columns"]:
            if default and any(f in default for f in ("gen_random_uuid()", "now()", "clock_")):
                volatile[table] = (*volatile.get(table, ()), column)
        assert volatile["schema_migrations"] == ("applied_at",)
        expected = await snapshot(fresh, volatile)
        assert expected["rows"]["profiles"] and expected["rows"]["agent_profiles"]
        assert await snapshot(name, volatile) == expected
    finally:
        await drop_database(fresh)


async def test_base_videe_identique_a_une_base_qui_vient_d_etre_migree(
    migrated_template: str,
) -> None:
    # Critère 3 : après le vidage, mêmes tables, mêmes lignes des migrations, compteurs
    # d'identifiants remis à leur valeur de départ ; critère 6 pour la transaction et le
    # verrou laissés ouverts (sessions coupées avant le vidage).
    working = WorkingDatabase(migrated_template)
    try:
        left_open = await _write_everywhere(await working.acquire())
        await working.acquire()
        assert (working.resets, working.rebuilt) == (1, 0)
        await _assert_like_freshly_migrated(working.name)
    finally:
        await working.close()
    left_open.terminate()  # déjà coupée côté serveur : on libère l'objet local


async def test_base_au_schema_abime_recopiee_du_modele(migrated_template: str) -> None:
    # Critère 6 : table supprimée et colonne ajoutée, que le vidage ne répare pas.
    working = WorkingDatabase(migrated_template)
    try:
        conn = await asyncpg.connect(await working.acquire())
        try:
            await conn.execute("DROP TABLE audit_log CASCADE")
            await conn.execute("ALTER TABLE users ADD COLUMN abime int")
        finally:
            await conn.close()
        await working.acquire()
        assert (working.resets, working.rebuilt) == (0, 1)
        await _assert_like_freshly_migrated(working.name)
    finally:
        await working.close()


def _dead_pid() -> int:
    for pid in range(4_000_000, 3_000_000, -1):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return pid
        except PermissionError:
            continue
    raise AssertionError("aucun numéro de processus libre trouvé")


async def _exists(name: str) -> bool:
    conn = await asyncpg.connect(ADMIN_DSN)
    try:
        return bool(await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name))
    finally:
        await conn.close()


async def test_bases_d_un_lancement_interrompu_supprimees_les_autres_gardees() -> None:
    # Critère 12 : un processus mort de cette machine laisse ses bases ; on les supprime.
    # Celles d'un processus vivant (le 1 existe toujours) ne sont jamais touchées.
    dead = f"{PREFIX}{_HOST}_{_dead_pid()}_feedc0ffee00"
    alive = f"{PREFIX}{_HOST}_1_feedc0ffee01"
    other_host = f"{PREFIX}00000000_{_dead_pid()}_feedc0ffee02"
    conn = await asyncpg.connect(ADMIN_DSN)
    try:
        for name in (dead, alive, other_host):
            await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()
    try:
        dropped = await drop_leftovers()
        assert dead in dropped
        assert not await _exists(dead)
        assert await _exists(alive)
        assert await _exists(other_host)
    finally:
        for name in (dead, alive, other_host):
            await drop_database(name)


# --- Passage en parallèle (ticket 131ead21) ---------------------------------------

_PER_WORKER_TESTS = """
import os
import pathlib

import asyncpg
import pytest

from tests.conftest import bootstrap_admin


@pytest.mark.parametrize("n", range(8))
async def test_note_sa_base(n, client, test_database):
    # Chaque test crée le premier administrateur : il ne réussit que sur une base vide,
    # donc seulement si aucun autre test n'y écrit en même temps.
    await bootstrap_admin(client)
    conn = await asyncpg.connect(test_database)
    try:
        name = await conn.fetchval("SELECT current_database()")
    finally:
        await conn.close()
    worker = os.environ["PYTEST_XDIST_WORKER"]
    marks = pathlib.Path(os.environ["MARK_DIR"]) / "bases"
    with marks.open("a", encoding="utf-8") as out:
        out.write(f"{worker} {name}\\n")
"""


def test_en_parallele_chaque_lanceur_a_sa_propre_base(tmp_path: Path) -> None:
    # Critère 3 : deux lanceurs n'écrivent jamais dans la même base.
    run = _run(tmp_path, _PER_WORKER_TESTS, "-n", "2", "--dist", "load")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "8 passed" in run.stdout
    assert "Deuxième passe non lancée" in run.stdout
    by_worker: dict[str, set[str]] = {}
    for line in (tmp_path / "bases").read_text(encoding="utf-8").splitlines():
        worker, name = line.split()
        by_worker.setdefault(worker, set()).add(name)
    assert sorted(by_worker) == ["gw0", "gw1"], by_worker
    # Une base de travail par lanceur, gardée tout le lancement, jamais celle de l'autre.
    assert all(len(names) == 1 for names in by_worker.values()), by_worker
    assert by_worker["gw0"].isdisjoint(by_worker["gw1"]), by_worker
    summary = _summary(run.stdout)
    assert "2 lanceurs, une base de travail chacun" in summary
    for names in by_worker.values():
        assert next(iter(names)) in summary


_RESCUED_IN_PARALLEL = (
    _EMPTY_DB_TEST
    + """
import os
import pathlib

def test_fait_tomber_son_lanceur():
    marque = pathlib.Path(os.environ["MARK_DIR"]) / "deja-tombe"
    if not marque.exists():
        marque.write_text("1")
        os._exit(1)  # le lanceur meurt en plein test

def test_sans_base():
    assert True
"""
)


def test_en_parallele_la_deuxieme_passe_est_faite_par_le_chef_d_orchestre(
    tmp_path: Path,
) -> None:
    # Critère 7 en parallèle : les tests tombés dans un lanceur (échec, ou lanceur mort)
    # sont rejoués après les lanceurs, avec une base neuve, et nommés dans le résultat.
    run = _run(tmp_path, _RESCUED_IN_PARALLEL, "-n", "2")
    assert run.returncode == 0, run.stdout + run.stderr
    summary = _summary(run.stdout)
    assert "Réussis seulement à la deuxième passe (2)" in summary
    assert "test_interne.py::test_base_vide_au_depart" in summary
    assert "test_interne.py::test_fait_tomber_son_lanceur" in summary
    assert "base déjà migrée" in summary  # l'erreur de la 1re passe, en une ligne
    assert "Réussis à la première passe : 1" in summary
    result = (tmp_path / RESULT_FILE).read_text(encoding="utf-8")
    rescued = result.split("## Réussis seulement à la deuxième passe (2)", 1)[1]
    assert sorted(rescued.split("##", 1)[0].split()) == [
        "test_interne.py::test_base_vide_au_depart",
        "test_interne.py::test_fait_tomber_son_lanceur",
    ]
