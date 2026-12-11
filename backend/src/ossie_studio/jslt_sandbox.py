"""Évaluation des expressions JSLT dans des processus séparés qu'on peut tuer (décision de
Gael, ticket f285aac7).

Une expression écrite par une personne (condition d'affichage, champ calculé, template
d'import) s'évaluait dans le processus du serveur. La borne du moteur compte les nœuds,
pas le travail d'un nœud : une expression régulière à retour arrière garde le verrou
global de l'interpréteur pendant des heures (aucune autre requête n'est servie), et
`repeat("a", 4000000000)` alloue 4 Go. Un fil Python ne s'interrompt pas : seule la mort
d'un processus arrête un calcul déjà parti. D'où ce module :

- quelques processus d'évaluation, démarrés une fois et réutilisés (un appel ordinaire
  coûte un aller-retour par tube, pas un démarrage d'interpréteur) ;
- chaque appel a un délai : dépassé, le processus est tué (SIGKILL) et remplacé hors du
  chemin de la requête, et l'appelant reçoit un refus nommé (`SandboxError`) ;
- la mémoire de chaque processus est bornée (`RLIMIT_AS`) : une allocation trop grosse y
  lève `MemoryError`, rendue comme refus, et le processus est remplacé ;
- le temps de calcul aussi (`RLIMIT_CPU`, reposé avant chaque travail) : filet si le
  serveur ne pouvait plus le tuer.

Écarts volontaires, à ne pas « simplifier » :

- `subprocess` et non `multiprocessing` : l'environnement du processus est choisi
  (`_ENV`, sans les variables du serveur : URL de la base, clés), et rien n'est hérité
  par `fork` d'un serveur à plusieurs fils ;
- pas de `ProcessPoolExecutor` : il ne sait pas tuer UN processus ; le tuer casse tout
  le pool, et les évaluations des autres personnes avec.

Le processus n'exécute que les travaux de `JOBS` (fonctions pures de `jslt_jobs`).
"""

from __future__ import annotations

import atexit
import json
import os
import queue
import resource
import signal
import subprocess
import sys
import threading
import traceback
from collections.abc import Callable
from importlib import import_module
from multiprocessing.connection import Connection
from typing import Any

import structlog

log = structlog.get_logger(__name__)

# Travaux admis : nom → fonction de `jslt_jobs`. Liste fermée.
JOBS = ("condition", "conditions", "computed", "records", "key_rule", "key_records")
# Deux processus : la machine a quatre cœurs pour tout le serveur. Un troisième appel
# attend qu'un processus se libère (`WAIT_SECONDS`).
POOL_SIZE = 2
# Mémoire d'un processus d'évaluation (espace d'adressage) : un processus prêt en occupe
# moins de 100 Mo ; une liste de valeurs de référentiel tient largement dans le reste.
MEMORY_BYTES = 512 * 1024 * 1024
# Attente d'un processus libre (dont le démarrage d'un remplaçant, moins d'une seconde).
WAIT_SECONDS = 10.0
# Démarrage d'un processus (import du moteur) : au-delà, il est abandonné.
STARTUP_SECONDS = 30.0
# Marge du filet `RLIMIT_CPU` au-delà du délai de l'appel.
CPU_MARGIN_SECONDS = 2

MEMORY_EXCEEDED = "mémoire dépassée"
INTERRUPTED = "évaluation interrompue"
BUSY = "évaluation indisponible pour le moment, réessayer"

# Environnement minimal (règle de sécurité) : le processus évalue des expressions écrites
# par des personnes ; il ne reçoit ni les secrets ni la configuration du serveur.
_ENV = {"LANG": "C.UTF-8"}
# `-I` (isolé) : ni variables PYTHON*, ni dossier courant dans le chemin d'import ; le
# chemin d'import du serveur est passé explicitement.
_BOOT = (
    "import sys, json; sys.path[:0] = json.loads(sys.argv[1]); "
    "from ossie_studio.jslt_sandbox import serve; "
    "serve(int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))"
)


class SandboxError(Exception):
    """Refus nommé : délai dépassé, mémoire dépassée, processus perdu ou indisponible."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class _Overrun(Exception):
    pass


# --- Côté processus d'évaluation ---------------------------------------------------------


def serve(read_fd: int, write_fd: int, memory_bytes: int) -> None:
    """Boucle du processus d'évaluation : un travail à la fois, jusqu'à la fermeture du
    tube (le serveur est parti ou l'a remplacé)."""
    # Un Ctrl-C au serveur ne doit pas produire une trace par processus.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    inbox = Connection(read_fd, writable=False)
    outbox = Connection(write_fd, readable=False)
    jobs_module = import_module("ossie_studio.jslt_jobs")
    functions: dict[str, Callable[..., Any]] = {name: getattr(jobs_module, name) for name in JOBS}
    # Posée APRÈS les imports : la borne vaut pour les évaluations.
    resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
    outbox.send(("ready", None))
    while True:
        try:
            name, args, seconds = inbox.recv()
        except EOFError:
            return
        _bound_cpu(seconds)
        try:
            outbox.send(("ok", functions[name](*args)))
        except MemoryError:
            # L'état du processus n'est plus sûr : il répond puis s'arrête, le serveur
            # en démarre un autre.
            outbox.send(("memory", None))
            return
        except Exception as exc:
            # Défaut du code évalué, pas de l'expression (le moteur rend ses erreurs comme
            # valeurs) : la trace va au journal du serveur, le processus reste utilisable.
            traceback.print_exc()
            outbox.send(("failed", type(exc).__name__))


def _bound_cpu(seconds: float) -> None:
    used = resource.getrusage(resource.RUSAGE_SELF)
    soft = int(used.ru_utime + used.ru_stime + seconds) + CPU_MARGIN_SECONDS
    _soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
    resource.setrlimit(resource.RLIMIT_CPU, (soft, hard))


# --- Côté serveur ------------------------------------------------------------------------


class _Worker:
    """Un processus d'évaluation et ses deux tubes."""

    def __init__(self, memory_bytes: int) -> None:
        child_in, to_child = os.pipe()
        from_child, child_out = os.pipe()
        command = [sys.executable, "-I", "-c", _BOOT, json.dumps(sys.path)]
        self._process = subprocess.Popen(  # noqa: S603 — arguments fixes, aucune saisie
            [*command, str(child_in), str(child_out), str(memory_bytes)],
            pass_fds=(child_in, child_out),
            env=_ENV,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
        )
        os.close(child_in)
        os.close(child_out)
        self._out = Connection(to_child, readable=False)
        self._in = Connection(from_child, writable=False)
        self._kill_lock = threading.Lock()
        self._dead = False

    def wait_ready(self, seconds: float) -> bool:
        try:
            return bool(self._in.poll(seconds)) and self._in.recv()[0] == "ready"
        except (EOFError, OSError):
            return False

    def call(self, name: str, args: tuple[Any, ...], seconds: float) -> tuple[str, Any]:
        self._out.send((name, args, seconds))
        if not self._in.poll(seconds):
            raise _Overrun
        reply: tuple[str, Any] = self._in.recv()
        return reply

    def kill(self) -> None:
        # Une seule fois : l'arrêt du pool et le fil qui attend le démarrage peuvent tuer
        # le même processus en même temps.
        with self._kill_lock:
            if self._dead:
                return
            self._dead = True
        self._process.kill()
        self._process.wait()
        self._out.close()
        self._in.close()


class SandboxPool:
    """Des processus d'évaluation réutilisés ; un processus tué est remplacé en tâche de
    fond, jamais pendant la requête qui l'a fait tuer."""

    def __init__(
        self,
        size: int = POOL_SIZE,
        memory_bytes: int = MEMORY_BYTES,
        wait_seconds: float = WAIT_SECONDS,
    ) -> None:
        self._size, self._memory, self._wait = size, memory_bytes, wait_seconds
        self._idle: queue.Queue[_Worker] = queue.Queue()
        self._lock = threading.Lock()
        self._live = 0
        self._workers: set[_Worker] = set()
        self._closed = False

    def run(self, name: str, args: tuple[Any, ...], seconds: float) -> Any:
        """Le résultat du travail `name`, ou `SandboxError` si le délai (`seconds`) ou la
        mémoire sont dépassés, ou si aucun processus ne se libère à temps."""
        if name not in JOBS:
            raise LookupError(f"travail inconnu : {name}")
        self._fill()
        try:
            worker = self._idle.get(timeout=self._wait)
        except queue.Empty:
            raise SandboxError(BUSY) from None
        try:
            status, value = worker.call(name, args, seconds)
        except _Overrun:
            # Seuls le travail et le délai sont journalisés, jamais l'expression ni les
            # données : elles appartiennent aux personnes.
            log.warning("jslt_sandbox_killed", job=name, seconds=seconds)
            self._discard(worker)
            raise SandboxError(f"délai de calcul dépassé ({seconds:g} s)") from None
        except (EOFError, OSError):
            log.warning("jslt_sandbox_lost", job=name)
            self._discard(worker)
            raise SandboxError(INTERRUPTED) from None
        if status == "memory":
            log.warning("jslt_sandbox_memory", job=name)
            self._discard(worker)
            raise SandboxError(MEMORY_EXCEEDED)
        self._idle.put(worker)
        if status == "failed":
            # Défaut du code évalué (pas de l'expression) : erreur serveur, comme avant.
            raise RuntimeError(f"évaluation JSLT : {value}")
        return value

    def _fill(self) -> None:
        with self._lock:
            missing = 0 if self._closed else self._size - self._live
            self._live += missing
        for _ in range(missing):
            threading.Thread(target=self._spawn, daemon=True).start()

    def _spawn(self) -> None:
        try:
            worker = _Worker(self._memory)
        except OSError as exc:
            # Place rendue : l'appel suivant retentera un démarrage, au lieu d'attendre
            # pour toujours un processus qui ne viendra pas.
            log.error("jslt_sandbox_start_failed", error=type(exc).__name__)
            with self._lock:
                self._live -= 1
            return
        with self._lock:
            self._workers.add(worker)
        if worker.wait_ready(STARTUP_SECONDS) and not self._closed:
            self._idle.put(worker)
            return
        if not self._closed:
            log.error("jslt_sandbox_start_failed")
        self._discard(worker, refill=False)

    def _discard(self, worker: _Worker, *, refill: bool = True) -> None:
        worker.kill()
        with self._lock:
            self._workers.discard(worker)
            self._live -= 1
        if refill:
            self._fill()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            workers = list(self._workers)
            self._workers.clear()
        for worker in workers:
            worker.kill()


_POOL: SandboxPool | None = None
_POOL_LOCK = threading.Lock()


def pool() -> SandboxPool:
    """Le pool du serveur, démarré au premier appel (un serveur sans condition ni champ
    calculé ne démarre aucun processus)."""
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = SandboxPool()
            atexit.register(_POOL.close)
        return _POOL


def run(name: str, args: tuple[Any, ...], seconds: float) -> Any:
    """`SandboxPool.run` sur le pool du serveur."""
    return pool().run(name, args, seconds)
