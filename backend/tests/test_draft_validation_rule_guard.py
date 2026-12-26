"""Une règle de validation qui lève ne fait plus échouer la passe (cause commune n° 3 de
la campagne du 24/12/2026, enabler 95c13cb5) : l'exception devient un constat d'erreur
nommé, sur le fichier en cause quand la règle le dit, et les autres règles s'exécutent."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from ossie_studio.doc_index.rules import problem
from ossie_studio.drafts.validation import (
    RULE_CRASHED,
    RULE_CRASHED_UNLOCATED,
    Finding,
    SourceManifestRule,
    guarded_file,
    run_rules,
)


def _put(view: Path, rel: str, text: str) -> None:
    target = view / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


class _Raising:
    """Règle factice qui lève l'exception donnée, sans dire quel fichier elle lisait."""

    def __init__(self, exc: BaseException, folders: tuple[str, ...] | None = None) -> None:
        self.name = "factice"
        self.exc = exc
        if folders is not None:
            self.folders = folders

    def check(self, view: Path) -> list[Finding]:
        raise self.exc


class _PerFile:
    """Règle factice qui lit chaque tag sous garde ; `boom.yaml` la fait lever."""

    name = "par_fichier"

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        for file in sorted((view / "governance/tags").glob("*.yaml")):
            rel = file.relative_to(view).as_posix()
            with guarded_file(rel):
                if file.name == "boom.yaml":
                    dict(["pas une paire"])  # ValueError, comme un `links` en liste
                out.append(Finding("warning", rel, self.name, "lu"))
        return out


def _broken_manifest(view: Path) -> None:
    _put(view, "sources/s/manifest.yaml", "version: 2\nslug: autre\n")


def test_une_regle_qui_leve_donne_un_constat_nomme_et_les_autres_regles_tournent(
    tmp_path: Path,
) -> None:
    _broken_manifest(tmp_path)
    findings = run_rules(tmp_path, [_Raising(ValueError("forme inattendue")), SourceManifestRule()])
    crashed = [f for f in findings if f.rule == "factice"]
    assert len(crashed) == 1
    assert crashed[0].level == "error"
    assert crashed[0].message_code == RULE_CRASHED_UNLOCATED
    assert crashed[0].args["rule"] == "factice"
    assert crashed[0].args["detail"] == "ValueError: forme inattendue"
    # Porté par un fichier de la vue : c'est par les fichiers que la publication se bloque.
    assert crashed[0].path == "sources/s/manifest.yaml"
    assert crashed[0].fingerprint
    assert any(f.rule == "source_manifest" for f in findings)


def test_le_constat_va_sur_un_fichier_des_dossiers_de_la_regle(tmp_path: Path) -> None:
    _broken_manifest(tmp_path)
    _put(tmp_path, "governance/tags/a.yaml", "id: a\n")
    [found] = run_rules(tmp_path, [_Raising(TypeError("x"), folders=("governance",))])
    assert found.path == "governance/tags/a.yaml"


def test_guarded_file_nomme_le_fichier_et_la_regle_passe_au_suivant(tmp_path: Path) -> None:
    for name in ("a", "boom", "c"):
        _put(tmp_path, f"governance/tags/{name}.yaml", f"id: {name}\n")
    findings = run_rules(tmp_path, [_PerFile()])
    assert [(f.path, f.message_code, f.level) for f in findings] == [
        ("governance/tags/boom.yaml", RULE_CRASHED, "error"),
        ("governance/tags/a.yaml", "lu", "warning"),
        ("governance/tags/c.yaml", "lu", "warning"),
    ]
    assert findings[0].args["rule"] == "par_fichier"


def test_guarded_file_hors_de_la_passe_laisse_monter_l_exception(tmp_path: Path) -> None:
    _put(tmp_path, "governance/tags/boom.yaml", "id: boom\n")
    with pytest.raises(ValueError):
        _PerFile().check(tmp_path)


@pytest.mark.parametrize(
    "exc",
    [RecursionError("trop profond"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalide")],
)
def test_recursion_et_decodage_sont_rattrapees(tmp_path: Path, exc: Exception) -> None:
    _broken_manifest(tmp_path)
    [found] = run_rules(tmp_path, [_Raising(exc)])
    assert found.message_code == RULE_CRASHED_UNLOCATED
    assert found.args["detail"].startswith(type(exc).__name__)


@pytest.mark.parametrize("exc", [KeyboardInterrupt(), SystemExit(1), asyncio.CancelledError()])
def test_interruption_et_annulation_ne_sont_pas_rattrapees(
    tmp_path: Path, exc: BaseException
) -> None:
    _broken_manifest(tmp_path)
    with pytest.raises(type(exc)):
        run_rules(tmp_path, [_Raising(exc)])


def test_l_exception_est_ecrite_au_journal_avec_sa_pile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _broken_manifest(tmp_path)
    run_rules(tmp_path, [_Raising(ValueError("forme inattendue"))])
    out = capsys.readouterr()
    logged = out.out + out.err
    assert "validation_rule_crashed" in logged
    assert "Traceback" in logged


def test_le_constat_bloque_meme_si_le_type_rend_la_regle_informative() -> None:
    """Critère 3 : erreur, jamais avertissement ; le niveau du type ne l'abaisse pas."""
    crashed = Finding("error", "x.yaml", "carto", RULE_CRASHED, {"rule": "carto", "detail": "e"})
    documents = [{"document_type": "inconnu_du_registre"}]
    assert problem(crashed, "x.yaml", documents)["level"] == "error"
