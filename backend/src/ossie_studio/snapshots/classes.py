"""Les diagrammes de datasets exposés sur un site tiers (ticket 91a40b5e).

Un diagramme de datasets n'est pas un fichier : il est généré à chaque ouverture depuis
le domaine, les schémas de ses datasets et, pour un diagramme ajouté, d'autres domaines.
Décision de Gael du 10 décembre 2026 : l'empreinte est calculée sur ce contenu généré
(texte Mermaid, annexe avec les positions, schémas des datasets, ceux des domaines cités
compris) et les GUID des clichés vont dans le fichier de mise en page du diagramme
(`*.class.yaml`), pas dans un fichier de plus.

La clé d'un diagramme dit lequel, comme l'écran l'ouvre :

| Clé | Diagramme | Pointeurs |
|---|---|---|
| `<domaine>` | du domaine entier | `domaines/<domaine>.class.yaml` |
| `<domaine>/<dataset>` | d'un dataset et ses voisins | `domaines/<domaine>.<slug>.class.yaml` |
| `<domaine>:<slug>` | ajouté au domaine | `domaines/<domaine>.<slug>.diagram.class.yaml` |

Un nom de domaine n'a ni `/` ni `:` : le premier de ces signes dit le genre de diagramme,
même si le nom du dataset en porte un.

Calculer ce contenu coûte : environ 0,3 s pour un domaine de 200 datasets, une seconde pour
un diagramme ajouté qui cite deux tels domaines. L'empreinte est donc mémorisée (ticket
94ec5892, `genres.fingerprint`) sous la clé `inputs_digest` : le contenu de chacun des
fichiers que lit le diagramme. Le contenu généré ne dépend que d'eux (le domaine se lit
dans ses seuls fichiers de `domaines/`, `documents.domain_from`) : même clé, même contenu,
quelle que soit la copie qui les porte.

Une publication touche un diagramme quand elle touche un fichier d'un domaine qu'il lit
(`domains_of`) ; seuls les diagrammes exposés de la branche sont alors relus. Renommer un
dataset ou un diagramme ajouté renomme son fichier de mise en page, et ses GUID le suivent
(`domains/documents.py`) : `relocate` retrouve la nouvelle clé par le GUID, et le cliché
garde son lien.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from ossie_studio.domains.diagram import DomainDiagram, dataset_diagram, domain_diagram
from ossie_studio.domains.documents import (
    CLASS_KIND,
    DIAGRAM_KIND,
    DOMAINS_DIR,
    Domain,
    DomainError,
    dataset_slug,
    diagram_file,
    domain_file_names,
    is_valid_domain_name,
    layout_file,
    parse_file_name,
    read_added_diagram,
    read_domain,
    write_diagram_pointers,
)
from ossie_studio.domains.drawing import added_drawing, other_domains, stored_positions
from ossie_studio.snapshots.pointers import read_pointers

DOMAIN = "domain"
DATASET = "dataset"
ADDED = "added"
_DATASET_NAME_MAX = 200


@dataclass(frozen=True)
class ClassTarget:
    kind: str
    domain: str
    # Le nom du dataset, ou le slug du diagramme ajouté ; vide pour le domaine entier.
    name: str = ""


def parse_key(key: str) -> ClassTarget | None:
    """Le diagramme que désigne la clé ; None pour une clé mal formée."""
    cut = min((i for i in (key.find("/"), key.find(":")) if i >= 0), default=-1)
    if cut < 0:
        target = ClassTarget(DOMAIN, key)
    else:
        kind = DATASET if key[cut] == "/" else ADDED
        target = ClassTarget(kind, key[:cut], key[cut + 1 :])
    if not is_valid_domain_name(target.domain):
        return None
    if target.kind == DATASET:
        name = target.name
        if not name or len(name) > _DATASET_NAME_MAX or not name.isprintable():
            return None
        if not dataset_slug(name):
            return None
    if target.kind == ADDED and not is_valid_domain_name(target.name):
        return None
    return target


def valid_key(key: str) -> bool:
    return parse_key(key) is not None


def key_of(target: ClassTarget) -> str:
    if target.kind == DATASET:
        return f"{target.domain}/{target.name}"
    if target.kind == ADDED:
        return f"{target.domain}:{target.name}"
    return target.domain


def pointers_path(key: str) -> str:
    """Le fichier de mise en page du diagramme, qui tient ses GUID (une clé valide)."""
    target = parse_key(key)
    if target is None:
        raise ValueError(key)
    if target.kind == DATASET:
        return f"{DOMAINS_DIR}/{layout_file(target.domain, target.name)}"
    if target.kind == ADDED:
        return f"{DOMAINS_DIR}/{diagram_file(target.domain, target.name)}"
    return f"{DOMAINS_DIR}/{layout_file(target.domain)}"


def files(key: str) -> tuple[str, ...]:
    """Le document d'un cliché, pour l'index et le journal : le fichier de son diagramme."""
    return (pointers_path(key),)


class _Unreadable(Exception):
    """Un fichier du domaine ne se lit pas : le diagramme existe, mais ne se dessine pas."""


def _drawing(root: Path, target: ClassTarget) -> tuple[DomainDiagram, dict[str, object]] | None:
    """Le diagramme tel que l'écran le reçoit, et ses positions ; None s'il n'existe pas
    (domaine, dataset ou diagramme ajouté absent)."""
    try:
        domain = read_domain(root, target.domain)
        if domain is None:
            return None
        if target.kind == DOMAIN:
            return domain_diagram(domain), stored_positions(root, domain)
        if target.kind == DATASET:
            found = domain.dataset(target.name)
            if found is None:
                return None
            return dataset_diagram(domain, found), stored_positions(root, domain, target.name)
        added = read_added_diagram(root, domain, target.name)
        if added is None:
            return None
        return added_drawing(domain.name, added, other_domains(root, added))
    except DomainError:
        raise _Unreadable from None


def content(root: Path, key: str) -> bytes | None:
    """Ce que montre l'image du diagramme sous `root` : le texte et les schémas des
    datasets (`DomainDiagram.digest`), l'annexe avec les positions. Jamais les GUID, qui
    ne sont pas dessinés. None : le diagramme n'existe pas (son lien partira à la fusion).
    Un domaine illisible n'est pas un diagramme supprimé : il donne un contenu stable."""
    target = parse_key(key)
    if target is None:
        return None
    try:
        drawn = _drawing(root, target)
    except _Unreadable:
        return b"illisible"
    if drawn is None:
        return None
    diagram, positions = drawn
    shown = {"diagramme": diagram.digest, "annexe": diagram.extend(positions)}
    return json.dumps(shown, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")


def inputs_digest(root: Path, key: str) -> str | None:
    """La clé sous laquelle l'empreinte du diagramme est mémorisée (ticket 94ec5892) : sa
    clé, et le nom et le contenu de chaque fichier des domaines qu'il lit (`domains_of`) :
    `<domaine>.domain.yaml`, ses datasets et leurs extensions, ses mises en page et ses
    diagrammes ajoutés. Tout ce que lit `content` est parmi eux : un changement d'une entrée
    (schéma d'un dataset, position d'une boîte, domaine cité) change la clé, et l'empreinte
    est recalculée. Un fichier en trop (le diagramme d'un autre dataset) ne fait qu'un
    recalcul de plus, jamais une empreinte périmée. Les fichiers se listent comme le
    domaine se lit (`domain_file_names`, aucun lien symbolique). None : clé invalide ou
    fichier illisible, rien n'est mémorisé."""
    if parse_key(key) is None:
        return None
    digest = hashlib.sha256(f"{key}\0".encode())
    for domain in sorted(domains_of(root, key)):
        digest.update(f"\x01{domain}\0".encode())
        for name in domain_file_names(root, domain):
            try:
                data = (root / DOMAINS_DIR / name).read_bytes()
            except OSError:
                return None
            digest.update(f"{name}\0{len(data)}\0".encode() + hashlib.sha256(data).digest())
    return digest.hexdigest()


def domains_of(root: Path, key: str) -> frozenset[str]:
    """Les domaines que le diagramme lit : le sien, et pour un diagramme ajouté ceux des
    datasets qu'il montre. Un fichier illisible : son domaine seul."""
    target = parse_key(key)
    if target is None:
        return frozenset()
    found = {target.domain}
    if target.kind == ADDED:
        try:
            added = read_added_diagram(root, Domain(name=target.domain), target.name)
        except DomainError:
            added = None
        if added is not None:
            found.update(o.domain for o in added.objects)
    return frozenset(found)


def touched_domains(paths: Iterable[str]) -> frozenset[str]:
    """Les domaines dont un fichier est touché (`domaines/<domaine>.….yaml`)."""
    found: set[str] = set()
    for path in paths:
        name = path.removeprefix(f"{DOMAINS_DIR}/")
        if name == path or "/" in name:
            continue
        file = parse_file_name(name)
        if file is not None:
            found.add(file.domain)
    return frozenset(found)


def relocate(root: Path, key: str, snapshot_id: str) -> str | None:
    """La clé du diagramme dont le fichier tient maintenant ce GUID, quand ce n'est plus
    celui de `key` (dataset ou diagramme ajouté renommé) ; None sinon. Le domaine entier ne
    se renomme pas."""
    target = parse_key(key)
    if target is None or target.kind == DOMAIN:
        return None
    wanted = CLASS_KIND if target.kind == DATASET else DIAGRAM_KIND
    for name in domain_file_names(root, target.domain):
        file = parse_file_name(name)
        if file is None or file.kind != wanted or not file.dataset:
            continue
        if snapshot_id not in read_pointers(root, f"{DOMAINS_DIR}/{name}"):
            continue
        moved = _key_of_file(root, target, file.dataset)
        return moved if moved != key else None
    return None


def _key_of_file(root: Path, target: ClassTarget, slug: str) -> str | None:
    if target.kind == ADDED:
        return key_of(ClassTarget(ADDED, target.domain, slug))
    try:
        domain = read_domain(root, target.domain)
    except DomainError:
        return None
    named = next(
        (d.name for d in (domain.datasets if domain else []) if dataset_slug(d.name) == slug), None
    )
    return key_of(ClassTarget(DATASET, target.domain, named)) if named else None


def write_pointers(root: Path, rel: str, ids: list[str]) -> None:
    """Écrit les GUID dans le fichier de mise en page, par la porte d'écriture des
    domaines : le fichier reste une mise en page valide."""
    write_diagram_pointers(root, rel.removeprefix(f"{DOMAINS_DIR}/"), ids)
