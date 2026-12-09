"""Évaluation des expressions JSLT dans des processus séparés qu'on peut tuer (décision de
Gael, ticket f285aac7) : délai, mémoire, remplacement, environnement, et les appelants
(conditions d'affichage, champs calculés, imports) qui rendent le refus habituel.

Tailles petites exprès (24 lettres au plus) : un motif qui échapperait au processus
séparé durerait deux secondes, jamais des heures, sur une machine partagée."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from ossie_studio import jslt_sandbox, property_conditions
from ossie_studio.cartographie import computed
from ossie_studio.cartographie.computed import Computed, apply_computed
from ossie_studio.cartographie.model import CartoObject
from ossie_studio.cartographie.space import Cartographie
from ossie_studio.imports import engine
from ossie_studio.imports.declaration import ImportDeclaration
from ossie_studio.imports.engine import read_example, transform
from ossie_studio.jslt_sandbox import SandboxError, SandboxPool
from tests.test_imports_common import FakeTarget

# Retour arrière exponentiel : environ 2 s pour 24 lettres dans le processus du serveur.
SLOW = 'regexismatch($.s, "(a+)+$")'
SLOW_TEXT = "a" * 24 + "!"
# 300 millions de caractères : au-delà de la mémoire d'un processus réduit à 256 Mo.
HUGE = 'stringlength(repeat("a", 300000000))'
SMALL_MEMORY = 256 * 1024 * 1024


@pytest.fixture
def small_pool(monkeypatch: pytest.MonkeyPatch) -> Iterator[SandboxPool]:
    """Le pool du serveur remplacé par un pool d'un processus à 256 Mo (arrêté après)."""
    pool = SandboxPool(size=1, memory_bytes=SMALL_MEMORY)
    monkeypatch.setattr(jslt_sandbox, "_POOL", pool)
    # Démarré avant la mesure : le démarrage d'un processus (import du moteur, environ une
    # seconde) n'est pas le délai qu'on mesure.
    pool.run("computed", ([],), 30.0)
    yield pool
    pool.close()


def _computed_job(template: str, context: dict[str, object]) -> tuple[object, ...]:
    return ([([("p", template)], context)],)


def test_appel_ordinaire_rend_le_resultat(small_pool: SandboxPool) -> None:
    rows = [{"statut": "x"}, {"statut": "y"}]
    got = small_pool.run("conditions", ({"p": '$.statut == "x"'}, rows, 2.0), 3.0)
    assert got == [([], {}), (["p"], {})]


def test_calcul_trop_long_tue_refus_nomme_puis_remplace(small_pool: SandboxPool) -> None:
    started = time.monotonic()
    with pytest.raises(SandboxError, match=r"délai de calcul dépassé \(0.3 s\)"):
        small_pool.run("computed", _computed_job(SLOW, {"s": SLOW_TEXT}), 0.3)
    assert time.monotonic() - started < 1.5
    # Le processus tué est remplacé : l'appel suivant répond.
    assert small_pool.run("computed", _computed_job("1 + 1", {}), 5.0) == [[("p", True, 2)]]


def test_memoire_bornee_refus_nomme_puis_remplace(small_pool: SandboxPool) -> None:
    with pytest.raises(SandboxError, match="mémoire dépassée"):
        small_pool.run("computed", _computed_job(HUGE, {}), 10.0)
    assert small_pool.run("computed", _computed_job('"ok"', {}), 5.0) == [[("p", True, "ok")]]


def test_processus_sans_les_secrets_du_serveur(
    small_pool: SandboxPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Règle de sécurité : le processus qui évalue les expressions des personnes ne reçoit
    pas l'environnement du serveur (URL de la base, clés)."""
    monkeypatch.setenv("OSSIE_SECRET_DE_TEST", "ne-doit-pas-passer")
    small_pool.run("computed", _computed_job("1", {}), 5.0)
    [worker] = small_pool._workers
    environ = Path(f"/proc/{worker._process.pid}/environ").read_bytes()
    assert b"OSSIE_SECRET_DE_TEST" not in environ
    assert b"ne-doit-pas-passer" not in environ


def test_tous_les_processus_occupes_refus_nomme(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = SandboxPool(size=1)
    try:
        pool.run("computed", _computed_job("1", {}), 5.0)  # prêt
        monkeypatch.setattr(pool, "_wait", 0.2)
        refusals: list[str] = []

        def occupy() -> None:
            try:
                pool.run("computed", _computed_job(SLOW, {"s": SLOW_TEXT}), 1.0)
            except SandboxError as exc:
                refusals.append(exc.message)

        busy = threading.Thread(target=occupy)
        busy.start()
        time.sleep(0.05)
        with pytest.raises(SandboxError, match="indisponible"):
            pool.run("computed", _computed_job("1", {}), 5.0)
        busy.join()
        assert refusals == ["délai de calcul dépassé (1 s)"]
    finally:
        pool.close()


def test_travail_hors_liste_refuse(small_pool: SandboxPool) -> None:
    with pytest.raises(LookupError):
        small_pool.run("os.system", ("true",), 1.0)


def test_demarrage_rate_place_rendue_puis_reprise(monkeypatch: pytest.MonkeyPatch) -> None:
    """Un processus qui ne démarre pas (Popen en échec) ne bloque pas le pool pour
    toujours : refus nommé, puis l'appel suivant en démarre un autre."""
    real = jslt_sandbox._Worker
    failures = iter([OSError("plus de processus")])

    def flaky(memory: int) -> object:
        for exc in failures:
            raise exc
        return real(memory)

    monkeypatch.setattr(jslt_sandbox, "_Worker", flaky)
    pool = SandboxPool(size=1, wait_seconds=0.5)
    try:
        with pytest.raises(SandboxError, match="indisponible"):
            pool.run("computed", _computed_job("1", {}), 5.0)
        monkeypatch.setattr(pool, "_wait", 30.0)
        assert pool.run("computed", _computed_job("1", {}), 5.0) == [[("p", True, 1)]]
    finally:
        pool.close()


# --- Les appelants ------------------------------------------------------------------------


def test_champ_calcule_trop_long_refus_computed_failed(
    small_pool: SandboxPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Champs calculés : le dépassement est le refus habituel (`computed_failed`), qui
    nomme la propriété, en moins de deux secondes."""
    monkeypatch.setattr(computed, "COMPUTED_SECONDS", 0.3, raising=False)
    obj = CartoObject("A1", "app", "Boutique", properties={"s": SLOW_TEXT})
    started = time.monotonic()
    _obj, problems = apply_computed(
        Cartographie(),
        obj,
        [Computed("p", f"{SLOW.replace('$.s', '$.proprietes.s')}")],
        create=True,
        path="cartographie/objets/app/a1.yaml",
    )
    assert time.monotonic() - started < 1.5
    assert [(p.code, p.field) for p in problems] == [("computed_failed", "p")]
    assert "délai de calcul dépassé" in problems[0].detail


def test_champ_calcule_memoire_refus_computed_failed(small_pool: SandboxPool) -> None:
    obj = CartoObject("A1", "app", "Boutique")
    _obj, problems = apply_computed(
        Cartographie(), obj, [Computed("p", HUGE)], create=True, path="x.yaml"
    )
    assert [(p.code, p.detail) for p in problems] == [("computed_failed", "mémoire dépassée")]


def test_champ_calcule_ordinaire_inchange(small_pool: SandboxPool) -> None:
    obj = CartoObject("A1", "app", "Boutique")
    rules = [Computed("libelle", '$.nom + " (" + $.cle + ")"'), Computed("x", "$.nom +")]
    out, problems = apply_computed(Cartographie(), obj, rules, create=True, path="x.yaml")
    assert out.properties["libelle"] == "Boutique (A1)"
    assert [(p.code, p.field) for p in problems] == [("computed_failed", "x")]


def test_import_trop_long_lignes_en_erreur_nommee(
    small_pool: SandboxPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Imports : le dépassement met les lignes en erreur `template_evaluation`, l'import
    n'écrit rien ; il ne fige plus le serveur."""
    monkeypatch.setattr(engine, "IMPORT_CHUNK_SECONDS", 0.3, raising=False)
    decl = ImportDeclaration("poids", "Poids", "csv", separator=";")
    template = '{"code": $.code, "poids": 1, "x": regexismatch($.s, "(a+)+$")}'
    example = read_example(decl, f"code;s\nA;{SLOW_TEXT}\nB;b\n".encode())
    started = time.monotonic()
    done = transform(FakeTarget(), template, example)
    assert time.monotonic() - started < 1.5
    assert [e["code"] for e in done.errors] == ["template_evaluation"] * 2
    assert "délai de calcul dépassé" in done.errors[0]["message"]
    assert not done.writable


def test_import_ordinaire_inchange(small_pool: SandboxPool) -> None:
    decl = ImportDeclaration("poids", "Poids", "csv", separator=";")
    template = '{"code": $.code, "poids": $.poids#integer}'
    done = transform(FakeTarget(), template, read_example(decl, b"code;poids\nA;1\nB;x\n"))
    assert done.produced == [{"code": "A", "poids": 1}]
    assert [(e["code"], e["path"]) for e in done.errors] == [("template_conversion", "$.poids")]


def test_conditions_d_une_liste_un_seul_appel(small_pool: SandboxPool) -> None:
    settings = {"fin": {"condition": '$.statut == "obsolete"'}, "autre": {"label": "x"}}
    rows = [{"statut": "actif"}, {"statut": "obsolete"}]
    assert property_conditions.conditions_payloads(settings, rows) == [
        {"cachees": ["fin"], "erreurs": {}},
        {"cachees": [], "erreurs": {}},
    ]
    # Sans condition, aucun processus n'est sollicité.
    assert (
        property_conditions.conditions_payloads({"autre": {"label": "x"}}, rows)
        == [{"cachees": [], "erreurs": {}}] * 2
    )


def test_delai_d_une_liste_selon_sa_taille(monkeypatch: pytest.MonkeyPatch) -> None:
    """Une longue liste légitime (30 000 valeurs) a le temps d'être évaluée : le délai du
    lot croît avec le nombre de conditions à évaluer ; une fiche garde 2 s."""
    asked: list[float] = []

    def capture(_name: str, args: tuple[object, ...], _seconds: float) -> object:
        asked.append(float(args[2]))  # type: ignore[arg-type]
        return [([], {})] * len(args[1])  # type: ignore[arg-type]

    monkeypatch.setattr(jslt_sandbox, "run", capture)
    settings = {"a": {"condition": "true"}, "b": {"condition": "true"}}
    property_conditions.conditions_payloads(settings, [{}] * 30_000)
    property_conditions.conditions_payload(settings, {})
    assert asked == [pytest.approx(32.0), 2.0]


def test_essai_d_une_expression_vide_rend_l_erreur_du_moteur(small_pool: SandboxPool) -> None:
    """« Tester sur » une expression vide : l'erreur de compilation, comme avant, jamais
    « affichée » (une condition vide d'un schéma, elle, n'est pas une condition)."""
    for source in ("", "   "):
        shown, error = property_conditions.try_condition(source, {})
        assert shown is None and error is not None and "ligne 1" in error
    assert property_conditions.try_condition('$.s == "x"', {"s": "x"}) == (True, None)


def test_conditions_refus_du_processus_rendu_par_condition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un dépassement (délai, mémoire) met chaque condition en erreur avec son message :
    la propriété reste affichée, jamais une erreur serveur."""

    def refused(*_args: object) -> object:
        raise SandboxError("délai de calcul dépassé (3 s)")

    monkeypatch.setattr(jslt_sandbox, "run", refused)
    payload = property_conditions.conditions_payload({"fin": {"condition": "true"}}, {})
    assert payload == {"cachees": [], "erreurs": {"fin": "délai de calcul dépassé (3 s)"}}


async def test_boucle_du_serveur_tourne_pendant_le_calcul(
    small_pool: SandboxPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 1 : pendant qu'une expression coûteuse s'évalue, les autres requêtes sont
    servies (la boucle tourne). Dans le processus du serveur, elle faisait 1 tour au lieu
    de cent ; ici, l'évaluation est ailleurs et le fil qui attend rend le verrou."""
    monkeypatch.setattr(computed, "COMPUTED_SECONDS", 1.0, raising=False)
    small_pool.run("computed", _computed_job("1", {}), 5.0)  # processus prêt
    obj = CartoObject("A1", "app", "Boutique", properties={"s": "a" * 23 + "!"})
    rule = [Computed("p", SLOW.replace("$.s", "$.proprietes.s"))]
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticker = asyncio.create_task(tick())
    started = time.monotonic()
    await asyncio.to_thread(apply_computed, Cartographie(), obj, rule, create=True, path="x")
    elapsed = time.monotonic() - started
    ticker.cancel()
    assert elapsed > 0.3
    assert ticks >= elapsed * 100 * 0.5
