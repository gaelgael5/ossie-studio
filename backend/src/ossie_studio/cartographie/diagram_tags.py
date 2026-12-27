"""Tags gouvernés d'un modèle ArchiMate et d'une séquence (epic 6f1f8d13, ticket ee5256c9),
d'un processus BPMN et d'une décision DMN (ticket 7658c23f).
Gael, 19/12/2026 : « est ce qu'il y a possibilité de taguer les documents ? à vocation d'être
indexé pour être recherché ».

Mêmes règles que les tags des objets (`object_tags`), dont ce module reprend le vocabulaire
et le contrôle :
- vocabulaire de la Gouvernance de la vue, pas d'étiquette libre ; refus nommé
  (`diagram_tag_unknown`, `diagram_tag_invalid`), rien n'est écrit ;
- rangés **dans le fichier** : clé `tags` du modèle, clé `tags` de l'annexe de la séquence,
  à côté de la description (un fichier existant la reçoit à sa fin, aller-retour) ;
  `urban:tags` dans les `extensionElements` du processus ou de la décision (`xml_text`) ;
  aucun tag : la clé, ou le conteneur, disparaît ;
- un tag sorti du vocabulaire depuis est signalé (`known` faux), pas retiré ;
- seule la route des tags (et l'agent qui les donne) les change : enregistrer le dessin, un
  import ou un agent qui ne les donne pas les garde (`diagram.save_diagram`,
  `sequence._with_current_pointers`, `process.save_process`, `decision.save_decision`).

Écart voulu avec les objets : un tag déjà posé reste accepté même s'il a quitté le
vocabulaire. Sans cela, retirer un autre tag (la liste entière est renvoyée) serait refusé à
cause de lui, et l'agent qui réécrit le diagramme tel qu'il l'a lu aussi.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from ossie_studio.cartographie import decision as carto_decision
from ossie_studio.cartographie import process as carto_process
from ossie_studio.cartographie.diagram import diagram_path, dump_diagram, parse_diagram
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.governed_tags import file_vocabulary, resolve_tags, tags_payload
from ossie_studio.cartographie.model import is_valid_key
from ossie_studio.cartographie.sequence import (
    annex_path,
    annex_tags,
    read_annex,
    sequence_path,
    with_tags,
)
from ossie_studio.roundtrip import dump_yaml, write_document
from ossie_studio.slugs import is_valid_slug
from ossie_studio.tree_guard import plain_path


def checked_tags(
    vocabulary: Iterable[str], wanted: Iterable[str], current: Iterable[str]
) -> tuple[str, ...]:
    """Les tags à ranger : du vocabulaire, ou déjà posés (voir l'en-tête). Lève
    CartographieError `diagram_tag_invalid` ou `diagram_tag_unknown`."""
    return resolve_tags([*vocabulary, *current], wanted, subject="diagram")


# --- Modèle ArchiMate ---------------------------------------------------------------------


def _model_file(root: Path, slug: str) -> Path:
    # Le slug vient de l'URL : validé avant d'en faire un chemin.
    if not is_valid_slug(slug) or not (root / diagram_path(slug)).is_file():
        raise CartographieError("model_not_found", status=404, slug=slug)
    return root / diagram_path(slug)


def _read_model_text(file: Path) -> str:
    """Le texte du modèle ; des octets qui ne sont pas de l'UTF-8 sont un modèle illisible
    (`model_unreadable`, comme un YAML faux), pas une erreur du serveur (ticket D1)."""
    try:
        return file.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise CartographieError("model_unreadable", detail=str(exc)) from None


def file_model_tags(root: Path, slug: str) -> dict[str, Any]:
    """Les tags du modèle et le vocabulaire (section « Tags » de ses propriétés). Un modèle
    illisible est refusé (`model_unreadable`, `model_invalid`)."""
    text = _read_model_text(_model_file(root, slug))
    return tags_payload(file_vocabulary(root), parse_diagram(text, diagram_path(slug)).tags or ())


def file_save_model_tags(root: Path, slug: str, wanted: list[str]) -> dict[str, Any]:
    """Remplace les tags du modèle (liste entière ; vide : la clé disparaît du fichier).

    N'écrit que le fichier du modèle, sans repasser par `save_diagram` : comme pour un objet,
    poser un tag ne doit pas être refusé parce qu'un objet retenu a disparu depuis ; ce
    problème reste signalé à l'ouverture du modèle. Un modèle illisible est refusé
    (`model_unreadable`, `model_invalid`) : on ne réécrit pas un fichier qu'on ne sait pas lire."""
    file = _model_file(root, slug)
    diagram = parse_diagram(_read_model_text(file), diagram_path(slug))
    vocabulary = file_vocabulary(root)
    updated = replace(diagram, tags=checked_tags(vocabulary, wanted, diagram.tags or ()))
    # Aller-retour : seule la ligne des tags bouge dans un fichier écrit à la main.
    write_document(plain_path(root, file), updated.document(), lambda _d: dump_diagram(updated))
    return tags_payload(vocabulary, updated.tags or ())


# --- Séquence -----------------------------------------------------------------------------


def _require_sequence(root: Path, key: str) -> None:
    if not is_valid_key(key) or not (root / sequence_path(key)).is_file():
        raise CartographieError("sequence_not_found", status=404, key=key)


def file_sequence_tags(root: Path, key: str) -> dict[str, Any]:
    """Les tags de la séquence et le vocabulaire."""
    _require_sequence(root, key)
    return tags_payload(file_vocabulary(root), annex_tags(read_annex(root, key)))


def file_save_sequence_tags(root: Path, key: str, wanted: list[str]) -> dict[str, Any]:
    """Remplace les tags de la séquence : seule la clé `tags` de l'annexe change, le Mermaid
    n'est pas touché (comme le rattachement). Une annexe illisible est refusée
    (`sequence_annex_unreadable`)."""
    _require_sequence(root, key)
    annex = read_annex(root, key)
    vocabulary = file_vocabulary(root)
    tags = checked_tags(vocabulary, wanted, annex_tags(annex))
    updated = with_tags(annex, tags)
    if updated != annex:
        # Règle de sécurité (ticket cfe61975) : jamais à travers un lien symbolique du dépôt.
        file = plain_path(root, root / annex_path(key))
        file.parent.mkdir(parents=True, exist_ok=True)
        write_document(file, updated, dump_yaml)
    return tags_payload(vocabulary, tags)


# --- Processus BPMN et décision DMN (ticket 7658c23f) -----------------------------------------


def _xml_file(root: Path, path: str, key: str, missing: str) -> Path:
    # La clé vient de l'URL : validée avant d'en faire un chemin.
    if not is_valid_key(key) or not (root / path).is_file():
        raise CartographieError(missing, status=404, key=key)
    return root / path


def file_process_tags(root: Path, key: str) -> dict[str, Any]:
    """Les tags du processus et le vocabulaire. Un fichier illisible est refusé avec son
    code (`process_unreadable`, `process_not_bpmn`)."""
    file = _xml_file(root, carto_process.process_path(key), key, "process_not_found")
    process = carto_process.parse_process(file.read_text(encoding="utf-8"))
    return tags_payload(file_vocabulary(root), process.tags or ())


def file_save_process_tags(root: Path, key: str, wanted: list[str]) -> dict[str, Any]:
    """Remplace les tags du processus : seul leur conteneur change dans le fichier.

    N'écrit que ce conteneur, sans repasser par `save_process` (comme pour un modèle) :
    poser un tag ne doit pas être refusé parce qu'une référence a disparu depuis ; ce
    problème reste signalé à l'ouverture. Le conteneur est admis par le schéma BPMN 2.0
    (`xsd:any`) : le fichier reste conforme."""
    file = _xml_file(root, carto_process.process_path(key), key, "process_not_found")
    text = file.read_text(encoding="utf-8")
    current = carto_process.parse_process(text).tags or ()
    vocabulary = file_vocabulary(root)
    tags = checked_tags(vocabulary, wanted, current)
    updated = carto_process.with_tags(text, tags)
    if updated != text:
        # Règle de sécurité (ticket cfe61975) : jamais à travers un lien symbolique du dépôt.
        plain_path(root, file).write_text(updated, encoding="utf-8")
    return tags_payload(vocabulary, tags)


def file_decision_tags(root: Path, key: str) -> dict[str, Any]:
    """Les tags de la décision et le vocabulaire."""
    file = _xml_file(root, carto_decision.decision_path(key), key, "decision_not_found")
    decision = carto_decision.parse_decision(file.read_text(encoding="utf-8"))
    return tags_payload(file_vocabulary(root), decision.tags or ())


def file_save_decision_tags(root: Path, key: str, wanted: list[str]) -> dict[str, Any]:
    """Remplace les tags de la décision : seul leur conteneur change (comme un processus)."""
    file = _xml_file(root, carto_decision.decision_path(key), key, "decision_not_found")
    text = file.read_text(encoding="utf-8")
    current = carto_decision.parse_decision(text).tags or ()
    vocabulary = file_vocabulary(root)
    tags = checked_tags(vocabulary, wanted, current)
    updated = carto_decision.with_tags(text, tags)
    if updated != text:
        plain_path(root, file).write_text(updated, encoding="utf-8")
    return tags_payload(vocabulary, tags)
