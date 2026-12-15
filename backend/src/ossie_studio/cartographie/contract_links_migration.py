"""Migration des contrats des flux vers l'annexe des liens (ticket 0318d40d, epic 59fd0084).

Avant ce ticket, les contrats d'une relation Flux étaient rangés dans le fichier de l'objet
(`proprietes.contrats`). Ils passent dans son annexe (`object_links`), sans perte : même
liste, même ordre, puis ils sont retirés du fichier de l'objet.

Forme : une migration au brouillon, comme celle du trigramme (`trigram_cleanup.py`), et pour
les mêmes raisons. Pas au démarrage : elle écrirait dans la branche publiée sans brouillon,
donc sans relecture ni annulation possible. **Après** l'écriture (`AFTER_WRITE`) : un agent
écrit un objet avec la version qu'il a lue (empreinte du fichier) ; migré avant, le fichier
aurait changé sous lui, l'écriture serait refusée « version périmée », la migration
abandonnée avec elle, et l'agent relirait la même version sans fin.

Tant qu'une vue n'est pas migrée (une branche publiée), les lecteurs prennent les contrats aux
deux places (`object_links.with_legacy_contracts`) : rien ne disparaît de l'écran entre-temps.

Après une fusion Git, un flux peut porter des contrats aux deux places : l'union est gardée,
l'annexe d'abord, sans doublon (`object_links.merged`), plutôt que de choisir l'une et perdre
l'autre.

Idempotente : une vue sans `proprietes.contrats` sur un flux n'est pas réécrite.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import structlog

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import (
    FLOW_ARCHIMATE,
    FLOW_CONTRACTS,
    OBJECT_SUFFIX,
    OBJECTS_DIR,
    TYPE_SUFFIX,
    TYPES_DIR,
    object_path,
    parse_type,
)
from ossie_studio.cartographie.object_links import (
    ALLOWED_KEY,
    CONTRACT,
    ObjectLinks,
    allowed_section,
    merged,
    parse_allowed,
    read_links_file,
    write_links_file,
)
from ossie_studio.cartographie.referentiel_links import read_extend_data, write_extend_sections
from ossie_studio.drafts.migrations import migrating
from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.referentiels.model import dump_model
from ossie_studio.roundtrip import render
from ossie_studio.tree_guard import check_write_target, crosses_link

log = structlog.get_logger(__name__)


def flow_types(root: Path) -> list[str]:
    """Les types de l'espace fondés sur ArchiMate `Flow` : seuls leurs objets portaient la
    propriété de base `contrats`. Un autre type peut avoir une propriété ajoutée de ce nom,
    qui n'est pas un lien et reste à sa place."""
    types_dir = root / TYPES_DIR
    out: list[str] = []
    for file in sorted(types_dir.glob(f"*{TYPE_SUFFIX}")) if types_dir.is_dir() else []:
        slug = file.name[: -len(TYPE_SUFFIX)]
        try:
            ctype = parse_type(slug, file.read_text(encoding="utf-8"))
        except (CartographieError, OSError, UnicodeDecodeError):
            continue
        if ctype.archimate == FLOW_ARCHIMATE:
            out.append(slug)
    return out


def _load(text: str) -> Any:
    try:
        return load_schema(text)
    except SchemaReadError:
        return None


def _without_contracts(name: str, text: str, data: dict[str, Any]) -> str:
    """Le texte du fichier sans `proprietes.contrats` (sans `proprietes` s'il ne restait
    qu'elle). L'écriture en aller-retour ne retire que ces lignes ; le reste garde ses
    octets."""
    wanted = dict(data)
    rest = {k: v for k, v in data["proprietes"].items() if k != FLOW_CONTRACTS}
    if rest:
        wanted["proprietes"] = rest
    else:
        wanted.pop("proprietes")
    return render(name, text, wanted, dump_model)


def move_object_contracts(root: Path, type_slug: str, key: str) -> bool:
    """Déplace les contrats d'un flux de son fichier vers son annexe. Rend vrai si
    quelque chose a bougé. Un objet sans contrat à l'ancienne place, un fichier illisible
    ou lié, ou une annexe illisible (on ne fusionne pas dans ce qu'on ne sait pas relire :
    les contrats restent lus à l'ancienne place) ne sont pas touchés."""
    file = root / object_path(type_slug, key)
    if not file.is_file() or crosses_link(root, file):
        return False
    try:
        # Octets décodés tels quels : `read_text` changerait les fins de ligne CRLF.
        text = file.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    if FLOW_CONTRACTS not in text:
        return False
    data = _load(text)
    properties = data.get("proprietes") if isinstance(data, dict) else None
    legacy = properties.get(FLOW_CONTRACTS) if isinstance(properties, dict) else None
    if not isinstance(legacy, list):
        return False
    try:
        links = read_links_file(root, type_slug, key)
    except CartographieError:
        log.warning("cartographie_contract_links_unmerged", type=type_slug, key=key)
        return False
    with migrating(root, file):
        contracts = merged(links.contracts, [i for i in legacy if isinstance(i, dict)])
        write_links_file(
            root, type_slug, key, ObjectLinks(contracts, links.datasets, links.documents)
        )
        # Règle commune à tous les écrivains : jamais à travers un lien.
        check_write_target(file)
        file.write_bytes(_without_contracts(file.name, text, data).encode("utf-8"))
    return True


def move_flow_contracts(root: Path) -> list[str]:
    """Déplace les contrats de tous les flux de la vue. Rend les types dont au moins un
    objet a été migré, dans l'ordre des types."""
    moved: list[str] = []
    for slug in flow_types(root):
        folder = root / OBJECTS_DIR / slug
        touched = False
        for file in sorted(folder.glob(f"*{OBJECT_SUFFIX}")) if folder.is_dir() else []:
            try:
                text = file.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            # Après chaque écriture du brouillon : un fichier sans le mot n'est pas relu en
            # YAML (même raccourci que `trigram_cleanup`).
            if FLOW_CONTRACTS not in text:
                continue
            data = _load(text)
            key = data.get("cle") if isinstance(data, dict) else None
            # Un fichier dont la clé ne correspond pas à son nom est déjà signalé
            # (`object_key_mismatch`) : son annexe ne saurait pas où aller.
            if not isinstance(key, str) or object_path(slug, key) != _relative(root, file):
                continue
            touched = move_object_contracts(root, slug, key) or touched
        if touched:
            moved.append(slug)
    return moved


def _relative(root: Path, file: Path) -> str:
    return file.relative_to(root).as_posix()


def allow_contracts(root: Path, types: Iterable[str]) -> None:
    """Coche « contrat » sur les types donnés, s'il ne l'est pas déjà.

    Gael, 14/12/2026 : A, la migration coche contrat sur les types de flux qui en portent
    déjà. Sans cela, aucune sorte n'étant permise par défaut, les contrats migrés
    resteraient lisibles et retirables mais ne pourraient plus être complétés. Étape à
    part de `move_flow_contracts` pour pouvoir être retirée seule. Un fichier
    d'extension illisible n'est pas réécrit (il est déjà signalé)."""
    for slug in types:
        try:
            allowed = parse_allowed(read_extend_data(root, slug))
        except CartographieError:
            continue
        if CONTRACT not in allowed:
            write_extend_sections(root, slug, {ALLOWED_KEY: allowed_section({*allowed, CONTRACT})})


def migrate_flow_contracts(root: Path) -> None:
    """Après une écriture du brouillon : contrats des flux déplacés dans l'annexe, puis
    « contrat » coché sur les types concernés."""
    moved = move_flow_contracts(root)
    if moved:
        allow_contracts(root, moved)
        log.info("cartographie_flow_contracts_moved", types=moved)


def register() -> None:
    """Ajoute la migration aux écritures du brouillon (idempotent)."""
    from ossie_studio.drafts.migrations import AFTER_WRITE

    if migrate_flow_contracts not in AFTER_WRITE:
        AFTER_WRITE.append(migrate_flow_contracts)


register()
