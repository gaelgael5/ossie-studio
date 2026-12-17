"""Préréglages de nommage des contrats (ticket docflow 369cfbd2, epic 88e9bd66).

Gael, 17/12/2026 : « Dans ce nouvel onglet tu vas ajouter la possibilité de pouvoir créer
un pré-reglage. » Un préréglage est une règle de nommage (`contract_naming.NamingRule`)
avec un nom, rangée dans le dépôt de l'espace et versionnée comme les sources. Une source
le **référence** (`contract_naming: {preset: <slug>}`), elle ne le recopie pas : décision
de Gael, le modifier change le nommage de toutes les sources qui l'utilisent.

Emplacement : `sources/<slug>.naming.yaml`, un fichier par préréglage (deux personnes
qui touchent deux préréglages ne se gênent pas à la fusion), à côté des manifestes.
Un fichier à la racine de `sources/`, et non un dossier comme `sources/_nommage/` :
tout dossier de `sources/` est lu comme une source (liste, index, curation, publication),
un dossier de préréglages y serait apparu en source sans manifeste. Un fichier n'y est
lu par rien de tout cela, et son nom a un point qu'aucun slug de source n'a : pas de
collision possible avec une source.

Format :

    label: Contrôleurs
    template: "{titre}"
    remove_words: [ApiController, Controller]
    key_template: "{dossier:2}-{titre}"   # facultatif (ticket 9b83d39f)
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.repo_files import DiskFiles, Files, IndexTexts, RepoFiles, text_facts
from ossie_studio.roundtrip import write_yaml
from ossie_studio.sources.contract_naming import NamingRule, preset_of, validate_naming
from ossie_studio.sources.paths import SOURCES_DIR, is_valid_source_slug
from ossie_studio.tree_guard import plain_path

PRESET_SUFFIX = ".naming.yaml"
# Le fait de l'index qui garde le texte d'un préréglage : l'aperçu et l'exposition lisent
# les préréglages dans l'index, comme les manifestes (`contract_catalog`).
PRESET_TEXT_FACT = "naming_preset"
_KEYS = {"label", "template", "remove_words", "key_template"}


@dataclass(frozen=True)
class NamingPreset:
    slug: str
    label: str
    rule: NamingRule


@dataclass(frozen=True)
class PresetFile:
    """Un fichier de préréglage : le préréglage lu, ou les motifs du refus."""

    slug: str
    path: str
    preset: NamingPreset | None
    errors: tuple[str, ...]


def preset_path(slug: str) -> str:
    """Le chemin d'un préréglage ; ValueError si le slug n'est pas valable (aucun chemin
    n'est construit depuis une saisie non validée)."""
    if not is_valid_source_slug(slug):
        raise ValueError("slug_invalid")
    return f"{SOURCES_DIR}/{slug}{PRESET_SUFFIX}"


def preset_slug_of(path: str) -> str | None:
    """Le slug du préréglage rangé à `path` (chemin depuis la racine), ou None."""
    folder, sep, name = path.partition("/")
    if not sep or folder != SOURCES_DIR or "/" in name or not name.endswith(PRESET_SUFFIX):
        return None
    slug = name[: -len(PRESET_SUFFIX)]
    return slug if is_valid_source_slug(slug) else None


def parse_preset(slug: str, data: Any) -> tuple[NamingPreset | None, list[str]]:
    """Le préréglage d'un document YAML lu, ou les champs fautifs. Le gabarit est
    obligatoire : un préréglage sans gabarit ne nommerait rien (même règle qu'une source,
    où un gabarit vide veut dire « pas de règle »)."""
    if not isinstance(data, dict):
        return None, ["contract_naming_preset_invalid"]
    errors = [f"unknown_key:{k}" for k in sorted(set(data) - _KEYS, key=str)]
    label = data.get("label", "")
    if not isinstance(label, str):
        errors.append("contract_naming_preset_label_invalid")
    rule_part = {k: data[k] for k in ("template", "remove_words", "key_template") if k in data}
    errors += validate_naming(rule_part)
    template = str(data.get("template") or "").strip()
    if not template and "contract_naming_invalid" not in errors:
        errors.append("contract_naming_template_missing")
    if errors:
        return None, errors
    words = tuple(w.strip() for w in data.get("remove_words") or [] if w.strip())
    key_template = str(data.get("key_template") or "").strip()
    rule = NamingRule(template, words, key_template)
    return NamingPreset(slug, str(label).strip() or slug, rule), []


def preset_document(preset: NamingPreset) -> dict[str, Any]:
    return {"label": preset.label, **preset.rule.to_mapping()}


def preset_files_from(files: RepoFiles) -> list[PresetFile]:
    """Les préréglages de l'espace, lus par `files` (copie de travail ou index), triés
    par slug."""
    out: list[PresetFile] = []
    for rel in files.files_in(SOURCES_DIR, PRESET_SUFFIX, recursive=False):
        slug = preset_slug_of(rel)
        if slug is None:
            continue  # nom qui n'est pas un slug : jamais écrit par Ossie, ignoré
        try:
            data = yaml.safe_load(files.read_text(rel))
        except (OSError, LookupError, UnicodeDecodeError, yaml.YAMLError):
            out.append(PresetFile(slug, rel, None, ("contract_naming_preset_unreadable",)))
            continue
        preset, errors = parse_preset(slug, data)
        out.append(PresetFile(slug, rel, preset, tuple(errors)))
    return out


def read_preset_files(root: Path) -> list[PresetFile]:
    return preset_files_from(DiskFiles(root))


def presets_from(files: RepoFiles) -> dict[str, NamingRule]:
    """slug → règle, pour `contract_naming.effective_rule`. Un préréglage illisible n'y
    est pas : la source qui le référence revient à la proposition actuelle."""
    return {f.slug: f.preset.rule for f in preset_files_from(files) if f.preset is not None}


def presets_in_index(files: Files) -> dict[str, NamingRule]:
    """`presets_from` sur les fichiers d'une vue de l'index (faits sous `sources/`)."""
    return presets_from(IndexTexts(files, PRESET_TEXT_FACT))


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """Le texte d'un préréglage, gardé par l'index (`sources/raw_facts.file_facts`)."""
    return text_facts(PRESET_TEXT_FACT, data) if preset_slug_of(path) is not None else None


def write_preset(root: Path, preset: NamingPreset) -> None:
    target = plain_path(root, root / preset_path(preset.slug))
    target.parent.mkdir(parents=True, exist_ok=True)
    write_yaml(target, preset_document(preset))


def delete_preset(root: Path, slug: str) -> bool:
    target = plain_path(root, root / preset_path(slug))
    if not target.is_file():
        return False
    target.unlink()
    return True


def preset_users(sources: Iterable[tuple[str, Mapping[str, Any] | None]], slug: str) -> list[str]:
    """Les sources (slug, section `contract_naming`) qui référencent le préréglage."""
    return sorted(source for source, naming in sources if preset_of(naming) == slug)
