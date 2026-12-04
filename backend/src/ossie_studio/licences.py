"""Page « Licences » (ticket d66ecb98) : la licence de chaque paquet Python embarqué
dans l'image du serveur.

La liste est **générée au build** (`python -m ossie_studio.licences <fichier>` dans le
Dockerfile, après `uv sync --no-dev`) à partir des paquets réellement installés, jamais
tenue à la main : une dépendance ajoutée apparaît sans autre geste. La lecture se fait
dans les métadonnées installées (`importlib.metadata`) — aucun outil ni accès réseau
ajouté au build.

L'identifiant de licence se cherche, dans l'ordre : `License-Expression` (SPDX, PEP
639), le champ `License` quand il est court, les classifiers « License :: », puis le
texte du fichier de licence. Introuvable : la licence reste vide, le composant est
marqué « à vérifier » et le build l'écrit dans son journal, sans échouer.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

# Le paquet de l'application elle-même : en tête de page, pas dans la liste des tiers.
SELF = "ossie-studio"
# Un champ `License` plus long est le texte de la licence, pas son nom.
SHORT_LICENSE = 60
MAX_TEXT = 200_000
LICENSE_FILE = re.compile(r"(^|/)(LICEN[CS]E|COPYING|NOTICE)[^/]*$", re.IGNORECASE)

_CLASSIFIERS = {
    "MIT License": "MIT",
    "BSD License": "BSD",
    "Apache Software License": "Apache-2.0",
    "ISC License (ISCL)": "ISC",
    "Python Software Foundation License": "PSF-2.0",
    "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "The Unlicense (Unlicense)": "Unlicense",
    "GNU Lesser General Public License v3 (LGPLv3)": "LGPL-3.0",
    "GNU Lesser General Public License v2 (LGPLv2)": "LGPL-2.0",
    "GNU General Public License v3 (GPLv3)": "GPL-3.0",
    "GNU General Public License v2 (GPLv2)": "GPL-2.0",
    "GNU Affero General Public License v3": "AGPL-3.0",
}
_NAMES = {
    "mit": "MIT",
    "mit license": "MIT",
    "bsd": "BSD",
    "bsd license": "BSD",
    "new bsd": "BSD-3-Clause",
    "bsd-3-clause": "BSD-3-Clause",
    "bsd 3-clause": "BSD-3-Clause",
    "bsd-2-clause": "BSD-2-Clause",
    "apache 2.0": "Apache-2.0",
    "apache-2.0": "Apache-2.0",
    "apache license 2.0": "Apache-2.0",
    "apache license, version 2.0": "Apache-2.0",
    "apache software license": "Apache-2.0",
    "isc": "ISC",
    "mpl-2.0": "MPL-2.0",
    "psf": "PSF-2.0",
    "psf-2.0": "PSF-2.0",
}


def detect_from_text(text: str) -> str:
    """La licence reconnue à son texte (marqueurs des licences courantes), sinon ""."""
    t = " ".join(text.split()).lower()
    rules = [
        ("gnu affero general public license", "AGPL-3.0"),
        ("gnu lesser general public license", "LGPL"),
        ("gnu general public license", "GPL"),
        ("mozilla public license", "MPL-2.0"),
        ("apache license", "Apache-2.0"),
        ("sil open font license", "OFL-1.1"),
        ("python software foundation", "PSF-2.0"),
        ("permission is hereby granted, free of charge", "MIT"),
        ("permission to use, copy, modify, and/or distribute", "ISC"),
        ("this is free and unencumbered software", "Unlicense"),
    ]
    for marker, spdx in rules:
        if marker in t:
            return spdx
    if "redistribution and use in source and binary forms" in t:
        return "BSD-3-Clause" if "neither the name" in t else "BSD-2-Clause"
    return ""


def _from_metadata(meta: Any) -> str:
    expression = (meta.get("License-Expression") or "").strip()
    if expression:
        return str(expression)
    raw = (meta.get("License") or "").strip()
    if raw and len(raw) <= SHORT_LICENSE and "\n" not in raw:
        return _NAMES.get(raw.lower(), raw)
    for classifier in meta.get_all("Classifier") or []:
        parts = [p.strip() for p in str(classifier).split("::")]
        if parts[0] == "License" and len(parts) > 1:
            return _CLASSIFIERS.get(parts[-1], parts[-1])
    return ""


def _texts(dist: metadata.Distribution) -> str:
    """Le texte des fichiers de licence du paquet (copyright compris), bout à bout."""
    chunks: list[str] = []
    for file in sorted(dist.files or [], key=str):
        if not LICENSE_FILE.search(str(file)):
            continue
        try:
            raw = Path(str(file.locate())).read_bytes()
        except OSError:
            continue
        chunks.append(raw.decode("utf-8", errors="replace").strip())
    return "\n\n".join(c for c in chunks if c)[:MAX_TEXT]


def _url(meta: Any) -> str:
    home = (meta.get("Home-page") or "").strip()
    if home:
        return str(home)
    for entry in meta.get_all("Project-URL") or []:
        label, _, link = str(entry).partition(",")
        if label.strip().lower() in {"homepage", "home", "source", "repository", "source code"}:
            return link.strip()
    return ""


def component(dist: metadata.Distribution) -> dict[str, Any]:
    meta = dist.metadata
    text = _texts(dist)
    spdx = _from_metadata(meta) or detect_from_text(text)
    return {
        "name": str(meta["Name"]),
        "version": dist.version,
        "license": spdx,
        "url": _url(meta),
        "text": text,
    }


def collect() -> list[dict[str, Any]]:
    """Les paquets installés dans l'environnement courant, sauf l'application, par nom."""
    seen: dict[str, dict[str, Any]] = {}
    for dist in metadata.distributions():
        name = str(dist.metadata["Name"] or "")
        if not name or name.lower() == SELF:
            continue
        seen.setdefault(name.lower(), component(dist))
    return sorted(seen.values(), key=lambda c: str(c["name"]).lower())


def file_read_licences(path: Path) -> dict[str, Any] | None:
    """Le fichier produit au build, ou None hors image (développement, tests)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage : python -m ossie_studio.licences <fichier.json>\n")
        return 2
    components = collect()
    for c in components:
        if not c["license"]:
            # Journal du build : à vérifier par un humain, sans faire échouer le build.
            sys.stderr.write(f"licence à vérifier : {c['name']} {c['version']}\n")
    payload = {"generated_at": datetime.now(UTC).isoformat(), "components": components}
    Path(argv[1]).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    sys.stderr.write(f"{len(components)} paquets Python listés dans {argv[1]}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
