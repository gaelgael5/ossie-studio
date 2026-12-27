"""Les règles de validation par type de document (ticket d7139b17), appliquées par les
passes de la file (`passes.py`).

Gael : « La validation dépend en premier du type de document. On valide le document,
les références et les règles entre fichiers. » Chaque type de document déclare ses
règles dans le registre (`mcp_surface/document_types.py`, `RuleDeclaration` : nom,
portée, niveau). Ce module les applique :

- **document seul** (`document_findings`) : le fichier lisible (`parseable`), la
  description d'un dataset (`dataset_description`) ; résultat réutilisé pour la même
  empreinte (et la même version des règles, `RULES_VERSION`) ;
- **références** (`reference_findings`) : chaque identité citée (références sortantes
  de l'index) existe dans la vue ;
- **entre fichiers** : les règles de la publication d'avant, lancées sur la vue
  (`drafts.validation.run_rules` : manifestes, `$ref` des schémas, assets orphelins,
  gouvernance, domaines), plus la cartographie (`CartoRule`), les référentiels
  (`ReferentielRule`), les imports (`imports.rules.ImportRule`) et les
  avertissements sur les assets (`sources.asset_rules.AssetChecksRule`, ticket
  108a4a81), l'espace Documentation (`documentation.rules.DocumentationRule`, ticket
  e00feca5) et les thèmes (`themes.rules.ThemeRule`, ticket 12843b76), rangées par type
  de document.

**Niveau** (`level_for`) : le niveau déclaré pour le type du fichier est le plus haut
que la règle peut donner. Un fichier que le registre ne connaît pas (déclaration
d'import, fichier d'extension d'un type…) garde le niveau de la règle. Raw n'est plus
validé (epic « Raw hors du dépôt de travail », ticket 1e5b3664) : il vit en base, hors
de l'index ; un `sources/<source>/raw/` resté dans un dépôt n'y entre pas
(`service.indexable`) et ne produit aucune entrée.

**Règle d'or** (côté publication, `drafts/preparation.py`) : un problème bloquant
bloque, qu'il soit dans le brouillon ou non, qu'il ait existé avant ou non.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.decision import (
    decision_path,
    list_decisions,
    misnamed_decision_files,
    read_decision,
)
from ossie_studio.cartographie.diagram import (
    CLEANED_ON_OPEN,
    diagram_path,
    list_diagrams,
    misnamed_diagram_files,
    read_diagram,
)
from ossie_studio.cartographie.diagram import WARNINGS as DIAGRAM_WARNINGS
from ossie_studio.cartographie.errors import Problem as CartoProblem
from ossie_studio.cartographie.file_keys import FILE_NAME_INVALID
from ossie_studio.cartographie.model import type_keyword_problems
from ossie_studio.cartographie.process import (
    list_processes,
    misnamed_process_files,
    process_path,
    read_process,
)
from ossie_studio.cartographie.sequence import (
    list_sequences,
    misnamed_sequence_files,
    read_sequence,
    sequence_path,
)
from ossie_studio.cartographie.sequence_icons import (
    PARTICIPANT_ICON_UNKNOWN,
    TYPE_ICON_UNKNOWN,
    read_icon_catalog,
    sequence_drawing_problems,
    space_drawing_problems,
)
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.doc_index.extract import ANY_TYPE
from ossie_studio.doc_index.store import IndexedRow
from ossie_studio.documentation.rules import DocumentationRule
from ossie_studio.drafts.validation import (
    RULE_CRASHED,
    RULE_CRASHED_UNLOCATED,
    VALIDATION_RULES,
    Finding,
    Level,
    ParseableRule,
    _digest,
    guarded_file,
)
from ossie_studio.imports.rules import ImportRule
from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.referentiels.constraint_publication import (
    model_publication_problems,
    values_publication_problems,
)
from ossie_studio.referentiels.constraints import TargetIndex
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.model import check_model, model_keyword_problems
from ossie_studio.referentiels.repo import (
    Referentiel,
    list_referentiels,
    model_path,
    read_referentiel,
    values_path,
)
from ossie_studio.referentiels.values import check_values
from ossie_studio.repo_files import DiskFiles
from ossie_studio.sources.asset_rules import AssetChecksRule
from ossie_studio.themes.rules import ThemeRule

# Version des règles du document seul : la changer revalide tous les contenus.
RULES_VERSION = 2

ERROR: Level = "error"
WARNING: Level = "warning"

Problem = dict[str, Any]


@cache
def _declarations() -> dict[str, dict[str, str]]:
    """Type de document → règle → niveau déclaré (lu une fois dans le registre)."""
    # Import local : le registre importe les services de tous les domaines.
    from ossie_studio.mcp_surface.document_types import DOCUMENT_TYPES

    out: dict[str, dict[str, str]] = {}
    for doc_type in DOCUMENT_TYPES:
        out[doc_type.name] = {d.rule: d.level for d in doc_type.validation}
    return out


def _types(documents: list[dict[str, Any]]) -> set[str]:
    return {str(d.get("document_type")) for d in documents if d.get("document_type")}


def declared(rule: str, documents: list[dict[str, Any]]) -> bool:
    """Un des types du fichier déclare cette règle."""
    decls = _declarations()
    return any(rule in decls.get(t, {}) for t in _types(documents))


def level_for(rule: str, level: str, path: str, documents: list[dict[str, Any]]) -> str:
    """Le niveau d'un constat de `rule` (de niveau propre `level`) sur ce fichier."""
    decls = _declarations()
    levels = [decls[t][rule] for t in _types(documents) if rule in decls.get(t, {})]
    if levels and ERROR not in levels:
        return WARNING
    return level


def problem(finding: Finding, path: str, documents: list[dict[str, Any]]) -> Problem:
    """Un constat tel que l'index le range : niveau selon le type de document, règle,
    code, arguments, et le document en cause (pour un lien vers lui)."""
    first = documents[0] if documents else {}
    # Une règle qui a levé (enabler 95c13cb5) bloque quel que soit le niveau que le type
    # du fichier donne à cette règle : un fichier qu'elle ne sait pas lire ne se publie pas.
    crashed = finding.message_code in (RULE_CRASHED, RULE_CRASHED_UNLOCATED)
    return {
        "level": ERROR if crashed else level_for(finding.rule, finding.level, path, documents),
        "rule": finding.rule,
        "code": finding.message_code,
        "args": dict(finding.args),
        "document_type": first.get("document_type"),
        "identity": first.get("identity"),
    }


# --- Le document seul ------------------------------------------------------------------------

_PARSEABLE = ParseableRule()


def _dataset_description(path: str, data: bytes) -> list[Finding]:
    """Gael : « sur un dataset, une description qui manque, c'est problématique »."""
    try:
        doc = load_schema(data)
    except (SchemaReadError, UnicodeDecodeError, ValueError):
        return []
    out = []
    models = doc.get("semantic_model") if isinstance(doc, dict) else None
    for model in models if isinstance(models, list) else []:
        datasets = model.get("datasets") if isinstance(model, dict) else None
        for item in datasets if isinstance(datasets, list) else []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            if not str(item.get("description") or "").strip():
                digest = hashlib.sha256(data).hexdigest()
                out.append(
                    Finding(ERROR, path, "dataset_description", "dataset_description_missing",
                            {"dataset": str(item["name"])}, digest)
                )  # fmt: skip
    return out


def document_findings(path: str, data: bytes, documents: list[dict[str, Any]]) -> list[Finding]:
    """Les constats du document seul (fonction du chemin et du contenu)."""
    out: list[Finding] = []
    readable = _PARSEABLE.check_file(path, data)
    if readable is not None:
        out.append(readable)
    if declared("dataset_description", documents):
        out += _dataset_description(path, data)
    return out


# --- Les références --------------------------------------------------------------------------


def _shown(ref: str) -> tuple[str, str]:
    """(espèce, identité lisible) d'une référence de l'index."""
    kind, _sep, ident = ref.partition(":")
    if kind == "carto_objet" and ident.startswith(f"{ANY_TYPE}/"):
        ident = ident[len(ANY_TYPE) + 1 :]
    return kind, ident


def reference_findings(files: Mapping[str, IndexedRow]) -> list[Finding]:
    """Chaque identité citée par un fichier dont le type déclare `references` existe
    dans la vue (parmi les clés de ses fichiers)."""
    keys: set[str] = set()
    for row in files.values():
        keys.update(row.keys)
    out = []
    for path, row in sorted(files.items()):
        if not declared("references", row.documents):
            continue
        for ref in row.refs:
            if ref in keys:
                continue
            kind, ident = _shown(ref)
            out.append(
                Finding(ERROR, path, "references", "reference_unknown",
                        {"kind": kind, "ref": ident}, row.blob)
            )  # fmt: skip
    return out


# --- Entre fichiers : cartographie et référentiels ----------------------------------------------

# Ce que la cartographie signale sans bloquer : une valeur absente du référentiel lié
# (ticket 43478978 : « seulement signalé »), un lien cassé vers un référentiel.
# Une relation Flux qui cite un contrat inconnu ou une opération absente (ticket
# 38b57b11) : signalée, la publication avertit sans bloquer.
_CARTO_WARNINGS = (
    "property_referentiel_unknown",
    "type_extend_orphan",
    "flow_contract_unknown",
    "flow_operation_unknown",
    # Le fichier cité d'un contrat de fichiers, disparu de toutes ses versions (ticket
    # 9d0054a7) : signalé de même.
    "flow_file_unknown",
    # Le schéma complémentaire cité (ticket 3d6e0c06) : signalé de même.
    "flow_schema_unknown",
    "flow_schema_operation_mismatch",
    "flow_schema_version_unknown",
    # Une entrée d'annexe d'une séquence sans item du diagramme : gardée, sans effet.
    "sequence_item_orphan",
    # Liens d'un objet (ticket 0318d40d) : dataset ou page de documentation introuvable,
    # annexe de liens sans objet. Signalés comme les contrats cassés.
    "object_link_dataset_unknown",
    "object_link_document_unknown",
    "object_links_orphan",
    # Icônes et écart des séquences (feature b5d89076) : une icône citée absente du
    # catalogue (le participant ou le type n'en montre pas), un écart invalide (le niveau
    # au-dessus s'applique), un réglage illisible (42 s'applique), un `x-sequence-icon` qui
    # n'est pas un nom d'icône (le type n'en propose pas). Le dessin reste possible.
    PARTICIPANT_ICON_UNKNOWN,
    TYPE_ICON_UNKNOWN,
    "type_sequence_icon_invalid",
    "sequence_gap_invalid",
    "sequence_settings_unreadable",
)
# Les fichiers du dossier des icônes écartés du catalogue (SVG refusé par les règles de
# l'enabler 45ff9e2d, nom inattendu) : signalés de même, jamais supprimés.
_CARTO_WARNING_PREFIXES = ("referentiel_link_", "sequence_icon_")
# Déjà une référence cassée (`references`, références sortantes de l'index) : une
# extrémité de relation, un document, des règles ou un graphique cités par un modèle,
# un objet cité par un processus ou une décision DMN, introuvables.
_CARTO_SKIPPED = (
    "relation_endpoint_unknown",
    "model_document_missing",
    "rules_missing",
    "graphic_missing",
    "process_reference_unknown",
    "decision_reference_unknown",
)
# Ce qu'un modèle signale sans bloquer (ticket 8b97e443) : une entrée du graphique qui
# ne correspond à rien (ignorée), un document gardé que plus rien n'affiche (retiré à
# l'ouverture).
_MODEL_WARNINGS = DIAGRAM_WARNINGS | CLEANED_ON_OPEN
_ALL_CARTO_WARNINGS = frozenset(_CARTO_WARNINGS) | _MODEL_WARNINGS


class CartoRule:
    """Le validateur de la cartographie : types et objets (schéma du type, relation
    permise par les règles effectives du type source, clés en double…), puis, avec le
    même espace lu, les modèles (fichier, règles, graphique), les processus BPMN
    (ticket 8b97e443 ; sans le contrôle XSD, trop lourd pour chaque passe) et les
    décisions DMN (ticket c68594d6), puis les diagrammes de séquence (ticket b81d7bf6 : le
    Mermaid lu par le parseur du paquet urban-sequence, les références de l'annexe, que
    la règle des références de l'index ne contrôle pas pour une séquence). Un fichier
    de règles partagé par plusieurs modèles ne donne qu'une ligne par problème."""

    name = "carto"

    def check(self, view: Path) -> list[Finding]:
        space = read_cartographie(view)
        # Faille H5 : les mots-clés refusés depuis, sans effet à la validation des objets,
        # ne refusent que la réécriture du type ; signalés ici sans bloquer.
        keywords = {p for ctype in space.types.values() for p in type_keyword_problems(ctype)}
        problems = list(space.problems) + sorted(keywords)
        # Défaut D7 : un fichier de diagramme dont le nom ne donne pas de clé est écarté
        # des lectures ; il est nommé ici. Chaque diagramme est lu sous garde (enabler
        # 95c13cb5) : une exception le nomme, les autres sont lus.
        files = DiskFiles(view)
        for misnamed in (
            misnamed_diagram_files,
            misnamed_process_files,
            misnamed_decision_files,
            misnamed_sequence_files,
        ):
            problems += [CartoProblem(rel, FILE_NAME_INVALID) for rel in misnamed(files)]
        for slug in list_diagrams(view):
            with guarded_file(diagram_path(slug)):
                problems += read_diagram(view, slug, space=space).problems
        for key in list_processes(view):
            with guarded_file(process_path(key)):
                problems += read_process(view, key, space=space).problems
        # Les décisions DMN (ticket c68594d6), lues comme les processus.
        for key in list_decisions(view):
            with guarded_file(decision_path(key)):
                problems += read_decision(view, key, space=space).problems
        # Les diagrammes de séquence (epic « Cartographie — diagrammes de séquence »), puis
        # leurs icônes et leur écart (feature b5d89076), contre le catalogue lu une fois.
        catalog = read_icon_catalog(view)
        problems += space_drawing_problems(view, catalog, space.types)
        for key in list_sequences(view):
            with guarded_file(sequence_path(key)):
                read = read_sequence(view, key, space=space)
                problems += read.problems
                if read.sequence is not None:
                    problems += sequence_drawing_problems(key, read.sequence.annex, catalog)
        out: list[Finding] = []
        seen: set[tuple[str, str, str, str]] = set()
        for p in problems:
            if p.code in _CARTO_SKIPPED or (p.path, p.code, p.detail, p.field) in seen:
                continue
            seen.add((p.path, p.code, p.detail, p.field))
            warning = (
                p.code in _ALL_CARTO_WARNINGS
                or p.code.startswith(_CARTO_WARNING_PREFIXES)
                or p in keywords
            )
            args = {k: v for k, v in (("detail", p.detail), ("field", p.field)) if v}
            out.append(
                Finding(WARNING if warning else ERROR, p.path, self.name, p.code, args,
                        _digest(view / p.path))
            )  # fmt: skip
        return out


class ReferentielRule:
    """Le validateur des référentiels : le modèle, puis les valeurs contre lui, puis la
    cohérence des contraintes entre référentiels (ticket 6ee89aff) : les référentiels
    visés par le modèle, et chaque valeur d'un champ contraint parmi les clés du
    référentiel visé, **dans la même vue** (brouillon de la personne compris).

    Chaque référentiel est lu une fois, avant toute vérification ; les contraintes se
    vérifient contre ces lectures (`TargetIndex.of_read`), jamais en relisant le fichier
    du référentiel visé. Condition d'arrêt du ticket : les clés du référentiel visé se
    lisent sans relire les fichiers. Ainsi, supprimer « Premium » de Prestations fait tomber
    le problème sur le fichier des valeurs de Clients, que le brouillon n'a pas touché
    (décision 2 de Gael : la suppression passe, « par contre la publication ne passe pas
    à cause des incohérences »)."""

    name = "referentiel"

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        read: dict[str, Referentiel | None] = {}
        for name in list_referentiels(view):
            try:
                read[name] = read_referentiel(view, name)
            except ReferentielError as exc:
                read[name] = None
                model_rel = model_path(name)
                out.append(Finding(ERROR, model_rel, self.name, exc.code, {"referentiel": name},
                                   _digest(view / model_rel)))  # fmt: skip
        index = TargetIndex.of_read(read)
        for ref in read.values():
            if ref is not None:
                out += self._check_one(view, ref, index)
        return out

    def _check_one(self, view: Path, ref: Referentiel, index: TargetIndex) -> list[Finding]:
        model_rel, values_rel = model_path(ref.name), values_path(ref.name)
        out: list[Finding] = []
        model_problems = check_model(ref.model)
        for p in model_problems:
            out.append(Finding(ERROR, model_rel, self.name, p.code,
                               {"where": p.path, "detail": p.detail},
                               _digest(view / model_rel)))  # fmt: skip
        if model_problems:
            return out
        # Faille H5 : un mot-clé refusé depuis (hors liste, `$ref`, motif hors RE2, valeur
        # hors du méta-schéma) est sans effet à la validation, et le modèle se lit ; seule
        # sa réécriture le refuse. Signalé ici sans bloquer la publication du brouillon.
        for p in model_keyword_problems(ref.model):
            out.append(Finding(WARNING, model_rel, self.name, p.code,
                               {"where": p.path, "detail": p.detail},
                               _digest(view / model_rel)))  # fmt: skip
        # Critère 5 du ticket 6ee89aff : un modèle venu de Git qui vise un référentiel
        # absent ou à clé composée, signalé à l'écran (ticket f3363062), bloque ici.
        for code, args in model_publication_problems(ref.name, ref.model, index):
            out.append(Finding(ERROR, model_rel, self.name, code, args,
                               _digest(view / model_rel)))  # fmt: skip
        for p in check_values(ref.model, ref.values):
            out.append(Finding(ERROR, values_rel, self.name, p.code,
                               {"where": p.path, "detail": p.detail},
                               _digest(view / values_rel)))  # fmt: skip
        # Décision 1 du ticket 6ee89aff (« Bloquer ») : une valeur absente du référentiel
        # visé, qu'elle soit nouvelle ou déjà là.
        for code, args in values_publication_problems(ref.name, ref.model, ref.values, index):
            out.append(Finding(ERROR, values_rel, self.name, code, args,
                               _digest(view / values_rel)))  # fmt: skip
        return out


def register() -> None:
    """Ajoute les règles de la cartographie, des référentiels, des imports, des assets,
    de l'espace Documentation et des thèmes aux règles lancées sur la vue (idempotent)."""
    rules = (
        CartoRule(),
        ReferentielRule(),
        ImportRule(),
        AssetChecksRule(),
        DocumentationRule(),
        ThemeRule(),
    )
    for rule in rules:
        if not any(r.name == rule.name for r in VALIDATION_RULES):
            VALIDATION_RULES.append(rule)


def view_rules() -> list[Any]:
    """Les règles lancées sur la vue entière ; « fichier lisible » se vérifie fichier
    par fichier (document seul)."""
    register()
    return [r for r in VALIDATION_RULES if r.name != _PARSEABLE.name]
