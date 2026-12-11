"""Les images des clichés et leur index, sur un volume dédié hors Git (ticket 713ea657).

Disposition du volume (`SNAPSHOTS_VOLUME_PATH`, à défaut un dossier `.cliches` du volume
de travail) :

- `<guid>.png` ou `<guid>.svg` : l'image servie par le lien ;
- `index/<guid>.json` : l'entrée d'index — espace, branche, document, cadrage, format,
  empreinte du contenu et version du calcul qui l'a faite (absente : version 1, entrée
  écrite avant le ticket 88dbc03a), dates de création et de calcul ;
- `index/<guid>.loaded` : la date et l'heure du dernier chargement, à part pour qu'un
  chargement (écrit à chaque affichage, en même temps que d'autres) ne réécrive jamais
  l'entrée et ne perde pas un recadrage fait au même instant ;
- `pending/<guid>/<empreinte>.<format>` et `.json` : l'image recalculée à la publication
  d'un brouillon, qui attend la fusion (ticket 417b9411) ; une par contenu recalculé, pour
  qu'une publication retirée puis republiée telle quelle n'ait pas à tout refaire ;
- `tmp/` : les écritures en cours.

Résistance aux arrêts brutaux : chaque fichier s'écrit à côté puis remplace l'ancien d'un
seul geste (`os.replace`) ; à la création, l'image d'abord, l'entrée d'index ensuite. Le
cliché existe dès que son entrée existe : une image sans entrée (arrêt entre les deux) n'est
jamais servie. La suppression retire l'entrée d'abord. Aucune table en base : l'index du
volume suffit, et se relit au redémarrage.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ossie_studio.snapshots.frame import Frame, FrameError
from ossie_studio.snapshots.genres import FINGERPRINT_VERSION, LEGACY_VERSION
from ossie_studio.snapshots.image import FORMATS
from ossie_studio.snapshots.pointers import is_snapshot_id

INDEX_VERSION = 1
_INDEX = "index"
_PENDING = "pending"
_TMP = "tmp"
# Une empreinte de contenu (`genres.fingerprint`) : seule forme admise dans un nom de fichier.
_FINGERPRINT = re.compile(r"[0-9a-f]{64}")


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def new_snapshot_id() -> str:
    return str(uuid.uuid4())


def is_fingerprint(value: object) -> bool:
    return isinstance(value, str) and _FINGERPRINT.fullmatch(value) is not None


def audit_id(snapshot_id: str) -> str:
    """L'identifiant d'un cliché au journal d'audit et dans les journaux : une empreinte de
    son GUID, jamais le GUID lui-même, qui suffit à ouvrir l'image (ticket 713ea657)."""
    return hashlib.sha256(snapshot_id.encode("ascii")).hexdigest()[:16]


@dataclass(frozen=True)
class Snapshot:
    """Une entrée de l'index : tout ce qu'il faut pour recalculer l'image."""

    id: str
    space_id: str
    branch_id: str
    genre: str
    key: str
    # Le chemin du document dans le dépôt de l'espace.
    document: str
    # La vue cadrée (un modèle a plusieurs vues) ; None quand le genre n'en a qu'une.
    view: str | None
    format: str
    frame: Frame
    fingerprint: str
    created_at: str
    created_by: str
    computed_at: str
    extra: dict[str, Any] = field(default_factory=dict)
    # La version du calcul qui a fait `fingerprint` (`genres.fingerprint`) : le cliché est
    # comparé avec ce calcul (décision de Gael du 11 décembre 2026).
    fingerprint_version: int = FINGERPRINT_VERSION

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": INDEX_VERSION,
            "id": self.id,
            "space_id": self.space_id,
            "branch_id": self.branch_id,
            "genre": self.genre,
            "key": self.key,
            "document": self.document,
            "view": self.view,
            "format": self.format,
            "frame": self.frame.as_dict(),
            "fingerprint": self.fingerprint,
            "fingerprint_version": self.fingerprint_version,
            "created_at": self.created_at,
            "created_by": self.created_by,
            "computed_at": self.computed_at,
            **({"extra": self.extra} if self.extra else {}),
        }

    @classmethod
    def from_dict(cls, data: Any) -> Snapshot | None:
        """None pour une entrée illisible : elle est ignorée, jamais servie."""
        if not isinstance(data, dict):
            return None
        try:
            snapshot = cls(
                id=str(data["id"]),
                space_id=str(data["space_id"]),
                branch_id=str(data["branch_id"]),
                genre=str(data["genre"]),
                key=str(data["key"]),
                document=str(data["document"]),
                view=None if data.get("view") is None else str(data["view"]),
                format=str(data["format"]),
                frame=Frame.from_dict(data["frame"]),
                fingerprint=str(data["fingerprint"]),
                created_at=str(data["created_at"]),
                created_by=str(data.get("created_by") or ""),
                computed_at=str(data.get("computed_at") or data["created_at"]),
                extra=dict(data.get("extra") or {}),
                fingerprint_version=_version(data.get("fingerprint_version", LEGACY_VERSION)),
            )
        except (KeyError, TypeError, ValueError, FrameError):
            return None
        if not is_snapshot_id(snapshot.id) or snapshot.format not in FORMATS:
            return None
        return snapshot

    def recomputed(self, frame: Frame, fingerprint: str, view: str | None) -> Snapshot:
        """Recadré : l'image et l'empreinte sont refaites, avec le calcul courant."""
        return replace(
            self,
            frame=frame,
            fingerprint=fingerprint,
            fingerprint_version=FINGERPRINT_VERSION,
            view=view,
            computed_at=now_iso(),
        )


def _version(value: object) -> int:
    """La version du calcul d'une empreinte, lue dans une entrée ou une note."""
    if isinstance(value, bool) or not isinstance(value, int) or value < LEGACY_VERSION:
        raise ValueError("fingerprint_version")
    return value


class SnapshotStore:
    """Le volume des clichés. Toute méthode qui reçoit un GUID le vérifie avant de toucher
    au disque : un GUID mal formé ne désigne aucun fichier."""

    def __init__(self, root: Path) -> None:
        self.root = root

    # --- Chemins ---------------------------------------------------------------------

    def _index(self, snapshot_id: str) -> Path:
        return self.root / _INDEX / f"{snapshot_id}.json"

    def _loaded(self, snapshot_id: str) -> Path:
        return self.root / _INDEX / f"{snapshot_id}.loaded"

    def image_path(self, snapshot: Snapshot) -> Path:
        return self.root / f"{snapshot.id}.{snapshot.format}"

    def _write(self, target: Path, data: bytes) -> None:
        """Écrit `data` à côté puis remplace `target` d'un seul geste."""
        tmp_dir = self.root / _TMP
        tmp_dir.mkdir(parents=True, exist_ok=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = tmp_dir / uuid.uuid4().hex
        with tmp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)

    def _write_index(self, snapshot: Snapshot) -> None:
        text = json.dumps(snapshot.as_dict(), ensure_ascii=False, indent=2, sort_keys=True)
        self._write(self._index(snapshot.id), text.encode("utf-8"))

    # --- Lecture ---------------------------------------------------------------------

    def get(self, snapshot_id: str) -> Snapshot | None:
        if not is_snapshot_id(snapshot_id):
            return None
        try:
            data = json.loads(self._index(snapshot_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        snapshot = Snapshot.from_dict(data)
        return snapshot if snapshot is not None and snapshot.id == snapshot_id else None

    def read_image(self, snapshot: Snapshot) -> bytes | None:
        try:
            return self.image_path(snapshot).read_bytes()
        except OSError:
            return None

    def image_mtime(self, snapshot: Snapshot) -> float | None:
        try:
            return self.image_path(snapshot).stat().st_mtime
        except OSError:
            return None

    def entries(self) -> Iterator[Snapshot]:
        """Toutes les entrées lisibles de l'index."""
        folder = self.root / _INDEX
        if not folder.is_dir():
            return
        for path in sorted(folder.glob("*.json")):
            found = self.get(path.stem)
            if found is not None:
                yield found

    def for_document(self, space_id: str, branch_id: str, genre: str, key: str) -> list[Snapshot]:
        """Les clichés d'un document sur une branche, du plus ancien au plus récent."""
        found = [
            s
            for s in self.entries()
            if (s.space_id, s.branch_id, s.genre, s.key) == (space_id, branch_id, genre, key)
        ]
        return sorted(found, key=lambda s: (s.created_at, s.id))

    def last_loaded(self, snapshot_id: str) -> str | None:
        if not is_snapshot_id(snapshot_id):
            return None
        try:
            text = self._loaded(snapshot_id).read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return text or None

    # --- Écriture --------------------------------------------------------------------

    def save(self, snapshot: Snapshot, image: bytes) -> None:
        """Crée le cliché, ou remplace son image et son entrée (recadrage) : l'image
        d'abord, l'entrée ensuite."""
        self._write(self.image_path(snapshot), image)
        self._write_index(snapshot)

    def touch_loaded(self, snapshot_id: str, when: str | None = None) -> None:
        """Note le dernier chargement d'un cliché qui existe encore."""
        if self.get(snapshot_id) is None:
            return
        self._write(self._loaded(snapshot_id), (when or now_iso()).encode("utf-8"))

    def delete(self, snapshot_id: str) -> None:
        """Retire l'entrée d'abord (le lien rend 404 dès cet instant), puis l'image et les
        images en attente. Sans entrée (index perdu, ticket 9ad67d49), ce qui reste du
        cliché sur le volume part aussi : l'image se cherche sous chaque format."""
        if not is_snapshot_id(snapshot_id):
            return
        self._index(snapshot_id).unlink(missing_ok=True)
        for fmt in FORMATS:
            (self.root / f"{snapshot_id}.{fmt}").unlink(missing_ok=True)
        self._loaded(snapshot_id).unlink(missing_ok=True)
        self.drop_pending(snapshot_id)

    # --- Images en attente de fusion (ticket 417b9411) -------------------------------
    # Une image recalculée à la publication n'est jamais servie avant la fusion : un lecteur
    # du site tiers ne voit pas une version qui n'est pas arrivée sur la base. Elle attend
    # ici, rangée par l'empreinte du contenu dont elle est faite.

    def _pending(self, snapshot: Snapshot, fp: str, suffix: str) -> Path:
        if not is_fingerprint(fp):
            raise ValueError("empreinte")
        return self.root / _PENDING / snapshot.id / f"{fp}.{suffix}"

    def save_pending(self, snapshot: Snapshot, fp: str, image: bytes) -> None:
        """Range l'image recalculée sur le contenu `fp`, empreinte du calcul courant ;
        l'image d'abord, la note ensuite."""
        note = {
            "fingerprint": fp,
            "fingerprint_version": FINGERPRINT_VERSION,
            "format": snapshot.format,
            "computed_at": now_iso(),
        }
        self._write(self._pending(snapshot, fp, snapshot.format), image)
        self._write(self._pending(snapshot, fp, "json"), json.dumps(note).encode("utf-8"))

    def _pending_note(self, snapshot: Snapshot, fp: str) -> dict[str, Any] | None:
        if not is_fingerprint(fp):
            return None
        try:
            note = json.loads(self._pending(snapshot, fp, "json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return note if isinstance(note, dict) and note.get("fingerprint") == fp else None

    def read_pending(self, snapshot: Snapshot, fp: str) -> bytes | None:
        if self._pending_note(snapshot, fp) is None:
            return None
        try:
            return self._pending(snapshot, fp, snapshot.format).read_bytes()
        except OSError:
            return None

    def has_pending(self, snapshot: Snapshot, fp: str) -> bool:
        return self.read_pending(snapshot, fp) is not None

    def pending_mtime(self, snapshot: Snapshot, fp: str) -> float | None:
        if self._pending_note(snapshot, fp) is None:
            return None
        try:
            return self._pending(snapshot, fp, snapshot.format).stat().st_mtime
        except OSError:
            return None

    def promote(self, snapshot: Snapshot, fp: str) -> Snapshot | None:
        """À la fusion : l'image en attente pour `fp` devient l'image servie, sous le même
        GUID ; l'entrée prend la nouvelle empreinte, la version de son calcul (dite par la
        note ; absente : image rangée avant le ticket 88dbc03a, version 1) et la date du
        recalcul. Les autres images en attente du cliché partent (faites sur un contenu qui
        n'a pas été fusionné). None s'il n'y a rien à promouvoir."""
        note = self._pending_note(snapshot, fp)
        image = self.read_pending(snapshot, fp)
        if note is None or image is None:
            return None
        try:
            version = _version(note.get("fingerprint_version", LEGACY_VERSION))
        except ValueError:
            return None
        self._write(self.image_path(snapshot), image)
        updated = replace(
            snapshot,
            fingerprint=fp,
            fingerprint_version=version,
            computed_at=str(note.get("computed_at") or now_iso()),
        )
        self._write_index(updated)
        self.drop_pending(snapshot.id)
        return updated

    def moved(self, snapshot: Snapshot, key: str, document: str) -> Snapshot:
        """À la fusion : le document du cliché a été renommé et son pointeur l'a suivi
        (ticket 91a40b5e). L'entrée prend la nouvelle clé ; le GUID, l'image et le lien ne
        changent pas."""
        updated = replace(snapshot, key=key, document=document)
        self._write_index(updated)
        return updated

    def drop_pending(self, snapshot_id: str) -> None:
        if is_snapshot_id(snapshot_id):
            shutil.rmtree(self.root / _PENDING / snapshot_id, ignore_errors=True)

    def has_any_pending(self, snapshot_id: str) -> bool:
        """Le cliché a-t-il au moins une image en attente de fusion ?"""
        if not is_snapshot_id(snapshot_id):
            return False
        folder = self.root / _PENDING / snapshot_id
        return folder.is_dir() and any(folder.iterdir())

    def discard_pending(self, snapshot_id: str) -> bool:
        """Retire les images en attente du cliché, jamais son image exposée ni son entrée
        (ticket b4fdd01b). Rejouable : rien à retirer n'est pas une erreur. Rend False si le
        disque a refusé : l'appelant le journalise sans échouer."""
        if not is_snapshot_id(snapshot_id):
            return True
        try:
            shutil.rmtree(self.root / _PENDING / snapshot_id)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return True
