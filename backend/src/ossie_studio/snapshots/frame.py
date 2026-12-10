"""Le cadre d'un cliché (ticket 713ea657).

Gael (10/12/2026, provisoire) : le cadre se redimensionne à la souris par ses bords, sans
ratio imposé ; l'image fait deux fois la taille du cadre (un cadre de 600x400 donne un PNG
de 1200x800, un SVG de même zone et mêmes proportions) ; des boutons posent les tailles
800x600, 1200x800 et 1600x900. Ces valeurs doivent rester faciles à changer : une seule
liste de tailles et un seul facteur, ici. L'écran les reçoit du serveur (liste des clichés,
`settings_payload`) : il n'en garde pas de copie.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

# Facteur entre le cadre (pixels de l'écran) et l'image produite.
IMAGE_SCALE = 2
# Les tailles proposées à côté du cadre (largeur, hauteur), en pixels de l'écran.
FRAME_PRESETS: tuple[tuple[int, int], ...] = ((800, 600), (1200, 800), (1600, 900))
# Bornes du cadre redimensionné à la souris, et du zoom.
FRAME_MIN = 100
FRAME_MAX = 2400
ZOOM_MIN = 0.05
ZOOM_MAX = 20.0


class FrameError(ValueError):
    """Cadre hors des bornes ou mal formé."""


@dataclass(frozen=True)
class Frame:
    """Le cadrage d'un cliché : centre dans les coordonnées du dessin, zoom (pixels de
    l'écran par unité du dessin), taille du cadre en pixels de l'écran."""

    cx: float
    cy: float
    zoom: float
    width: int
    height: int

    @property
    def image_size(self) -> tuple[int, int]:
        """La taille de l'image produite (PNG), et celle annoncée par un SVG."""
        return self.width * IMAGE_SCALE, self.height * IMAGE_SCALE

    def as_dict(self) -> dict[str, Any]:
        return {
            "cx": self.cx,
            "cy": self.cy,
            "zoom": self.zoom,
            "width": self.width,
            "height": self.height,
        }

    @classmethod
    def from_dict(cls, value: Any) -> Frame:
        """Lève FrameError sur une valeur mal formée ou hors bornes."""
        if not isinstance(value, dict):
            raise FrameError("frame")
        try:
            cx, cy, zoom = (float(value[k]) for k in ("cx", "cy", "zoom"))
            width, height = (value[k] for k in ("width", "height"))
        except (KeyError, TypeError, ValueError):
            raise FrameError("frame") from None
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in (width, height)):
            raise FrameError("frame")
        if not all(math.isfinite(v) for v in (cx, cy, zoom)):
            raise FrameError("frame")
        if not (FRAME_MIN <= width <= FRAME_MAX and FRAME_MIN <= height <= FRAME_MAX):
            raise FrameError("frame_size")
        if not ZOOM_MIN <= zoom <= ZOOM_MAX:
            raise FrameError("frame_zoom")
        return cls(cx, cy, zoom, width, height)


def settings_payload() -> dict[str, Any]:
    """Ce que l'écran du cadre doit savoir : le facteur, les tailles proposées, les bornes."""
    return {
        "scale": IMAGE_SCALE,
        "presets": [{"width": w, "height": h} for w, h in FRAME_PRESETS],
        "min": FRAME_MIN,
        "max": FRAME_MAX,
        "zoom_min": ZOOM_MIN,
        "zoom_max": ZOOM_MAX,
    }
