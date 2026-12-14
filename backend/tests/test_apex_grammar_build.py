"""Grammaire Apex compilée seule pour l'image du serveur (ticket d1b32028).

L'image ne compile que la grammaire Apex, depuis la source publiée de
`tree-sitter-language-pack` à la version et à l'empreinte de `uv.lock`
(`backend/grammars/apex/prepare.py`). Un poste de développement la prend dans le paquet
entier (groupe `dev`). Ces tests tiennent les deux ensemble : même version, repli quand
la grammaire compilée seule n'est pas installée, et source prise sans rien d'autre.
La construction de l'image contrôle en plus que la grammaire compilée se charge.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import tarfile
import tomllib
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from ossie_studio.parsers import treesitter
from ossie_studio.parsers.apex import ApexParser
from ossie_studio.parsers.treesitter import GrammarUnavailable, grammar_module, grammar_version

BACKEND = Path(__file__).resolve().parents[1]
GRAMMAR_DIR = BACKEND / "grammars" / "apex"
LOCK = BACKEND / "uv.lock"


def _prepare() -> ModuleType:
    spec = importlib.util.spec_from_file_location("apex_prepare", GRAMMAR_DIR / "prepare.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prepare = _prepare()


@pytest.fixture
def fresh_lookup() -> Iterator[None]:
    """Le module de grammaire choisi est mis en cache : on repart de zéro."""
    grammar_module.cache_clear()
    treesitter._language.cache_clear()
    yield
    grammar_module.cache_clear()
    treesitter._language.cache_clear()


def _pin() -> str:
    """La version épinglée du paquet de grammaires dans pyproject.toml (groupe dev)."""
    pyproject = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    for spec in pyproject["dependency-groups"]["dev"]:
        if isinstance(spec, str) and spec.startswith(f"{prepare.PACK}=="):
            return str(spec.split("==", 1)[1])
    raise AssertionError(f"{prepare.PACK} non épinglé dans le groupe dev")


def test_le_paquet_entier_n_est_plus_une_dependance_du_serveur() -> None:
    # L'image s'installe sans le groupe dev : les 172 grammaires n'y entrent plus.
    pyproject = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    assert not any(d.startswith(prepare.PACK) for d in pyproject["project"]["dependencies"])


def test_source_de_l_image_lue_dans_uv_lock() -> None:
    version, url, sha256 = prepare.pack_sdist(LOCK.read_text(encoding="utf-8"))
    assert version == _pin()
    assert url.startswith("https://files.pythonhosted.org/")
    assert url.endswith(f"tree_sitter_language_pack-{version}.tar.gz")
    assert len(sha256) == 64


def test_meme_version_sur_le_poste_et_dans_l_image() -> None:
    # La version de la grammaire chargée ici est celle que l'image compile : la version
    # du parseur (manifeste technique) est la même des deux côtés.
    version, _url, _sha = prepare.pack_sdist(LOCK.read_text(encoding="utf-8"))
    assert grammar_version("apex") == version
    assert ApexParser.version == f"1.1-ts{version}"


def test_repli_sur_le_paquet_entier(fresh_lookup: None, monkeypatch: pytest.MonkeyPatch) -> None:
    installed = treesitter._installed
    monkeypatch.setattr(
        treesitter, "_installed", lambda name: name != "tree_sitter_apex" and installed(name)
    )
    assert grammar_module("apex") == "tree_sitter_language_pack.bindings.apex"
    assert grammar_version("apex") == _pin()
    tree = treesitter.parse("apex", b"public class A { public String b; }")
    assert not tree.root_node.has_error


def test_grammaire_compilee_seule_prise_d_abord(
    fresh_lookup: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(treesitter, "_installed", lambda name: True)
    assert grammar_module("apex") == "tree_sitter_apex"


def test_aucune_grammaire_apex(fresh_lookup: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # Ni la grammaire compilée seule ni le paquet entier : erreur nommée, sur Apex seul.
    monkeypatch.setattr(treesitter, "_installed", lambda name: "apex" not in name)
    with pytest.raises(GrammarUnavailable) as raised:
        grammar_version("apex")
    assert raised.value.language == "apex"
    with pytest.raises(GrammarUnavailable):
        treesitter.parse("apex", b"public class A {}")
    assert not treesitter.parse("csharp", b"class A {}").root_node.has_error


def test_paquet_parent_absent_compte_comme_non_installe() -> None:
    assert treesitter._installed("paquet_absent_d1b32028.bindings.apex") is False


def _archive(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def test_extraction_de_la_seule_grammaire_apex(tmp_path: Path) -> None:
    root = "tree_sitter_language_pack-9.9.9"
    archive = _archive(
        {
            f"{root}/parsers/apex/src/parser.c": b"/* apex */",
            f"{root}/parsers/apex/src/tree_sitter/parser.h": b"/* h */",
            f"{root}/parsers/apex/src/grammar.json": b"{}",
            f"{root}/parsers/apex/common/soql-grammar.js": b"//",
            f"{root}/parsers/soql/src/parser.c": b"/* soql */",
            f"{root}/parsers/java/src/parser.c": b"/* java */",
        }
    )
    written = prepare.extract(archive, "9.9.9", tmp_path)
    assert written == ["parser.c", "tree_sitter/parser.h"]
    assert (tmp_path / "src" / "parser.c").read_bytes() == b"/* apex */"
    assert sorted(p.name for p in (tmp_path / "src").rglob("*") if p.is_file()) == [
        "parser.c",
        "parser.h",
    ]


def test_archive_sans_grammaire_apex(tmp_path: Path) -> None:
    archive = _archive({"tree_sitter_language_pack-9.9.9/parsers/java/src/parser.c": b""})
    with pytest.raises(prepare.SourceError):
        prepare.extract(archive, "9.9.9", tmp_path)


def test_empreinte_verifiee() -> None:
    data = b"source"
    assert prepare.checked(data, hashlib.sha256(data).hexdigest()) == data
    with pytest.raises(prepare.SourceError):
        prepare.checked(data + b"!", hashlib.sha256(data).hexdigest())


def test_paquet_absent_du_verrou() -> None:
    with pytest.raises(prepare.SourceError):
        prepare.pack_sdist('version = 1\n[[package]]\nname = "autre"\nversion = "1.0"\n')
