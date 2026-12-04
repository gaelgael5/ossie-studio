"""Les thèmes dans l'index des documents (ticket docflow 12843b76, epic « Thèmes — des
répertoires thématiques de raccourcis vers la cartographie et la documentation ») : ce que
l'index retient du manifeste d'un thème (il porte la clé du thème et cite les éléments
référencés) et d'un document local, et les listes reconstruites depuis l'index, les mêmes
que celles des fichiers."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.doc_index.extract import INDEXER_VERSION, index_file
from ossie_studio.doc_index.search import IndexedDoc, Snapshot
from ossie_studio.documentation.format import Origin, dump_annex, dump_link
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface import theme_documents as mcp
from ossie_studio.mcp_surface.document_reads import resolve_document_type
from ossie_studio.mcp_surface.document_type_base import DocumentError, ListQuery
from ossie_studio.themes.format import (
    CARTO_MODEL,
    CARTO_OBJECT,
    DECISION,
    DOCUMENTATION,
    PROCESS,
    SEQUENCE,
    Reference,
    Theme,
    dump_manifest,
    local_documents,
    read_themes,
)
from ossie_studio.themes.indexed import (
    FACT,
    file_facts,
    local_documents_from_index,
    themes_from_index,
)

SLUG = "parcours-client"
MANIFEST = f"themes/{SLUG}/manifest.yaml"
NOTES = f"themes/{SLUG}/notes.md"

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
THEME = Theme(SLUG, "Parcours client", "Ce que traverse un client.", ALL)
EVERY = ListQuery({}, {})


# --- Ce que l'index retient de chaque fichier ----------------------------------------------


def test_le_manifeste_porte_la_cle_du_theme_et_cite_ses_elements() -> None:
    found = index_file(MANIFEST, dump_manifest(THEME).encode())
    [doc] = found.documents
    assert (doc.document_type, doc.identity, doc.name) == (
        "theme",
        {"slug": SLUG},
        "Parcours client",
    )
    assert doc.fields == {"readable": True, "references": 6}
    assert found.keys == [f"path:{MANIFEST}", f"theme:{SLUG}"]
    # Chaque référence est citée par la clé que l'élément porte dans l'index : le
    # supprimer fait revalider le manifeste.
    assert found.refs == [r.key for r in ALL]
    for reference, (path, content) in ELEMENTS.items():
        assert reference.key in index_file(path, content.encode()).keys, reference
    # Pour la liste : le thème tel que le service le lit.
    assert found.facts == {
        FACT: {
            "part": "manifest",
            "slug": SLUG,
            "readable": True,
            "label": "Parcours client",
            "description": "Ce que traverse un client.",
            "references": [r.mapping() for r in ALL],
        }
    }


def test_une_reference_mal_formee_n_est_pas_citee() -> None:
    """Écrite à la main, de type inconnu ou d'identité mal formée : elle reste dans le
    thème (les faits), mais ne désigne rien dans l'index."""
    text = (
        "label: Parcours\nreferences:\n"
        "- {type: carto_objet, id: application/APP-CRM}\n"
        "- {type: contrat, id: CTR-1}\n"
        "- {type: sequence, id: pas une clé}\n"
    )
    found = index_file(MANIFEST, text.encode())
    assert found.refs == [CRM.key]
    assert found.documents[0].fields == {"readable": True, "references": 3}
    assert found.facts is not None
    assert [r["type"] for r in found.facts[FACT]["references"]] == [
        "carto_objet",
        "sequence",
        "contrat",
    ]


@pytest.mark.parametrize("data", [b"label: [", b"- liste\n", b"\xff\xfe"])
def test_un_manifeste_illisible_reste_le_document_du_theme(data: bytes) -> None:
    found = index_file(MANIFEST, data)
    [doc] = found.documents
    assert (doc.document_type, doc.identity, doc.name) == ("theme", {"slug": SLUG}, SLUG)
    assert doc.fields == {"readable": False, "references": 0}
    assert (found.keys, found.refs) == ([f"path:{MANIFEST}", f"theme:{SLUG}"], [])
    assert found.facts == {FACT: {"part": "manifest", "slug": SLUG, "readable": False}}


def test_un_manifeste_sans_label_prend_son_slug() -> None:
    found = index_file(MANIFEST, b"description: Sans label.\n")
    assert found.documents[0].name == SLUG
    assert found.facts is not None and found.facts[FACT]["label"] == SLUG


def test_un_document_local_porte_sa_cle_et_son_titre() -> None:
    found = index_file(NOTES, b"# Notes de l'atelier\n\nLe texte.\n")
    [doc] = found.documents
    assert (doc.document_type, doc.identity, doc.name) == (
        "theme_document",
        {"theme": SLUG, "document": "notes"},
        "Notes de l'atelier",
    )
    assert doc.fields == {"theme": SLUG, "readable": True}
    assert (found.keys, found.refs) == ([f"path:{NOTES}", f"theme_document:{SLUG}/notes"], [])
    # Pour la liste : le titre, jamais le texte.
    assert found.facts == {
        FACT: {
            "part": "document",
            "slug": SLUG,
            "document": "notes",
            "readable": True,
            "title": "Notes de l'atelier",
        }
    }
    # Sans titre de niveau 1 : le slug. Pas en UTF-8 : le document reste, illisible.
    assert index_file(NOTES, b"Du texte.\n").documents[0].name == "notes"
    binary = index_file(NOTES, b"\xff\xfe")
    assert (binary.documents[0].name, binary.documents[0].fields["readable"]) == ("notes", False)


@pytest.mark.parametrize(
    "path",
    [
        "themes/fichier.txt",  # un fichier à la racine de `themes/`
        "themes/Mauvais Slug/manifest.yaml",  # un répertoire qui n'est pas un slug
        f"themes/{SLUG}/sous/note.md",  # un sous-répertoire
        f"themes/{SLUG}/sous/manifest.yaml",
        f"themes/{SLUG}/image.png",  # un fichier d'un autre genre
        f"themes/{SLUG}/README.md",  # un nom qui n'est pas un slug
        f"themes/{SLUG}/copie.extend.yaml",  # l'annexe d'une copie de raw
        f"themes/{SLUG}/site.link.yaml",  # un lien externe
    ],
)
def test_ce_qui_n_est_pas_d_un_theme_n_est_pas_un_document(path: str) -> None:
    found = index_file(path, b"label: X\n")
    assert (found.documents, found.keys, found.refs) == ([], [f"path:{path}"], [])
    assert found.facts is None and file_facts(path, b"label: X\n") is None


def test_les_faits_ne_concernent_que_les_themes() -> None:
    assert file_facts("documentation/guide.md", b"# X\n") is None
    assert file_facts("cartographie/modeles/vue.modele.yaml", b"id: vue\n") is None
    assert INDEXER_VERSION >= 23


# --- Les thèmes et les listes, par l'index comme par les fichiers --------------------------


def _put(root: Path, rel: str, data: str | bytes) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data.encode() if isinstance(data, str) else data)


def _snapshot(base: Path) -> Snapshot:
    """La vue de l'index d'une copie de travail : chaque fichier indexé par `index_file`,
    les faits de ceux de `themes/` (le préfixe que lit la liste)."""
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
        if rel.startswith("themes/"):
            files[rel] = (blob, found.facts)
    return Snapshot(tuple(found_docs), files)


def _space(root: Path) -> Path:
    """Des thèmes, leurs documents locaux, et tout ce que la lecture signale."""
    for path, content in ELEMENTS.values():
        _put(root, path, content)
    _put(root, MANIFEST, dump_manifest(THEME))
    _put(root, NOTES, "# Notes de l'atelier\n")
    _put(root, f"themes/{SLUG}/sans-titre.md", "Du texte.\n")
    _put(root, f"themes/{SLUG}/binaire.md", b"\xff\xfe")
    _put(root, f"themes/{SLUG}/copie.md", "# Copie\n")
    _put(root, f"themes/{SLUG}/copie.extend.yaml", dump_annex(Origin("crm", "README.md", "abc")))
    _put(root, f"themes/{SLUG}/site.link.yaml", dump_link("Le site", "https://site.example.org"))
    _put(root, f"themes/{SLUG}/double.md", "# Double\n")
    _put(root, f"themes/{SLUG}/double.link.yaml", dump_link("D", "https://x.example"))
    _put(root, f"themes/{SLUG}/image.png", b"\x89PNG")
    _put(root, f"themes/{SLUG}/README.md", "# X\n")
    _put(root, f"themes/{SLUG}/sous/note.md", "# Note\n")
    _put(root, "themes/atelier/manifest.yaml", "label: Atelier facturation\n")
    _put(root, "themes/atelier/compte-rendu.md", "# Compte rendu\n")
    _put(root, "themes/elan/manifest.yaml", "label: Élan\nreferences:\n- {type: zzz, id: x}\n")
    _put(root, "themes/zzz/manifest.yaml", "description: Sans label.\n")
    _put(root, "themes/casse/manifest.yaml", "- liste\n")
    _put(root, "themes/casse/note.md", "# Note\n")
    _put(root, "themes/sans-manifeste/note.md", "# Note\n")
    _put(root, "themes/Mauvais Slug/manifest.yaml", "label: X\n")
    _put(root, "themes/fichier.txt", "x\n")
    return root


def test_les_themes_de_l_index_sont_ceux_des_fichiers(tmp_path: Path) -> None:
    root = _space(tmp_path)
    files = _snapshot(root).files
    themes = read_themes(root).themes
    assert themes_from_index(files) == themes
    # Triés par label, sans casse ni accents ; un thème sans label prend son slug.
    assert [(t.slug, t.label) for t in themes] == [
        ("atelier", "Atelier facturation"),
        ("elan", "Élan"),
        (SLUG, "Parcours client"),
        ("zzz", "zzz"),
    ]
    local = local_documents_from_index(files)
    for theme in themes:
        assert local.get(theme.slug, []) == local_documents(root, theme.slug), theme.slug
    # Un Markdown et son annexe : une copie de raw, pas un document local. Le Markdown
    # l'emporte sur un lien de même slug.
    assert [d.id for d in local[SLUG]] == ["binaire", "double", "notes", "sans-titre"]
    assert [d.title for d in local[SLUG]] == [
        "binaire",
        "Double",
        "Notes de l'atelier",
        "sans-titre",
    ]


def test_la_liste_par_l_index_est_celle_des_fichiers(tmp_path: Path) -> None:
    """`list_documents` lit les thèmes et leurs documents locaux dans l'index : mêmes
    éléments, mêmes champs, même version (celle de read_document)."""
    theme_kind, document_kind = (resolve_document_type(n) for n in ("theme", "theme_document"))
    assert theme_kind.index_lister is mcp.themes_indexed and theme_kind.lister is mcp.themes
    assert document_kind.index_lister is mcp.theme_documents_indexed
    assert (theme_kind.index_facts, document_kind.index_facts) == ("themes/", "themes/")
    root = _space(tmp_path)
    snap = _snapshot(root)
    from_files = mcp.themes(root, EVERY)
    assert mcp.themes_indexed(snap, EVERY) == from_files
    assert [i.identity["slug"] for i in from_files] == ["atelier", "elan", SLUG, "zzz"]
    parcours = from_files[2]
    assert (parcours.name, parcours.path) == ("Parcours client", MANIFEST)
    assert parcours.summary == {
        "description": "Ce que traverse un client.",
        "reference_count": 6,
        "references_by_type": {
            "carto_objet": 1,
            "carto_modele": 1,
            "sequence": 1,
            "processus": 1,
            "decision": 1,
            "documentation": 1,
        },
        "documents": ["binaire", "double", "notes", "sans-titre"],
    }
    # La recherche porte aussi sur l'identité des éléments et le titre des documents.
    assert "application/APP-CRM" in parcours.text and "Notes de l'atelier" in parcours.text
    documents = mcp.theme_documents(root, EVERY)
    assert mcp.theme_documents_indexed(snap, EVERY) == documents
    # Par thème puis par slug ; les documents d'un répertoire sans manifeste lisible ne
    # sont pas ceux d'un thème.
    assert [(i.identity["theme"], i.identity["document"]) for i in documents] == [
        ("atelier", "compte-rendu"),
        (SLUG, "binaire"),
        (SLUG, "double"),
        (SLUG, "notes"),
        (SLUG, "sans-titre"),
    ]
    report = documents[0]
    assert (report.name, report.path) == ("Compte rendu", "themes/atelier/compte-rendu.md")
    assert report.summary == {"theme_label": "Atelier facturation"}
    # La version : celle de read_document.
    read = theme_kind.store.read(root, theme_kind.locate(root, {"slug": SLUG}))
    assert read is not None and read.version == parcours.version
    identity = {"theme": "atelier", "document": "compte-rendu"}
    read = document_kind.store.read(root, document_kind.locate(root, identity))
    assert read is not None and read.version == report.version


def test_filtres_de_la_liste(tmp_path: Path) -> None:
    root = _space(tmp_path)
    snap = _snapshot(root)

    def listed(identity: dict[str, str], filters: dict[str, object]) -> list[str]:
        query = ListQuery(identity, filters)
        found = [i.identity["slug"] for i in mcp.themes_indexed(snap, query)]
        assert found == [i.identity["slug"] for i in mcp.themes(root, query)]
        return found

    # « contains » : les thèmes qui référencent un élément.
    assert listed({}, {"contains": CRM.mapping()}) == [SLUG]
    assert listed({}, {"contains": {"type": "zzz", "id": "x"}}) == ["elan"]
    assert listed({}, {"contains": {"type": "carto_objet", "id": "application/APP-ERP"}}) == []
    assert listed({"slug": "atelier"}, {}) == ["atelier"]
    with pytest.raises(DocumentError) as refused:
        mcp.themes(root, ListQuery({}, {"contains": {"key": "APP-CRM"}}))
    assert (refused.value.code, refused.value.field) == (
        "list_filter_invalid",
        "$.filters.contains",
    )
    kind = resolve_document_type("theme")
    assert [(f.name, f.type) for f in kind.list_filters] == [("contains", "object")]
    # Les documents d'un thème : l'identité partielle.
    query = ListQuery({"theme": "atelier"}, {})
    assert [i.identity["document"] for i in mcp.theme_documents_indexed(snap, query)] == [
        "compte-rendu"
    ]
    query = ListQuery({"document": "notes"}, {})
    assert [i.identity["theme"] for i in mcp.theme_documents(root, query)] == [SLUG]
