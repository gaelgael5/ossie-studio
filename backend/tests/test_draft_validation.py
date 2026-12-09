"""Tests de validation et journal : erreurs liées au brouillon (bloquantes),
erreurs préexistantes (non bloquantes), avertissements acceptables."""

from __future__ import annotations

import json
from pathlib import Path

from ossie_studio.drafts.validation import (
    LoggedFinding,
    ParseableRule,
    SourceManifestRule,
    blocking,
    run_rules,
)
from ossie_studio.sources.raw_reads import RawState


def _put(view: Path, rel: str, text: str) -> None:
    target = view / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


MANIFEST = (
    "version: 2\nslug: s\nlabel: S\ntype: postgres\nconnection: pg\n"
    "parameters: {database: ventes}\n"
)


def test_yaml_illisible_erreur(tmp_path: Path) -> None:
    _put(tmp_path, "sources/s/manifest.yaml", "slug: [cassé")
    findings = run_rules(tmp_path)
    assert [(f.level, f.rule, f.path) for f in findings] == [
        ("error", "parseable", "sources/s/manifest.yaml")
    ]


def test_manifeste_invalide_erreur(tmp_path: Path) -> None:
    _put(tmp_path, "sources/s/manifest.yaml", "version: 1\nslug: s\ntype: postgres\n")
    findings = run_rules(tmp_path)
    assert [(f.rule, f.message_code) for f in findings] == [("source_manifest", "manifest_invalid")]
    assert "label_required" in findings[0].args["fields"]


def test_manifeste_non_utf8_nomme_par_fichier_illisible_la_passe_va_au_bout(
    tmp_path: Path,
) -> None:
    """Ticket 3a9c354a : un manifeste en Latin-1 faisait lever la règle des manifestes
    (UnicodeDecodeError), et toute la passe échouait sans nommer le fichier."""
    crm = tmp_path / "sources" / "crm" / "manifest.yaml"
    crm.parent.mkdir(parents=True)
    crm.write_bytes("label: Clientèle\ntype: git\n".encode("latin-1"))
    _put(tmp_path, "sources/s/manifest.yaml", MANIFEST)
    _put(tmp_path, "sources/t/manifest.yaml", "version: 1\nslug: t\ntype: postgres\n")
    findings = run_rules(tmp_path, [ParseableRule(), SourceManifestRule()])
    assert [(f.rule, f.message_code, f.path) for f in findings] == [
        ("parseable", "file_unreadable", "sources/crm/manifest.yaml"),
        ("source_manifest", "manifest_invalid", "sources/t/manifest.yaml"),
    ]


def test_manifeste_qui_ne_se_lit_pas_la_passe_va_au_bout(tmp_path: Path) -> None:
    """Critère 2 de 3a9c354a : une autre erreur de lecture (ici un dossier à la place du
    fichier, quel que soit l'utilisateur qui lance les tests)."""
    (tmp_path / "sources" / "crm" / "manifest.yaml").mkdir(parents=True)
    _put(tmp_path, "sources/t/manifest.yaml", "version: 1\nslug: t\ntype: postgres\n")
    findings = run_rules(tmp_path, [SourceManifestRule()])
    assert [(f.message_code, f.path) for f in findings] == [
        ("manifest_invalid", "sources/t/manifest.yaml")
    ]


def test_ref_casse_erreur(tmp_path: Path) -> None:
    _put(tmp_path, "sources/s/manifest.yaml", MANIFEST)
    _put(
        tmp_path,
        "sources/s/assets/Order.schema.yaml",
        json.dumps({"properties": {"u": {"$ref": "User.schema.yaml"}}}),
    )
    findings = run_rules(tmp_path)
    assert [(f.rule, f.args) for f in findings] == [
        ("broken_ref", {"target": "sources/s/assets/User.schema.yaml"})
    ]


def test_raw_reste_dans_le_depot_aucune_entree(tmp_path: Path) -> None:
    """Ticket 1e5b3664 : un `sources/<source>/raw/` resté dans un dépôt d'avant l'epic
    n'est lu par aucune règle (fichier illisible, `$ref` cassé) ; il ne rend pas non
    plus valide le `$ref` d'un asset qui le vise."""
    _put(tmp_path, "sources/s/manifest.yaml", MANIFEST)
    _put(tmp_path, "sources/s/raw/Casse.schema.yaml", "title: [ouvert\n")
    _put(
        tmp_path,
        "sources/s/raw/Order.schema.yaml",
        json.dumps({"properties": {"u": {"$ref": "Absent.schema.yaml"}}}),
    )
    assert run_rules(tmp_path) == []
    _put(
        tmp_path,
        "sources/s/assets/Order.schema.yaml",
        json.dumps({"properties": {"u": {"$ref": "../raw/Order.schema.yaml"}}}),
    )
    assert [(f.rule, f.path, f.args) for f in run_rules(tmp_path)] == [
        (
            "broken_ref",
            "sources/s/assets/Order.schema.yaml",
            {"target": "sources/s/raw/Order.schema.yaml"},
        )
    ]


def test_asset_orphelin_avertissement(tmp_path: Path) -> None:
    _put(tmp_path, "sources/s/manifest.yaml", MANIFEST)
    _put(tmp_path, "sources/s/assets/Seul.schema.yaml", "{}")
    # Son objet n'existe pas dans le raw de l'espace, en base (ticket 8e38a05e).
    findings = run_rules(tmp_path, raw=RawState())
    assert [(f.level, f.rule) for f in findings] == [("warning", "orphan_asset")]
    # Présent en base, sans aucun fichier sous `raw/` dans la vue : rien à signaler.
    present = RawState(files={"s": {"Seul.schema.yaml": "x"}})
    assert run_rules(tmp_path, raw=present) == []
    # État raw inconnu (règle non liée) : rien n'est affirmé.
    assert run_rules(tmp_path) == []


def test_contenu_sain_aucune_entree(tmp_path: Path) -> None:
    _put(tmp_path, "sources/s/manifest.yaml", MANIFEST)
    _put(tmp_path, "sources/s/raw/User.schema.yaml", json.dumps({"title": "User"}))
    _put(
        tmp_path,
        "sources/s/raw/Order.schema.yaml",
        json.dumps({"properties": {"u": {"$ref": "User.schema.yaml"}}}),
    )
    assert run_rules(tmp_path) == []


def test_regle_d_or_une_erreur_preexistante_bloque(tmp_path: Path) -> None:
    """Ticket d7139b17 : une erreur déjà présente côté publié bloque aussi (« sinon
    personne ne corrige les problèmes ») ; un avertissement ne bloque jamais et ne
    s'accepte plus."""
    _put(tmp_path, "sources/vieux/manifest.yaml", "slug: [cassé")
    _put(
        tmp_path,
        "sources/s/assets/Order.schema.yaml",
        json.dumps({"properties": {"u": {"$ref": "X.schema.yaml"}}}),
    )
    _put(tmp_path, "sources/s/assets/Seul.schema.yaml", "{}")
    log = [LoggedFinding(f) for f in run_rules(tmp_path)]
    assert sorted(e.finding.rule for e in blocking(log)) == ["broken_ref", "parseable"]
    assert {e.finding.rule for e in log if not e.blocking} == {"orphan_asset"}
    assert all("accepted" not in e.payload() and "preexisting" not in e.payload() for e in log)
