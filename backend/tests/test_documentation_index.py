"""L'espace Documentation dans l'index des documents (ticket docflow e00feca5, epic
« Documentation » 7609b4d5) : ce que l'index retient de chaque fichier d'un document (le
Markdown et le lien portent la clé, l'annexe d'une copie de raw la liaison avec
l'original), et l'arborescence reconstruite depuis l'index, la même que celle des fichiers."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.doc_index.extract import INDEXER_VERSION, index_file
from ossie_studio.doc_index.search import IndexedDoc, Snapshot
from ossie_studio.documentation.format import (
    Origin,
    dump_annex,
    dump_directory,
    dump_link,
    read_tree,
)
from ossie_studio.documentation.indexed import FACT, file_facts, tree_from_index
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface import documentation_documents as docs
from ossie_studio.mcp_surface.document_reads import resolve_document_type
from ossie_studio.mcp_surface.document_type_base import ListQuery
from ossie_studio.sources.collect_core import checksum

GUIDE = "# Guide d'architecture\n\nLe texte.\n"
README = "# Lisez-moi\n\nVersion 1.\n"
ORIGIN = Origin("crm", "README.md", checksum(README.encode()))
MD = "documentation/architecture/guide.md"
ANNEX = "documentation/architecture/lisez-moi.extend.yaml"
LINK = "documentation/architecture/portail.link.yaml"
EVERY = ListQuery({}, {})


# --- Ce que l'index retient de chaque fichier ----------------------------------------------


def test_le_markdown_porte_la_cle_et_le_titre() -> None:
    found = index_file(MD, GUIDE.encode())
    [doc] = found.documents
    assert (doc.document_type, doc.identity, doc.name) == (
        "documentation",
        {"path": "architecture/guide"},
        "Guide d'architecture",
    )
    # La nature d'un Markdown ne se lit pas dans ce seul fichier : pas de champ `nature`.
    assert doc.fields == {"part": "markdown", "directory": "architecture", "readable": True}
    assert (found.keys, found.refs) == ([f"path:{MD}", "documentation:architecture/guide"], [])
    # Pour la liste : le titre, jamais le texte.
    assert found.facts == {
        FACT: {
            "part": "markdown",
            "id": "architecture/guide",
            "readable": True,
            "title": "Guide d'architecture",
        }
    }
    # Sans titre de niveau 1 : le slug. À la racine : pas de répertoire.
    bare = index_file("documentation/notes.md", b"Du texte.\n")
    assert (bare.documents[0].name, bare.documents[0].fields["directory"]) == ("notes", "")
    # Pas en UTF-8 : le document reste, illisible.
    binary = index_file(MD, b"\xff\xfe")
    assert (binary.documents[0].name, binary.documents[0].fields["readable"]) == ("guide", False)
    assert binary.keys == [f"path:{MD}", "documentation:architecture/guide"]


def test_l_annexe_porte_la_liaison_avec_l_original() -> None:
    found = index_file(ANNEX, dump_annex(ORIGIN).encode())
    [doc] = found.documents
    assert (doc.document_type, doc.identity) == (
        "documentation",
        {"path": "architecture/lisez-moi"},
    )
    assert doc.fields == {
        "part": "annex",
        "directory": "architecture",
        "readable": True,
        "nature": "raw_copy",
        "source": "crm",
        "chemin": "README.md",
    }
    # Une annexe seule n'est pas un document : la clé reste au Markdown.
    assert (found.keys, found.refs) == ([f"path:{ANNEX}"], [])
    assert found.facts == {
        FACT: {
            "part": "annex",
            "id": "architecture/lisez-moi",
            "readable": True,
            "origin": {"source": "crm", "chemin": "README.md", "empreinte": ORIGIN.checksum},
        }
    }
    # Liaison illisible ou incomplète : le document reste, sans liaison.
    for broken in (b"origine: [", b"version: 1\norigine:\n  source: crm\n"):
        lost = index_file(ANNEX, broken)
        assert lost.documents[0].fields == {
            "part": "annex",
            "directory": "architecture",
            "readable": False,
            "nature": "raw_copy",
            "source": "",
            "chemin": "",
        }
        assert lost.facts is not None and lost.facts[FACT]["origin"] is None


def test_le_lien_porte_la_cle_son_titre_et_son_url() -> None:
    found = index_file(LINK, dump_link("Portail", "https://portail.example.org").encode())
    [doc] = found.documents
    assert (doc.document_type, doc.identity, doc.name) == (
        "documentation",
        {"path": "architecture/portail"},
        "Portail",
    )
    assert doc.fields == {
        "part": "link",
        "directory": "architecture",
        "readable": True,
        "nature": "link",
        "url": "https://portail.example.org",
    }
    assert found.keys == [f"path:{LINK}", "documentation:architecture/portail"]
    # Un fichier qui n'est pas un lien : le document reste, illisible, nommé par son slug.
    broken = index_file(LINK, b"- liste\n")
    assert (broken.documents[0].name, broken.documents[0].fields["readable"]) == ("portail", False)


def test_manifeste_et_fichiers_qui_ne_sont_pas_des_documents() -> None:
    """Le manifeste d'un répertoire garde son nom affiché (un fait, pas un document) ; un
    fichier d'un autre genre, au nom invalide, dans un répertoire invalide ou trop profond
    n'est pas un document : la règle « documentation » le signale."""
    manifest = index_file("documentation/architecture/repertoire.yaml", b"titre: Architecture\n")
    assert manifest.documents == []
    assert manifest.facts == {
        FACT: {"part": "directory", "id": "architecture", "readable": True, "title": "Architecture"}
    }
    unreadable = file_facts("documentation/architecture/repertoire.yaml", b"- liste\n")
    assert unreadable == {
        FACT: {"part": "directory", "id": "architecture", "readable": False, "title": ""}
    }
    for path in (
        "documentation/image.png",
        "documentation/README.md",
        "documentation/Mauvais Rep/note.md",
        "documentation/" + "a/" * 9 + "trop.md",
        "documentation/repertoire.yaml",  # la racine n'a pas de nom affiché
    ):
        found = index_file(path, b"# X\n")
        assert (found.documents, found.facts, found.keys) == ([], None, [f"path:{path}"]), path
    # Hors de `documentation/`, rien de l'espace Documentation.
    assert file_facts("contrats/ventes.ctr-a.guide.document.md", b"# X\n") is None
    assert INDEXER_VERSION >= 22


# --- L'arborescence et la liste, par l'index comme par les fichiers ------------------------


def _put(root: Path, rel: str, data: str | bytes) -> None:
    target = root / "documentation" / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data.encode() if isinstance(data, str) else data)


def _snapshot(base: Path) -> Snapshot:
    """La vue de l'index d'une copie de travail : chaque fichier indexé par `index_file`,
    les faits de ceux de `documentation/` (le préfixe que lit la liste)."""
    found_docs, files = [], {}
    for file in sorted(base.rglob("*")):
        if not file.is_file():
            continue
        rel, data = file.relative_to(base).as_posix(), file.read_bytes()
        found, blob = index_file(rel, data), git_blob_sha(data)
        found_docs += [
            IndexedDoc(rel, blob, d.document_type, d.identity, d.name, d.fields)
            for d in found.documents
        ]
        if rel.startswith("documentation/"):
            files[rel] = (blob, found.facts)
    return Snapshot(tuple(found_docs), files)


def _space(root: Path) -> Path:
    """Une arborescence avec les trois natures, des répertoires nommés ou non, et tout ce
    que la lecture signale."""
    _put(root, "guide.md", GUIDE)
    _put(root, "sans-titre.md", "Du texte.\n")
    _put(root, "binaire.md", b"\xff\xfe")
    _put(root, "lisez-moi.md", README)
    _put(root, "lisez-moi.extend.yaml", dump_annex(ORIGIN))
    _put(root, "copie-cassee.md", README)
    _put(root, "copie-cassee.extend.yaml", "origine: [")
    _put(root, "seule.extend.yaml", dump_annex(ORIGIN))
    _put(root, "double.md", "# Double\n")
    _put(root, "double.link.yaml", dump_link("D", "https://x.example"))
    _put(root, "site.link.yaml", dump_link("Le site", "https://site.example.org"))
    _put(root, "lien-casse.link.yaml", "- liste\n")
    _put(root, "lien-sans-titre.link.yaml", "titre: ''\nurl: pas-une-url\n")
    _put(root, "image.png", b"\x89PNG")
    _put(root, "README.md", "# X\n")
    _put(root, "Mauvais Rep/note.md", "# Note\n")
    _put(root, "architecture/repertoire.yaml", dump_directory("Architecture"))
    _put(root, "architecture/principes/regles.md", "# Règles\n")
    _put(root, "architecture/casse/repertoire.yaml", "- liste\n")
    _put(root, "architecture/casse/note.md", "# Note\n")
    _put(root, "vide/repertoire.yaml", dump_directory("Vide"))
    _put(root, "a/b/c/d/e/f/g/h/i/trop.md", "# Trop profond\n")
    return root


def test_l_arborescence_de_l_index_est_celle_des_fichiers(tmp_path: Path) -> None:
    root = _space(tmp_path)
    tree, indexed = read_tree(root), tree_from_index(_snapshot(root).files)
    assert indexed.documents == tree.documents and len(tree.documents) == 11
    assert indexed.directories == tree.directories
    assert [(d.id, d.title, d.declared) for d in tree.directories][-4:] == [
        ("architecture", "Architecture", True),
        ("architecture/casse", "casse", True),  # manifeste illisible : le slug
        ("architecture/principes", "principes", False),
        ("vide", "Vide", True),  # un répertoire sans document, gardé par son manifeste
    ]
    # Huit niveaux au plus : le neuvième répertoire n'est pas de l'arborescence.
    assert "a/b/c/d/e/f/g/h" in {d.id for d in indexed.directories}
    assert "a/b/c/d/e/f/g/h/i" not in {d.id for d in indexed.directories}
    natures = {d.id: d.nature for d in indexed.documents}
    assert (natures["guide"], natures["lisez-moi"], natures["site"], natures["double"]) == (
        "local",
        "raw_copy",
        "link",
        "local",  # le Markdown l'emporte sur le lien de même slug
    )
    assert "seule" not in natures  # une annexe seule n'est pas un document


def test_la_liste_par_l_index_est_celle_des_fichiers(tmp_path: Path) -> None:
    """`list_documents` lit les documents dans l'index : mêmes éléments, mêmes champs,
    même version (celle de read_document ; pour une copie, elle couvre ses deux fichiers)."""
    kind = resolve_document_type("documentation")
    assert kind.index_lister is docs.documents_indexed and kind.lister is docs.documents
    root = _space(tmp_path)
    snap = _snapshot(root)
    from_files = docs.documents(root, EVERY)
    assert len(from_files) == 11
    assert docs.documents_indexed(snap, EVERY) == from_files
    named = {i.identity["path"]: i for i in from_files}
    guide, copy, site = named["guide"], named["lisez-moi"], named["site"]
    assert (guide.name, guide.path) == ("Guide d'architecture", "documentation/guide.md")
    assert guide.summary == {
        "nature": "local",
        "directory": "",
        "directory_titles": [],
        "readonly": False,
    }
    assert copy.summary == {
        "nature": "raw_copy",
        "directory": "",
        "directory_titles": [],
        "readonly": True,
        "origin": {"source": "crm", "chemin": "README.md"},
    }
    assert copy.related == ("documentation/lisez-moi.extend.yaml",)
    assert named["copie-cassee"].summary["origin"] is None
    assert site.summary["url"] == "https://site.example.org" and site.name == "Le site"
    assert site.path == "documentation/site.link.yaml"
    # Le nom affiché de chaque répertoire qui mène au document : l'arborescence s'y lit.
    rules = named["architecture/principes/regles"]
    assert rules.summary["directory"] == "architecture/principes"
    assert rules.summary["directory_titles"] == ["Architecture", "principes"]
    # La version : celle de read_document.
    for path in ("guide", "lisez-moi", "site"):
        read = kind.store.read(root, kind.locate(root, {"path": path}))
        assert read is not None and read.version == named[path].version, path
    assert copy.version == docs.copy_version(
        git_blob_sha(README.encode()), git_blob_sha(dump_annex(ORIGIN).encode())
    )
    assert copy.version != git_blob_sha(README.encode())


def test_filtres_de_la_liste(tmp_path: Path) -> None:
    root = _space(tmp_path)
    snap = _snapshot(root)

    def listed(identity: dict[str, str], filters: dict[str, str]) -> list[str]:
        query = ListQuery(identity, filters)
        found = [i.identity["path"] for i in docs.documents_indexed(snap, query)]
        assert found == [i.identity["path"] for i in docs.documents(root, query)]
        return found

    assert listed({}, {"nature": "raw_copy"}) == ["copie-cassee", "lisez-moi"]
    assert listed({}, {"nature": "link"}) == ["lien-casse", "lien-sans-titre", "site"]
    # Un répertoire : ses documents, ceux de ses sous-répertoires compris.
    assert listed({}, {"directory": "architecture"}) == [
        "architecture/casse/note",
        "architecture/principes/regles",
    ]
    assert listed({}, {"directory": "architecture/principes"}) == ["architecture/principes/regles"]
    assert listed({}, {"directory": "archi"}) == []
    assert listed({"path": "site"}, {}) == ["site"]
    kind = resolve_document_type("documentation")
    assert [f.name for f in kind.list_filters] == ["nature", "directory"]
    assert kind.list_filters[0].choices == ("local", "raw_copy", "link")
