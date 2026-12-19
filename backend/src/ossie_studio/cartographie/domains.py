"""Les domaines de la cartographie (enabler docflow c3d55735, epic f2143af8 « ranger les
modèles, séquences, processus BPMN et décisions DMN par domaine »).

Décisions de Gael (13/12/2026) :

- une liste de domaines **propre à la cartographie** : ni les domaines des contrats
  (`contrats/<domaine>.yaml`), ni ceux des modèles de données (`domaines/`) ;
- **un seul domaine par élément** ; ranger un élément le retire de l'autre ;
- présentation comme l'écran Contrats (côté écran).

Un fichier par domaine, **côté domaine**, comme un thème (`themes/format.py`) :

```
cartographie/domaines/<slug>.yaml
libelle: Ventes
description: Les flux du cycle de vie des commandes.
membres:
- type: carto_modele
  id: ecosysteme-boutique
- type: processus
  id: PRC-INCIDENT
```

Les membres sont des références de thème (`themes.format.Reference`) : mêmes types, mêmes
identités, même test d'existence (le chemin que le service de l'élément déduit de son
identité). Seuls quatre types se rangent : modèle, séquence, processus BPMN, décision DMN.

**Écarté : ranger par un préfixe dans le nom des fichiers**, comme les contrats
(`contrats/<domaine>.<clé>…`). Les chemins des modèles, séquences, BPMN et DMN sont déduits
de leur clé dans de nombreux modules (thèmes, historique, brouillons, exports) : les
renommer pour ranger casserait ces liens. Le fichier du domaine ne touche aucun original.

Le slug est proposé depuis le libellé à la création et ne change plus (renommer change le
libellé). Un fichier modifié à la main qui met un élément dans deux domaines est signalé ;
l'élément est montré dans le premier par ordre de slug.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.cartographie.model import CARTO_DIR
from ossie_studio.referentiels.model import dump_model
from ossie_studio.slugs import is_valid_slug
from ossie_studio.themes.format import (
    CARTO_MODEL,
    DECISION,
    PROCESS,
    SEQUENCE,
    Reference,
    reference_exists,
    suggest_slug,
)
from ossie_studio.tree_guard import crosses_link, is_plain_file

DOMAINS_DIR = f"{CARTO_DIR}/domaines"
SUFFIX = ".yaml"
LABEL_MAX_LENGTH = 200
DESCRIPTION_MAX_LENGTH = 10_000

LABEL_KEY = "libelle"
DESCRIPTION_KEY = "description"
MEMBERS_KEY = "membres"

# Les genres qui se rangent dans un domaine, dans l'ordre des onglets : modèles, séquences,
# processus, décisions. L'ordre des membres d'un fichier suit celui-ci, puis l'identité :
# mêmes membres, mêmes octets.
MEMBER_TYPES: tuple[str, ...] = (CARTO_MODEL, SEQUENCE, PROCESS, DECISION)

__all__ = ["suggest_slug"]


class DomainError(Exception):
    """Un refus, avec son code d'erreur d'API et ses arguments."""

    def __init__(self, code: str, **args: object) -> None:
        super().__init__(code)
        self.code = code
        self.args_dict = args


@dataclass(frozen=True)
class DomainProblem:
    """Ce qui est mal écrit dans un fichier de domaine, signalé sans bloquer la lecture."""

    path: str
    code: str
    args: dict[str, object] = field(default_factory=dict)

    def payload(self) -> dict[str, object]:
        return {"path": self.path, "code": self.code, "args": self.args}


@dataclass(frozen=True)
class Domain:
    slug: str
    label: str
    description: str = ""
    members: tuple[Reference, ...] = ()

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {LABEL_KEY: self.label}
        if self.description:
            out[DESCRIPTION_KEY] = self.description
        out[MEMBERS_KEY] = [m.mapping() for m in self.members]
        return out

    def count(self, kind: str) -> int:
        return sum(1 for m in self.members if m.type == kind)


@dataclass(frozen=True)
class Domains:
    """Les domaines lisibles, triés par libellé, et les problèmes vus à la lecture."""

    domains: tuple[Domain, ...] = ()
    problems: tuple[DomainProblem, ...] = ()

    def placement(self) -> dict[Reference, str]:
        """Le domaine de chaque élément rangé. Un élément cité par deux fichiers (écrit à la
        main) va au premier par ordre de slug : la règle « un seul domaine » se lit pareil
        partout, et le doublon est signalé dans `problems`."""
        out: dict[Reference, str] = {}
        for domain in sorted(self.domains, key=lambda d: d.slug):
            for member in domain.members:
                out.setdefault(member, domain.slug)
        return out

    def domain_of(self, kind: str, ident: str) -> str | None:
        return self.placement().get(Reference(kind, ident))


def domain_path(slug: str) -> str:
    return f"{DOMAINS_DIR}/{slug}{SUFFIX}"


def _order(reference: Reference) -> tuple[int, str, str]:
    known = reference.type in MEMBER_TYPES
    rank = MEMBER_TYPES.index(reference.type) if known else len(MEMBER_TYPES)
    return rank, reference.type, reference.id


def _ordered(members: Iterable[Reference]) -> tuple[Reference, ...]:
    return tuple(sorted(dict.fromkeys(members), key=_order))


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _label(value: str) -> str:
    return " ".join(value.split())


def parse_domain(slug: str, text: str) -> tuple[Domain, list[DomainProblem]]:
    """Le domaine d'un fichier, lu sans bloquer, et ce qui y est mal écrit. Lève
    DomainError « carto_domain_unreadable » pour un YAML illisible ou qui n'est pas un
    objet."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise DomainError("carto_domain_unreadable", slug=slug, detail=str(exc)) from None
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise DomainError("carto_domain_unreadable", slug=slug, detail="objet attendu")
    path = domain_path(slug)
    problems: list[DomainProblem] = []
    label = _label(_text(data.get(LABEL_KEY)))
    raw = data.get(MEMBERS_KEY)
    members: list[Reference] = []
    if raw is not None and not isinstance(raw, list):
        problems.append(DomainProblem(path, "carto_domain_members_invalid", {"slug": slug}))
        raw = []
    for entry in raw or []:
        kind = entry.get("type") if isinstance(entry, dict) else None
        ident = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(kind, str) or not isinstance(ident, str):
            problems.append(DomainProblem(path, "carto_domain_members_invalid", {"slug": slug}))
            continue
        reference = Reference(kind, ident)
        if kind not in MEMBER_TYPES or not reference.is_valid():
            args = {"slug": slug, "type": kind, "id": ident}
            problems.append(DomainProblem(path, "carto_domain_member_invalid", args))
            continue
        members.append(reference)
    domain = Domain(
        slug=slug,
        label=label or slug,
        description=_text(data.get(DESCRIPTION_KEY)).strip(),
        members=_ordered(members),
    )
    return domain, problems


def dump_domain(domain: Domain) -> str:
    return dump_model(domain.mapping())


def _files(root: Path) -> list[Path]:
    folder = root / DOMAINS_DIR
    if crosses_link(root, folder) or not folder.is_dir():
        return []
    return sorted(
        p for p in folder.glob(f"*{SUFFIX}") if is_plain_file(root, p) and is_valid_slug(p.stem)
    )


def read_domains(root: Path) -> Domains:
    """Tous les domaines lisibles de la copie de travail, triés par libellé ; un espace sans
    `cartographie/domaines/` n'en a aucun. Problèmes signalés : fichier illisible (le
    domaine n'est pas dans la liste), membre mal écrit, membre introuvable, élément rangé
    dans deux domaines."""
    domains: list[Domain] = []
    problems: list[DomainProblem] = []
    for file in _files(root):
        slug = file.stem
        try:
            domain, found = parse_domain(slug, file.read_text(encoding="utf-8"))
        except (DomainError, OSError, UnicodeDecodeError) as exc:
            detail = exc.args_dict.get("detail", "") if isinstance(exc, DomainError) else str(exc)
            problems.append(
                DomainProblem(
                    domain_path(slug), "carto_domain_unreadable", {"slug": slug, "detail": detail}
                )
            )
            continue
        problems.extend(found)
        for member in domain.members:
            if not reference_exists(root, member):
                problems.append(
                    DomainProblem(
                        domain_path(slug),
                        "carto_domain_member_missing",
                        {"slug": slug, "type": member.type, "id": member.id},
                    )
                )
        domains.append(domain)
    seen: dict[Reference, str] = {}
    for domain in sorted(domains, key=lambda d: d.slug):
        for member in domain.members:
            if member in seen:
                problems.append(
                    DomainProblem(
                        domain_path(domain.slug),
                        "carto_domain_member_twice",
                        {
                            "slug": domain.slug,
                            "other": seen[member],
                            "type": member.type,
                            "id": member.id,
                        },
                    )
                )
            else:
                seen[member] = domain.slug
    ordered = sorted(domains, key=lambda d: (d.label.casefold(), d.slug))
    return Domains(tuple(ordered), tuple(problems))


def domain_labels(root: Path) -> dict[str, str]:
    """Le libellé de chaque domaine lisible, par slug, sans vérifier ses membres : ce que
    lit le glossaire, qui range ses définitions dans ces domaines (ticket 16148981)."""
    labels: dict[str, str] = {}
    for file in _files(root):
        try:
            domain, _problems = parse_domain(file.stem, file.read_text(encoding="utf-8"))
        except (DomainError, OSError, UnicodeDecodeError):
            continue  # illisible : signalé par la validation de la cartographie
        labels[domain.slug] = domain.label
    return labels


def read_domain(root: Path, slug: str) -> Domain | None:
    return next((d for d in read_domains(root).domains if d.slug == slug), None)


# --- Écriture --------------------------------------------------------------------------------


def _write(root: Path, domain: Domain) -> Domain:
    target = root / domain_path(domain.slug)
    # Jamais à travers un lien symbolique du dépôt (ticket 15e80eea), comme pour un thème.
    if crosses_link(root, target):
        raise DomainError("draft_path_invalid", slug=domain.slug)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dump_domain(domain), encoding="utf-8")
    return domain


def _checked_label(label: str, slug: str) -> str:
    label = _label(label)
    if not label:
        raise DomainError("carto_domain_label_missing", slug=slug)
    if len(label) > LABEL_MAX_LENGTH:
        raise DomainError("carto_domain_label_too_long", slug=slug)
    return label


def _existing(root: Path, slug: str) -> Domain:
    if not is_valid_slug(slug) or not is_plain_file(root, root / domain_path(slug)):
        raise DomainError("carto_domain_not_found", slug=slug)
    try:
        return parse_domain(slug, (root / domain_path(slug)).read_text(encoding="utf-8"))[0]
    except (OSError, UnicodeDecodeError) as exc:
        raise DomainError("carto_domain_unreadable", slug=slug, detail=str(exc)) from None


def create_domain(root: Path, slug: str, label: str, description: str = "") -> Domain:
    """Crée le domaine, vide. Refuse (rien d'écrit) un slug invalide ou déjà pris, un libellé
    vide ou trop long."""
    if not is_valid_slug(slug):
        raise DomainError("carto_domain_slug_invalid", slug=slug)
    target = root / domain_path(slug)
    if target.exists() or target.is_symlink():
        raise DomainError("carto_domain_slug_taken", slug=slug)
    label = _checked_label(label, slug)
    return _write(root, Domain(slug, label, description.strip()))


def update_domain(
    root: Path, slug: str, *, label: str | None = None, description: str | None = None
) -> Domain:
    """Change le libellé, la description, ou les deux ; le slug et les membres restent."""
    domain = _existing(root, slug)
    if label is not None:
        domain = replace(domain, label=_checked_label(label, slug))
    if description is not None:
        domain = replace(domain, description=description.strip())
    return _write(root, domain)


def delete_domain(root: Path, slug: str) -> None:
    """Supprime le fichier du domaine : ses éléments redeviennent « sans domaine », aucun
    original n'est touché."""
    _existing(root, slug)
    (root / domain_path(slug)).unlink()


def _same(member: Reference, reference: Reference) -> bool:
    """Les deux références désignent le même élément. La casse ne compte pas : la clé d'une
    séquence, d'un processus ou d'une décision est en majuscules et son fichier en minuscules
    (`sequence_path`), `reference_exists` les confond donc ; un modèle a un slug déjà en
    minuscules. Comparer à l'octet laisserait dans le domaine un membre écrit dans l'autre
    casse."""
    return member.type == reference.type and member.id.lower() == reference.id.lower()


def unplace(root: Path, kind: str, ident: str) -> None:
    """Retire l'élément de chaque domaine qui le range. Appelé par la suppression de
    l'élément, dans la même écriture du brouillon (un seul commit) : supprimer un élément ne
    laisse pas de membre introuvable derrière lui.

    Ne lève jamais pour un fichier de domaine : un fichier illisible (écrit à la main) est
    laissé tel quel, il est déjà signalé comme problème et ne doit pas empêcher de supprimer
    l'élément. Seuls les fichiers qui contenaient l'élément sont réécrits."""
    reference = Reference(kind, ident)
    for file in _files(root):
        try:
            domain = parse_domain(file.stem, file.read_text(encoding="utf-8"))[0]
        except (DomainError, OSError, UnicodeDecodeError):
            continue
        kept = tuple(m for m in domain.members if not _same(m, reference))
        if len(kept) != len(domain.members):
            _write(root, replace(domain, members=_ordered(kept)))


def create_placed(
    root: Path, reference: Reference, slug: str | None, create: Callable[[], object]
) -> None:
    """Crée un élément (`create`) et le range dans le domaine `slug`, dans la même écriture :
    un élément créé depuis un domaine n'atterrit jamais « sans domaine » (Gael,
    19/12/2026). Le domaine est contrôlé avant `create` : s'il manque, rien n'est écrit.
    `slug` nul : la création seule."""
    if slug is not None:
        _existing(root, slug)
    create()
    if slug is not None:
        place(root, reference, slug)


def place(root: Path, reference: Reference, slug: str | None) -> None:
    """Range l'élément dans le domaine `slug` et le retire de tous les autres, en une seule
    écriture (un seul domaine par élément, décision de Gael du 13/12/2026) ; `None` le sort
    de tout domaine. Refuse un genre qui ne se range pas, un élément introuvable (pour un
    rangement ; on peut toujours sortir un élément disparu) et un domaine inconnu."""
    if reference.type not in MEMBER_TYPES or not reference.is_valid():
        raise DomainError("carto_domain_member_invalid", type=reference.type, id=reference.id)
    if slug is not None:
        target = _existing(root, slug)
        if not reference_exists(root, reference):
            raise DomainError("carto_domain_member_missing", type=reference.type, id=reference.id)
    for file in _files(root):
        if file.stem == slug:
            continue
        try:
            other = parse_domain(file.stem, file.read_text(encoding="utf-8"))[0]
        except (DomainError, OSError, UnicodeDecodeError):
            # Un fichier illisible n'est pas réécrit : on ne réécrit pas ce qu'on n'a pas lu.
            continue
        if any(_same(m, reference) for m in other.members):
            _write(
                root,
                replace(other, members=_ordered(m for m in other.members if not _same(m, reference))),
            )
    if slug is not None and not any(_same(m, reference) for m in target.members):
        _write(root, replace(target, members=_ordered([*target.members, reference])))


# --- Le domaine de chaque élément, pour les listes -------------------------------------------


def domain_placement(root: Path) -> dict[Reference, str]:
    """Le domaine de chaque élément rangé, lu sans vérifier que les éléments existent : ce
    que les quatre listes affichent (`with_domains`). Un fichier illisible ne range rien ;
    un élément cité par deux fichiers va au premier par ordre de slug (`Domains.placement`)."""
    domains: list[Domain] = []
    for file in _files(root):
        try:
            domains.append(parse_domain(file.stem, file.read_text(encoding="utf-8"))[0])
        except (DomainError, OSError, UnicodeDecodeError):
            continue
    return Domains(tuple(domains)).placement()


def with_domains(
    root: Path, items: list[dict[str, Any]], kind: str, id_field: str
) -> list[dict[str, Any]]:
    """Les éléments d'une liste (modèles, séquences, processus, décisions), chacun avec son
    domaine (`domain` : slug, ou None s'il n'est rangé nulle part)."""
    placed = domain_placement(root)
    return [{**item, "domain": placed.get(Reference(kind, str(item[id_field])))} for item in items]
