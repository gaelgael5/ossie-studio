"""Règles propres à la gouvernance dans Git.

- **Validation** : les contraintes que garantissait PostgreSQL (unicités, un seul
  schéma principal, champs valides) deviennent des erreurs du journal ; elles
  bloquent la publication quand le brouillon les introduit.
- **Impact** : un asset dépend des tags gouvernés qu'il porte (`x-tags`, à tout
  niveau du schéma) ; une certification se rattache à un tag. Modifier ou
  supprimer l'objet de gouvernance impacte ces assets.

Compléments de la publication (ticket 108a4a81), au niveau **erreur** : une règle de
classification mal formée, ou dont l'effet vise un schéma ou un niveau supprimé ; un
profil de relations mal formé ; un profil cité par le manifeste d'une source mais
inexistant."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.drafts.impacts import DEPENDENCY_RULES
from ossie_studio.drafts.validation import VALIDATION_RULES, Finding, _digest
from ossie_studio.governance.certifications import validate_certification
from ossie_studio.governance.classification_rules import effect_errors, read_classification_rules
from ossie_studio.governance.classifications import validate_level, validate_scheme
from ossie_studio.governance.relation_profiles import (
    all_profiles,
    read_profile_files,
    source_relation_profiles,
)
from ossie_studio.governance.repo import (
    CERTIFICATIONS_DIR,
    CLASSIFICATIONS_DIR,
    TAGS_DIR,
    Scheme,
    cert_path,
    misshapen_fields,
    path_or_none,
    read_certs,
    read_schemes,
    read_tags,
    scheme_path,
    tag_path,
)
from ossie_studio.governance.tag_rules import TAG_REMOVALS_FILE, read_tag_rules, removal_errors
from ossie_studio.governance.tags import validate_tag_fields
from ossie_studio.parsers.conventions import SCHEMA_SUFFIX
from ossie_studio.repo_files import DiskFiles
from ossie_studio.sources.asset_files import load_asset
from ossie_studio.sources.paths import MANIFEST_FILENAME, SOURCES_DIR
from ossie_studio.tree_guard import is_plain_file


class GovernanceRule:
    name = "governance"

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []

        def add(rel: str, code: str, **args: str) -> None:
            out.append(Finding("error", rel, self.name, code, args, _digest(view / rel)))

        for tag in read_tags(view):
            # Identifiant écrit à la main inutilisable comme chemin (`A B`, ticket
            # cd5968b4, comme a1f86c01) : le fichier est signalé, la validation continue.
            tag_rel = path_or_none(tag_path, tag.id)
            if tag_rel is None:
                _unsafe_id(view, TAGS_DIR, tag.id, add)
                continue
            rel = tag_rel
            if not (view / rel).is_file():
                add(_tag_file_of(view, tag.id), "tag_id_mismatch", tag=tag.id)
                continue
            for code in validate_tag_fields(tag.id, tag.links, tag.properties):
                add(rel, code)
        seen_tags: dict[str, str] = {}
        seen_slugs: set[str] = set()
        for cert in read_certs(view):
            cert_rel = path_or_none(cert_path, cert.id)
            if cert_rel is None:
                _unsafe_id(view, CERTIFICATIONS_DIR, cert.id, add)
                continue
            rel = cert_rel
            if cert.slug and cert.slug in seen_slugs:
                add(rel, "certification_slug_duplicate", slug=cert.slug)
            seen_slugs.add(cert.slug)
            for code in validate_certification(cert.name, cert.rank, cert.tag):
                add(rel, code)
            if cert.tag in seen_tags:
                add(rel, "certification_tag_duplicate", tag=cert.tag)
            seen_tags.setdefault(cert.tag, rel)
        # Règles de tags : une règle invalide ne pose rien et est signalée ici,
        # jamais en faisant échouer l'indexation de l'explorateur.
        for rule_file in read_tag_rules(view):
            for code in rule_file.errors:
                add(rule_file.rel, code)
        for code in removal_errors(view):
            add(TAG_REMOVALS_FILE, code)
        schemes = []
        for scheme in read_schemes(view):
            if path_or_none(scheme_path, scheme.id) is None:
                _unsafe_id(view, CLASSIFICATIONS_DIR, scheme.id, add)
            else:
                schemes.append(scheme)
        primaries = [s for s in schemes if s.is_primary]
        if len(primaries) > 1:
            for scheme in primaries:
                add(scheme_path(scheme.id), "classification_primary_duplicate")
        for scheme in schemes:
            rel = scheme_path(scheme.id)
            for code in validate_scheme(scheme.name, scheme.multi_value, scheme.is_primary):
                add(rel, code)
            names: set[str] = set()
            shorts: set[str] = set()
            for level in scheme.levels:
                for code in validate_level(level.name, level.short_name):
                    add(rel, code, level=level.name)
                if level.name in names:
                    add(rel, "level_name_duplicate", level=level.name)
                if level.short_name and level.short_name in shorts:
                    add(rel, "level_short_name_duplicate", level=level.short_name)
                names.add(level.name)
                shorts.add(level.short_name)
        self._rules_and_profiles(view, schemes, add)
        # Défaut D4 : un champ écrit à la main avec un mauvais type (`links` en liste,
        # `levels: 3`) est lu comme vide ; le fichier est nommé ici.
        for rel, key in misshapen_fields(DiskFiles(view)):
            add(rel, "governance_field_type_invalid", field=key)
        return out

    @staticmethod
    def _rules_and_profiles(view: Path, schemes: list[Scheme], add: Callable[..., None]) -> None:
        """Règles de classification et profils de relations (ticket 108a4a81)."""
        for rule_file in read_classification_rules(view):
            for code in rule_file.errors:
                add(rule_file.rel, code)
            if rule_file.rule is not None:
                for code in effect_errors(rule_file.rule, schemes):
                    add(rule_file.rel, code, scheme=rule_file.rule.scheme)
        for profile_file in read_profile_files(view):
            for code in profile_file.errors:
                add(profile_file.rel, code)
        known = set(all_profiles(view))
        base = view / SOURCES_DIR
        for manifest in sorted(base.glob(f"*/{MANIFEST_FILENAME}")) if base.is_dir() else []:
            # Ticket 2850728e, constat 3 : le glob traverse un dossier de source lié ; un
            # manifeste atteint par un lien désigne un fichier du serveur, jamais lu.
            if not is_plain_file(view, manifest):
                continue
            slug = manifest.parent.name
            for profile in source_relation_profiles(view, slug):
                if profile not in known:
                    rel = manifest.relative_to(view).as_posix()
                    add(rel, "relation_profile_unknown", profile=profile)


def _unsafe_id(view: Path, directory: str, value: str, add: Callable[..., None]) -> None:
    """Ticket a1f86c01 : signale le fichier qui déclare un identifiant inutilisable comme
    nom de fichier (`a/b`) ; l'objet est écarté des autres contrôles, qui continuent."""
    add(_file_declaring(view, directory, value), "governance_id_invalid", id=value)


def _file_declaring(view: Path, directory: str, value: str) -> str:
    """Le fichier de `directory` qui déclare l'identifiant `value` (le modèle n'en garde
    pas le chemin), avec la règle des lecteurs : la clé `id`, sinon le nom du fichier ;
    à défaut, le dossier lui-même. Ticket 2850728e, constat 3 : la liste et la lecture
    passent par `DiskFiles`, qui ne suit aucun lien symbolique (un fichier lié n'est ni
    lu ni désigné)."""
    files = DiskFiles(view)
    for rel in files.files_in(directory, ".yaml", recursive=True):
        try:
            data = yaml.safe_load(files.read_text(rel))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            # Ticket cd5968b4, comme cd2326e5 : un fichier illisible est nommé par la
            # règle « fichier lisible » ; ici il est passé, la recherche continue.
            continue
        # Ticket 29c0e047 : sans clé `id`, un tag a pour identifiant son chemin sous
        # `governance/tags/` (hiérarchie par « / », `repo.tags_from`), pas son seul nom de
        # fichier ; sinon un tag rangé dans un sous-dossier n'était jamais retrouvé.
        inner = rel[len(directory) + 1 : -5]
        default = inner if directory == TAGS_DIR else inner.rsplit("/", 1)[-1]
        if isinstance(data, dict) and str(data.get("id") or default) == value:
            return rel
    return directory


def _tag_file_of(view: Path, tag_id: str) -> str:
    """Le fichier qui déclare le tag `tag_id`, sinon le dossier des tags. Ticket 29c0e047 :
    la clé `id` lue, comparée exactement ; la recherche par sous-chaîne dans le texte
    rattachait `rgpd` au fichier de `rgpd-sensible`, et se repliait sur
    `governance/tags/<id>.yaml`, un fichier qui n'existe pas."""
    return _file_declaring(view, TAGS_DIR, tag_id)


def _tags_in(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for tag in node.get("x-tags") or []:
            if isinstance(tag, str):
                yield tag
        for value in node.values():
            yield from _tags_in(value)
    elif isinstance(node, list):
        for item in node:
            yield from _tags_in(item)


class GovernanceAssetsRule:
    """Asset → tags gouvernés qu'il porte (et certifications de ces tags)."""

    name = "governance_assets"

    def dependents(self, view: Path, changed: set[str]) -> dict[str, set[str]]:
        changed_tags: dict[str, str] = {}
        for path in changed:
            if path.startswith(f"{TAGS_DIR}/") and path.endswith(".yaml"):
                changed_tags[path[len(TAGS_DIR) + 1 : -5]] = path
        if any(p.startswith(f"{CERTIFICATIONS_DIR}/") for p in changed):
            for cert in read_certs(view):
                # Identifiant inutilisable (ticket a1f86c01) : signalé par la validation.
                rel = path_or_none(cert_path, cert.id)
                if rel is not None and rel in changed:
                    changed_tags.setdefault(cert.tag, rel)
        if not changed_tags:
            return {}
        out: dict[str, set[str]] = {}
        for file in (view / "sources").glob(f"*/assets/*{SCHEMA_SUFFIX}"):
            # Ticket e0083d39 : le glob traverse les liens symboliques (fichier ou dossier
            # parent) ; un asset atteint ainsi compte comme absent (`tree_guard`).
            if not is_plain_file(view, file):
                continue
            try:
                # Les tags d'un asset sont dans son `.extend.yaml` (ticket
                # 7a284e55) : lecture par la frontière commune des assets.
                data = load_asset(file)
            except (OSError, ValueError):
                continue
            used = set(_tags_in(data)) & set(changed_tags)
            if used:
                rel = file.relative_to(view).as_posix()
                out[rel] = {changed_tags[t] for t in used}
        return out


def register() -> None:
    """Ajoute les règles de gouvernance aux listes du brouillon (idempotent)."""
    if not any(isinstance(r, GovernanceRule) for r in VALIDATION_RULES):
        VALIDATION_RULES.append(GovernanceRule())
    if not any(isinstance(r, GovernanceAssetsRule) for r in DEPENDENCY_RULES):
        DEPENDENCY_RULES.append(GovernanceAssetsRule())


register()

__all__ = ["CLASSIFICATIONS_DIR", "GovernanceAssetsRule", "GovernanceRule", "register"]
