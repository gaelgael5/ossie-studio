"""L'avancement d'une publication en cours (epic bc81f597 « Producteurs de contenu »,
ticket cae6084d) : la publication attend la fin du calcul des fiches, et une étape visible
en montre l'avancement quand il dure.

État en mémoire du processus (un seul worker, comme les collectes de `sources/jobs.py`) :
la publication l'écrit pendant le calcul et l'efface en sortant ; la page de publication
le lit pendant qu'elle attend la réponse. Le calcul tourne dans un fil à part
(`asyncio.to_thread`) : les écritures passent par un verrou."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass

# (branche, personne) : une publication à la fois par branche (verrou de publication),
# chacune lue par son auteur.
ProgressKey = tuple[uuid.UUID, uuid.UUID]

STEP_FICHES = "fiches"


@dataclass(frozen=True)
class PublishStep:
    step: str
    done: int = 0
    total: int = 0

    def payload(self) -> dict[str, object]:
        return {"step": self.step, "done": self.done, "total": self.total}


IDLE: dict[str, object] = {"step": None, "done": 0, "total": 0}


class PublishProgress:
    def __init__(self) -> None:
        self._steps: dict[ProgressKey, PublishStep] = {}
        self._lock = threading.Lock()

    def set(self, key: ProgressKey, step: str, done: int = 0, total: int = 0) -> None:
        with self._lock:
            self._steps[key] = PublishStep(step, done, total)

    def get(self, key: ProgressKey) -> PublishStep | None:
        with self._lock:
            return self._steps.get(key)

    def clear(self, key: ProgressKey) -> None:
        with self._lock:
            self._steps.pop(key, None)

    def payload(self, key: ProgressKey) -> dict[str, object]:
        step = self.get(key)
        return step.payload() if step is not None else dict(IDLE)
