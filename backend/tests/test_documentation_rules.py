"""La règle de publication de l'espace Documentation (ticket docflow e00feca5, epic
« Documentation » 7609b4d5) : ce qui bloque la publication, ce qui est seulement signalé,
et l'original disparu d'une copie de raw, signalé comme une référence Flux → contrats
(avertissement, raw pris dans la portée ; inconnu hors portée : rien)."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.contrats.raw import RawContracts, raw_scope
from ossie_studio.doc_index.extract import index_file
from ossie_studio.doc_index.rules import level_for, view_rules
from ossie_studio.documentation.format import (
    Origin,
    dump_annex,
    dump_link,
    save_link,
    save_local,
    save_raw_copy,
)
from ossie_studio.documentation.rules import ORIGINAL_MISSING, WARNINGS, DocumentationRule
from ossie_studio.drafts.validation import Finding, ParseableRule, run_rules
from ossie_studio.mcp_surface.document_reads import resolve_document_type
from ossie_studio.sources.collect_core import checksum

README = "# Lisez-moi\n\nVersion 1.\n"
ORIGIN = Origin("crm", "README.md", checksum(README.encode()))
RULE = DocumentationRule()


def _raw(readme: str | None = README) -> RawContracts:
    files = {"docs/README.md": readme} if readme is not None else {}
    return RawContracts.from_files({"crm": files})


def _source(root: Path) -> Path:
    manifest = root / "sources/crm/manifest.yaml"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text("slug: crm\n", encoding="utf-8")
    return manifest


def _put(root: Path, rel: str, data: str | bytes) -> None:
    target = root / "documentation" / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data.encode() if isinstance(data, str) else data)


def _shown(findings: list[Finding]) -> list[tuple[str, str, str]]:
    assert all(f.rule == "documentation" and f.fingerprint for f in findings)
    return sorted(
        (f.path.removeprefix("documentation/"), f.message_code, f.level) for f in findings
    )


def test_un_espace_sain_ne_signale_rien(tmp_path: Path) -> None:
    assert RULE.check(tmp_path) == []  # pas de répertoire `documentation/`
    save_local(tmp_path, "architecture/guide", "# Guide\n", create=True)
    save_link(tmp_path, "site", "Le site", "https://site.example.org", create=True)
    save_raw_copy(tmp_path, "lisez-moi", ORIGIN, README, create=True)
    assert RULE.check(tmp_path) == []


def test_ce_qui_bloque_la_publication(tmp_path: Path) -> None:
    """Erreurs : lien sans titre ou sans URL valide, fichier de lien qui n'en est pas un,
    Markdown qui n'est pas en UTF-8, annexe incomplète, annexe orpheline, slug en double,
    manifeste de répertoire qui n'en est pas un."""
    _put(tmp_path, "lien.link.yaml", "titre: ''\nurl: pas-une-url\n")
    _put(tmp_path, "casse.link.yaml", "- liste\n")
    _put(tmp_path, "binaire.md", b"\xff\xfe")
    _put(tmp_path, "copie.md", README)
    _put(tmp_path, "copie.extend.yaml", "version: 1\norigine:\n  source: crm\n")
    _put(tmp_path, "seule.extend.yaml", dump_annex(ORIGIN))
    _put(tmp_path, "double.md", "# Double\n")
    _put(tmp_path, "double.link.yaml", dump_link("D", "https://x.example"))
    _put(tmp_path, "ok/repertoire.yaml", "- liste\n")
    findings = RULE.check(tmp_path)
    assert _shown(findings) == [
        ("binaire.md", "documentation_unreadable", "error"),
        ("casse.link.yaml", "documentation_link_unreadable", "error"),
        ("copie.extend.yaml", "documentation_annex_invalid", "error"),
        ("double.link.yaml", "documentation_slug_duplicate", "error"),
        ("lien.link.yaml", "documentation_link_title_missing", "error"),
        ("lien.link.yaml", "documentation_link_url_invalid", "error"),
        ("ok/repertoire.yaml", "documentation_directory_unreadable", "error"),
        ("seule.extend.yaml", "documentation_annex_orphan", "error"),
    ]
    url = next(f for f in findings if f.message_code == "documentation_link_url_invalid")
    assert url.args == {"id": "lien", "url": "pas-une-url"}


def test_ce_qui_est_seulement_signale(tmp_path: Path) -> None:
    """Avertissements : un fichier d'un autre genre, un nom qui n'est pas un slug, un
    répertoire au nom invalide ou trop profond. Un répertoire n'est pas un fichier de
    l'index : chacun de ses fichiers porte le constat."""
    _put(tmp_path, "image.png", b"\x89PNG")
    _put(tmp_path, "README.md", "# X\n")
    _put(tmp_path, "Mauvais Rep/note.md", "# Note\n")
    _put(tmp_path, "Mauvais Rep/sous/autre.md", "# Autre\n")
    _put(tmp_path, "a/b/c/d/e/f/g/h/i/trop.md", "# Trop profond\n")
    findings = RULE.check(tmp_path)
    assert _shown(findings) == [
        ("Mauvais Rep/note.md", "documentation_directory_name_invalid", "warning"),
        ("Mauvais Rep/sous/autre.md", "documentation_directory_name_invalid", "warning"),
        ("README.md", "documentation_name_invalid", "warning"),
        ("a/b/c/d/e/f/g/h/i/trop.md", "documentation_directory_too_deep", "warning"),
        ("image.png", "documentation_file_unknown", "warning"),
    ]
    assert {f.message_code for f in findings} == WARNINGS


def test_un_yaml_illisible_n_est_signale_qu_une_fois(tmp_path: Path) -> None:
    """La règle « fichier lisible » signale déjà un YAML illisible : la règle
    « documentation » ne le double pas."""
    broken = {
        "lien.link.yaml": "titre: [",
        "copie.extend.yaml": "origine: [",
        "ok/repertoire.yaml": "titre: [",
    }
    _put(tmp_path, "copie.md", README)
    for rel, text in broken.items():
        _put(tmp_path, rel, text)
        found = ParseableRule().check_file(f"documentation/{rel}", text.encode())
        assert found is not None and found.message_code == "file_unreadable", rel
    assert RULE.check(tmp_path) == []
    # Lancées ensemble sur la vue : une seule erreur par fichier.
    together = run_rules(tmp_path, [ParseableRule(), RULE])
    seen = [(f.path.removeprefix("documentation/"), f.rule) for f in together]
    assert sorted(seen) == [(rel, "parseable") for rel in sorted(broken)]


def test_original_disparu_d_une_copie_avertissement(tmp_path: Path) -> None:
    """Comme une relation Flux vers un contrat disparu : un avertissement, jamais une
    erreur ; raw se lit dans la portée que pose la passe de validation."""
    manifest = _source(tmp_path)
    save_raw_copy(tmp_path, "lisez-moi", ORIGIN, README, create=True)
    # Hors portée, raw n'est pas connu : rien n'est signalé, surtout pas « disparu ».
    assert RULE.check(tmp_path) == []
    with raw_scope(_raw()):
        assert RULE.check(tmp_path) == []  # l'original est celui qu'on a copié
    with raw_scope(_raw("# Lisez-moi\n\nVersion 2.\n")):
        assert RULE.check(tmp_path) == []  # il a changé : la copie se rafraîchit, rien à dire
    with raw_scope(_raw(None)):
        [gone] = RULE.check(tmp_path)
    assert (gone.level, gone.path, gone.rule, gone.message_code) == (
        "warning",
        "documentation/lisez-moi.extend.yaml",
        "documentation",
        ORIGINAL_MISSING,
    )
    assert gone.args == {"id": "lisez-moi", "source": "crm", "path": "README.md"}
    # La source n'est plus dans la vue : l'original a disparu aussi.
    manifest.unlink()
    with raw_scope(_raw()):
        assert [f.message_code for f in RULE.check(tmp_path)] == [ORIGINAL_MISSING]


def test_liaison_illisible_une_seule_erreur(tmp_path: Path) -> None:
    """Une copie dont l'annexe ne se lit pas a perdu sa liaison : c'est l'erreur de
    l'annexe, l'original disparu n'est pas signalé en plus."""
    _source(tmp_path)
    _put(tmp_path, "copie.md", README)
    _put(tmp_path, "copie.extend.yaml", "version: 1\norigine:\n  source: crm\n")
    with raw_scope(_raw(None)):
        assert _shown(RULE.check(tmp_path)) == [
            ("copie.extend.yaml", "documentation_annex_invalid", "error")
        ]


def test_la_regle_est_lancee_sur_la_vue_et_declaree_par_le_type() -> None:
    assert "documentation" in [rule.name for rule in view_rules()]
    kind = resolve_document_type("documentation")
    assert [(d.rule, d.scope, d.level) for d in kind.validation] == [
        ("parseable", "document", "error"),
        ("documentation", "cross_file", "error"),
    ]
    # Le type déclare la règle au plus haut : chaque constat garde le niveau de la règle.
    link = "documentation/site.link.yaml"
    found = index_file(link, b"titre: ''\nurl: x\n")
    documents = [
        {"document_type": d.document_type, "identity": d.identity} for d in found.documents
    ]
    assert level_for("documentation", "error", link, documents) == "error"
    assert level_for("documentation", "warning", link, documents) == "warning"
