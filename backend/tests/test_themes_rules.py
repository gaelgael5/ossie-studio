"""La règle de publication des thèmes (ticket docflow 12843b76, epic « Thèmes — des
répertoires thématiques de raccourcis vers la cartographie et la documentation ») : une
référence cassée — l'élément a été supprimé ailleurs — est signalée à la validation du
brouillon, comme une référence Flux → contrats (avertissement, sans bloquer) ; ce qui
bloque la publication, et ce qui est seulement signalé."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.doc_index.extract import index_file
from ossie_studio.doc_index.rules import level_for, view_rules
from ossie_studio.documentation.format import Origin, dump_annex, dump_link, move_document
from ossie_studio.drafts.validation import Finding, ParseableRule, run_rules
from ossie_studio.mcp_surface.document_reads import resolve_document_type
from ossie_studio.themes.format import (
    CARTO_MODEL,
    CARTO_OBJECT,
    DECISION,
    DOCUMENTATION,
    PROCESS,
    SEQUENCE,
    Reference,
    add_references,
    create_theme,
    read_theme,
    remove_reference,
    save_local_document,
)
from ossie_studio.themes.rules import REFERENCE_BROKEN, WARNINGS, ThemeRule

SLUG = "parcours-client"
MANIFEST = f"themes/{SLUG}/manifest.yaml"
RULE = ThemeRule()

CRM = Reference(CARTO_OBJECT, "application/APP-CRM")
VUE = Reference(CARTO_MODEL, "vue-client")
COMMANDE = Reference(SEQUENCE, "SEQ-COMMANDE")
PRISE = Reference(PROCESS, "PRC-PRISE-COMMANDE")
REMISE = Reference(DECISION, "DMN-REMISE")
GUIDE = Reference(DOCUMENTATION, "architecture/guide")

# Chaque élément vit à son emplacement habituel.
ELEMENTS: dict[Reference, tuple[str, str]] = {
    CRM: (
        "cartographie/objets/application/app-crm.yaml",
        "cle: APP-CRM\ntype: application\nnom: CRM\n",
    ),
    VUE: ("cartographie/modeles/vue-client.modele.yaml", "id: vue-client\nnom: Vue client\n"),
    COMMANDE: ("cartographie/sequences/seq-commande.mmd", "sequenceDiagram\n  A->>B: commande\n"),
    PRISE: ("cartographie/processus/prc-prise-commande.bpmn", "<definitions/>\n"),
    REMISE: ("cartographie/decisions/dmn-remise.dmn", "<definitions/>\n"),
    GUIDE: ("documentation/architecture/guide.md", "# Guide d'architecture\n"),
}
ALL = tuple(ELEMENTS)


def _put(root: Path, rel: str, data: str | bytes) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data.encode() if isinstance(data, str) else data)


def _theme(root: Path) -> None:
    """Un thème qui référence un élément de chaque type."""
    for path, content in ELEMENTS.values():
        _put(root, path, content)
    create_theme(root, SLUG, "Parcours client")
    add_references(root, SLUG, ALL)


def _shown(findings: list[Finding]) -> list[tuple[str, str, str]]:
    assert all(f.rule == "themes" and f.fingerprint for f in findings)
    return sorted((f.path.removeprefix("themes/"), f.message_code, f.level) for f in findings)


def test_un_espace_sain_ne_signale_rien(tmp_path: Path) -> None:
    assert RULE.check(tmp_path) == []  # pas de répertoire `themes/`
    _theme(tmp_path)
    save_local_document(tmp_path, SLUG, "notes", "# Notes\n", create=True)
    create_theme(tmp_path, "vide", "Thème vide")
    assert RULE.check(tmp_path) == []


# --- La référence cassée : signalée, jamais bloquante ---------------------------------------


@pytest.mark.parametrize("gone", ALL, ids=[r.type for r in ALL])
def test_un_element_supprime_ailleurs_est_une_reference_cassee(
    tmp_path: Path, gone: Reference
) -> None:
    """Critère du ticket : supprimer un élément référencé par un thème fait apparaître la
    référence cassée à la validation. Comme une relation Flux vers un contrat disparu : un
    avertissement, sur le manifeste où la référence est écrite."""
    _theme(tmp_path)
    (tmp_path / ELEMENTS[gone][0]).unlink()
    [broken] = RULE.check(tmp_path)
    assert (broken.level, broken.path, broken.rule, broken.message_code) == (
        "warning",
        MANIFEST,
        "themes",
        REFERENCE_BROKEN,
    )
    assert broken.args == {"slug": SLUG, "type": gone.type, "id": gone.id}
    # Rien n'est retiré d'office : le thème reste lisible, la référence y reste.
    theme = read_theme(tmp_path, SLUG)
    assert theme is not None and theme.references == ALL
    # Retirer la référence — le lien — lève le constat.
    remove_reference(tmp_path, SLUG, gone)
    assert RULE.check(tmp_path) == []


def test_un_document_deplace_est_une_reference_cassee(tmp_path: Path) -> None:
    """L'identité d'un document de la Documentation est son chemin : déplacé, il n'est plus
    celui que le thème référence. La validation le signale, rien n'est réparé d'office."""
    _theme(tmp_path)
    (tmp_path / "documentation/archives").mkdir()
    move_document(tmp_path, GUIDE.id, "archives")
    [broken] = RULE.check(tmp_path)
    assert (broken.level, broken.message_code) == ("warning", REFERENCE_BROKEN)
    assert broken.args == {"slug": SLUG, "type": "documentation", "id": "architecture/guide"}


def test_un_objet_dont_la_cle_a_change_est_une_reference_cassee(tmp_path: Path) -> None:
    _theme(tmp_path)
    _put(tmp_path, ELEMENTS[CRM][0], "cle: APP-GRC\ntype: application\nnom: GRC\n")
    assert _shown(RULE.check(tmp_path)) == [(f"{SLUG}/manifest.yaml", REFERENCE_BROKEN, "warning")]


def test_chaque_reference_cassee_a_son_constat_dans_chaque_theme(tmp_path: Path) -> None:
    _theme(tmp_path)
    create_theme(tmp_path, "atelier", "Atelier")
    add_references(tmp_path, "atelier", [CRM, GUIDE])
    for gone in (CRM, GUIDE):
        (tmp_path / ELEMENTS[gone][0]).unlink()
    found = [(f.path, f.args["type"], f.args["id"]) for f in RULE.check(tmp_path)]
    assert sorted(found) == [
        ("themes/atelier/manifest.yaml", "carto_objet", "application/APP-CRM"),
        ("themes/atelier/manifest.yaml", "documentation", "architecture/guide"),
        (MANIFEST, "carto_objet", "application/APP-CRM"),
        (MANIFEST, "documentation", "architecture/guide"),
    ]


def test_une_reference_mal_formee_n_est_signalee_qu_une_fois(tmp_path: Path) -> None:
    """Écrite à la main, de type inconnu ou d'identité mal formée : elle compte parmi les
    cassées du service, mais la règle garde son constat propre — pas deux lignes."""
    _put(
        tmp_path,
        MANIFEST,
        "label: Parcours\nreferences:\n"
        "- {type: contrat, id: CTR-1}\n"
        "- {type: sequence, id: pas une clé}\n"
        "- {type: sequence, id: SEQ-COMMANDE}\n"
        "- {type: sequence, id: SEQ-COMMANDE}\n",
    )
    assert _shown(RULE.check(tmp_path)) == [
        (f"{SLUG}/manifest.yaml", "theme_reference_broken", "warning"),  # SEQ-COMMANDE
        (f"{SLUG}/manifest.yaml", "theme_reference_duplicate", "warning"),
        (f"{SLUG}/manifest.yaml", "theme_reference_id_invalid", "warning"),
        (f"{SLUG}/manifest.yaml", "theme_reference_type_unknown", "warning"),
    ]


# --- Ce qui bloque, ce qui est seulement signalé --------------------------------------------


def test_ce_qui_bloque_la_publication(tmp_path: Path) -> None:
    """Erreurs : un manifeste qui n'est pas un objet, un manifeste sans label, une rubrique
    des références mal formée, un document local qui n'est pas en UTF-8."""
    _put(tmp_path, "themes/pas-un-objet/manifest.yaml", "- liste\n")
    _put(tmp_path, "themes/sans-label/manifest.yaml", "description: Sans label.\n")
    _put(tmp_path, "themes/rubrique/manifest.yaml", "label: Rubrique\nreferences: texte\n")
    _put(
        tmp_path, "themes/entrees/manifest.yaml", "label: Entrées\nreferences:\n- juste-un-texte\n"
    )
    _put(tmp_path, "themes/entrees/binaire.md", b"\xff\xfe")
    findings = RULE.check(tmp_path)
    assert _shown(findings) == [
        ("entrees/binaire.md", "theme_document_unreadable", "error"),
        ("entrees/manifest.yaml", "theme_references_invalid", "error"),
        ("pas-un-objet/manifest.yaml", "theme_unreadable", "error"),
        ("rubrique/manifest.yaml", "theme_references_invalid", "error"),
        ("sans-label/manifest.yaml", "theme_label_missing", "error"),
    ]
    assert not {f.message_code for f in findings} & WARNINGS
    # Le détail technique d'une lecture ratée n'est pas un argument du libellé.
    unreadable = next(f for f in findings if f.message_code == "theme_unreadable")
    assert unreadable.args == {"slug": "pas-un-objet"}


def test_ce_qui_est_seulement_signale(tmp_path: Path) -> None:
    """Avertissements : ce qui, sous `themes/`, n'est pas d'un thème et que l'écran ne
    montre pas. Un répertoire n'est pas un fichier de l'index : chacun de ses fichiers
    porte le constat."""
    create_theme(tmp_path, SLUG, "Parcours client")
    base = f"themes/{SLUG}"
    _put(tmp_path, "themes/fichier.txt", "x\n")
    _put(tmp_path, "themes/Mauvais Slug/manifest.yaml", "label: X\n")
    _put(tmp_path, "themes/Mauvais Slug/note.md", "# Note\n")
    _put(tmp_path, "themes/sans-manifeste/note.md", "# Note\n")
    _put(tmp_path, f"{base}/image.png", b"\x89PNG")
    _put(tmp_path, f"{base}/README.md", "# X\n")
    _put(tmp_path, f"{base}/copie.md", "# Copie\n")
    _put(tmp_path, f"{base}/copie.extend.yaml", dump_annex(Origin("crm", "README.md", "abc")))
    _put(tmp_path, f"{base}/site.link.yaml", dump_link("Le site", "https://site.example.org"))
    _put(tmp_path, f"{base}/sous/note.md", "# Note\n")
    _put(tmp_path, f"{base}/sous/plus/autre.md", "# Autre\n")
    findings = RULE.check(tmp_path)
    assert _shown(findings) == [
        ("Mauvais Slug/manifest.yaml", "theme_slug_invalid", "warning"),
        ("Mauvais Slug/note.md", "theme_slug_invalid", "warning"),
        ("fichier.txt", "theme_file_unknown", "warning"),
        (f"{SLUG}/README.md", "theme_document_name_invalid", "warning"),
        (f"{SLUG}/copie.extend.yaml", "theme_document_unsupported", "warning"),
        (f"{SLUG}/copie.md", "theme_document_unsupported", "warning"),
        (f"{SLUG}/image.png", "theme_file_unknown", "warning"),
        (f"{SLUG}/site.link.yaml", "theme_document_unsupported", "warning"),
        (f"{SLUG}/sous/note.md", "theme_directory_unsupported", "warning"),
        (f"{SLUG}/sous/plus/autre.md", "theme_directory_unsupported", "warning"),
        ("sans-manifeste/note.md", "theme_manifest_missing", "warning"),
    ]
    assert {f.message_code for f in findings} < WARNINGS


def test_les_avertissements_de_la_regle() -> None:
    assert WARNINGS == {
        "theme_reference_broken",
        "theme_reference_type_unknown",
        "theme_reference_id_invalid",
        "theme_reference_duplicate",
        "theme_manifest_missing",
        "theme_slug_invalid",
        "theme_file_unknown",
        "theme_directory_unsupported",
        "theme_document_unsupported",
        "theme_document_name_invalid",
    }


def test_un_yaml_illisible_n_est_signale_qu_une_fois(tmp_path: Path) -> None:
    """La règle « fichier lisible » signale déjà un manifeste dont le YAML ne se lit pas :
    la règle « themes » ne le double pas."""
    text = "label: ["
    _put(tmp_path, MANIFEST, text)
    found = ParseableRule().check_file(MANIFEST, text.encode())
    assert found is not None and found.message_code == "file_unreadable"
    assert RULE.check(tmp_path) == []
    # Lancées ensemble sur la vue : une seule erreur pour le fichier.
    together = run_rules(tmp_path, [ParseableRule(), RULE])
    assert [(f.path, f.rule) for f in together] == [(MANIFEST, "parseable")]


def test_la_regle_est_lancee_sur_la_vue_et_declaree_par_les_types() -> None:
    assert "themes" in [rule.name for rule in view_rules()]
    for name in ("theme", "theme_document"):
        kind = resolve_document_type(name)
        assert [(d.rule, d.scope, d.level) for d in kind.validation] == [
            ("parseable", "document", "error"),
            ("themes", "cross_file", "error"),
        ], name
    # Les types déclarent la règle au plus haut : chaque constat garde le niveau de la
    # règle — une référence cassée reste un avertissement.
    found = index_file(MANIFEST, b"label: Parcours\n")
    documents = [
        {"document_type": d.document_type, "identity": d.identity} for d in found.documents
    ]
    assert level_for("themes", "error", MANIFEST, documents) == "error"
    assert level_for("themes", "warning", MANIFEST, documents) == "warning"
