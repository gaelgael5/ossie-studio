"""Format et rangement des documents de l'espace Documentation (enabler docflow e51e0eab,
epic « Documentation » 7609b4d5).

Trois natures (local, copie de raw, lien externe) lues et écrites par un service commun ;
la nature se lit dans les noms de fichiers ; une copie garde sa liaison avec l'original
(source, chemin, empreinte) et reste lisible quand il a disparu ; un lien sans URL valide
est refusé ; un document se déplace sans perdre sa nature ni sa liaison.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.authz.catalog import ALL_CAPABILITIES, SPACE_SCOPED
from ossie_studio.authz.paths import write_capabilities
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.documentation.format import (
    NATURE_LINK,
    NATURE_LOCAL,
    NATURE_RAW_COPY,
    ORIGIN_CHANGED,
    ORIGIN_CURRENT,
    ORIGIN_MISSING,
    ORIGIN_UNKNOWN,
    DocumentationError,
    Origin,
    create_directory,
    delete_directory,
    delete_document,
    document_of_path,
    dump_annex,
    dump_link,
    find_document,
    is_valid_id,
    is_valid_url,
    markdown_title,
    move_document,
    origin_state,
    parse_annex,
    read_document,
    read_tree,
    rename_directory,
    save_link,
    save_local,
    save_raw_copy,
)
from ossie_studio.drafts.validation import ParseableRule
from ossie_studio.sources.collect_core import checksum
from tests.link_repo import SECRET_TEXT, LinkedTree, linked_tree

GUIDE ="# Guide d'architecture\n\nLe texte.\n"
README = "# Lisez-moi\n\nVersion 1.\n"
ORIGIN = Origin("crm", "README.md", checksum(README.encode()))


def _raw(readme: str | None = README) -> RawContracts:
    files = {"docs/README.md": readme} if readme is not None else {}
    return RawContracts.from_files({"crm": files})


def _source(root: Path, slug: str = "crm") -> None:
    manifest = root / "sources" / slug / "manifest.yaml"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text("slug: crm\n", encoding="utf-8")


def _code(refused: pytest.ExceptionInfo[DocumentationError]) -> str:
    return refused.value.code


# --- Identités, titres, adresses -----------------------------------------------------------


def test_identites() -> None:
    assert is_valid_id("guide")
    assert is_valid_id("architecture/principes/guide-2")
    assert is_valid_id("a/" * 8 + "b")  # huit répertoires imbriqués, au plus
    for bad in ("", "Guide", "a//b", "a/../b", "/a", "a/", "a b", "a/" * 9 + "b"):
        assert not is_valid_id(bad), bad
    assert document_of_path("documentation/a/guide.md") == "a/guide"
    assert document_of_path("documentation/a/guide.extend.yaml") == "a/guide"
    assert document_of_path("documentation/lien.link.yaml") == "lien"
    assert document_of_path("documentation/a/repertoire.yaml") is None
    assert document_of_path("contrats/a/guide.md") is None
    assert document_of_path("themes/t/note.md", base="themes/t") == "note"


def test_titre_du_markdown() -> None:
    assert markdown_title(GUIDE) == "Guide d'architecture"
    assert markdown_title("intro\n\n# Titre #\n\n# Autre\n") == "Titre"
    assert markdown_title("```\n# pas un titre\n```\n## Niveau 2\n") == ""
    assert markdown_title("") == ""


def test_url_valide() -> None:
    assert is_valid_url("https://confluence.example.com/x/abc?d=1#e")
    assert is_valid_url("http://intranet/wiki")
    for bad in ("", "confluence.example.com", "ftp://x.y/z", "https://", "https://a b.c", "x:y"):
        assert not is_valid_url(bad), bad
    assert not is_valid_url("https://example.com/" + "a" * 2048)


# --- Les trois natures -----------------------------------------------------------------------


def test_trois_natures_ecrites_et_relues(tmp_path: Path) -> None:
    local = save_local(tmp_path, "architecture/guide", GUIDE, create=True)
    copy = save_raw_copy(tmp_path, "architecture/lisez-moi", ORIGIN, README, create=True)
    link = save_link(
        tmp_path, "wiki", " Espace Confluence ", "https://confluence.example.com/x", create=True
    )
    assert (local.nature, local.title, local.readonly) == (
        NATURE_LOCAL,
        "Guide d'architecture",
        False,
    )
    assert (copy.nature, copy.title, copy.readonly) == (NATURE_RAW_COPY, "Lisez-moi", True)
    assert copy.origin == ORIGIN
    assert (link.nature, link.title, link.url) == (
        NATURE_LINK,
        "Espace Confluence",
        "https://confluence.example.com/x",
    )
    # Le rangement : un Markdown pur, une annexe pour la copie, un fichier pour le lien.
    assert (tmp_path / "documentation/architecture/guide.md").read_text(encoding="utf-8") == GUIDE
    assert (tmp_path / "documentation/architecture/lisez-moi.md").read_text("utf-8") == README
    assert (tmp_path / "documentation/architecture/lisez-moi.extend.yaml").read_text("utf-8") == (
        "version: 1\norigine:\n  source: crm\n  chemin: README.md\n"
        f"  empreinte: {ORIGIN.checksum}\n"
    )
    assert (tmp_path / "documentation/wiki.link.yaml").read_text(encoding="utf-8") == (
        "titre: Espace Confluence\nurl: https://confluence.example.com/x\n"
    )
    tree = read_tree(tmp_path)
    assert [(d.id, d.nature) for d in tree.documents] == [
        ("architecture/guide", NATURE_LOCAL),
        ("architecture/lisez-moi", NATURE_RAW_COPY),
        ("wiki", NATURE_LINK),
    ]
    assert [(d.id, d.title, d.declared) for d in tree.directories] == [
        ("architecture", "architecture", False)
    ]
    assert tree.problems == []
    assert read_document(tmp_path, "architecture/guide") == (local, GUIDE)
    assert read_document(tmp_path, "architecture/lisez-moi") == (copy, README)
    assert read_document(tmp_path, "wiki") == (link, "")


def test_nature_sans_ouvrir_le_contenu(tmp_path: Path) -> None:
    """La nature vient des noms de fichiers : un Markdown illisible garde la sienne."""
    base = tmp_path / "documentation"
    base.mkdir()
    (base / "local.md").write_bytes(b"\xff\xfe")
    (base / "copie.md").write_bytes(b"\xff\xfe")
    (base / "copie.extend.yaml").write_text(dump_annex(ORIGIN), encoding="utf-8")
    tree = read_tree(tmp_path)
    assert [(d.id, d.nature, d.title) for d in tree.documents] == [
        ("copie", NATURE_RAW_COPY, "copie"),
        ("local", NATURE_LOCAL, "local"),
    ]
    assert {(p.path, p.code) for p in tree.problems} == {
        ("documentation/local.md", "documentation_unreadable"),
        ("documentation/copie.md", "documentation_unreadable"),
    }
    with pytest.raises(DocumentationError) as refused:
        read_document(tmp_path, "local")
    assert _code(refused) == "documentation_unreadable"


def test_ecriture_deterministe(tmp_path: Path) -> None:
    assert dump_link("Wiki : équipe", "https://x.example/a") == (
        "titre: 'Wiki : équipe'\nurl: https://x.example/a\n"
    )
    assert parse_annex(dump_annex(ORIGIN)) == ORIGIN
    save_link(tmp_path, "wiki", "Wiki", "https://x.example/a", create=True)
    before = (tmp_path / "documentation/wiki.link.yaml").read_bytes()
    save_link(tmp_path, "wiki", "Wiki", "https://x.example/a", create=False)
    assert (tmp_path / "documentation/wiki.link.yaml").read_bytes() == before


def test_espace_sans_documentation(tmp_path: Path) -> None:
    tree = read_tree(tmp_path)
    assert (tree.directories, tree.documents, tree.problems) == ([], [], [])
    assert find_document(tmp_path, "guide") is None
    with pytest.raises(DocumentationError) as refused:
        read_document(tmp_path, "guide")
    assert _code(refused) == "documentation_not_found"


# --- Refus à l'écriture ---------------------------------------------------------------------


def test_lien_sans_url_valide_refuse(tmp_path: Path) -> None:
    for url in ("", "   ", "confluence.example.com/x", "ftp://x.example/a"):
        with pytest.raises(DocumentationError) as refused:
            save_link(tmp_path, "wiki", "Wiki", url, create=True)
        assert _code(refused) == "documentation_link_url_invalid", url
    with pytest.raises(DocumentationError) as untitled:
        save_link(tmp_path, "wiki", "  ", "https://x.example/a", create=True)
    assert _code(untitled) == "documentation_link_title_missing"
    with pytest.raises(DocumentationError) as long:
        save_link(tmp_path, "wiki", "t" * 201, "https://x.example/a", create=True)
    assert _code(long) == "documentation_title_too_long"
    assert not (tmp_path / "documentation").exists()


def test_refus_a_l_ecriture(tmp_path: Path) -> None:
    save_local(tmp_path, "guide", GUIDE, create=True)
    save_raw_copy(tmp_path, "copie", ORIGIN, README, create=True)
    save_link(tmp_path, "wiki", "Wiki", "https://x.example/a", create=True)
    cases = [
        (lambda: save_local(tmp_path, "Mauvais Nom", "x", create=True), "documentation_id_invalid"),
        # Un slug ne désigne qu'un document du répertoire, quelle que soit sa nature.
        (lambda: save_local(tmp_path, "wiki", "x", create=True), "documentation_document_exists"),
        (
            lambda: save_link(tmp_path, "guide", "G", "https://x.example", create=True),
            "documentation_document_exists",
        ),
        (
            lambda: save_raw_copy(tmp_path, "guide", ORIGIN, "x", create=True),
            "documentation_document_exists",
        ),
        (lambda: save_local(tmp_path, "absent", "x", create=False), "documentation_not_found"),
        # Une copie de raw est en lecture seule.
        (lambda: save_local(tmp_path, "copie", "x", create=False), "documentation_readonly"),
        (lambda: save_local(tmp_path, "wiki", "x", create=False), "documentation_nature_mismatch"),
        (
            lambda: save_link(tmp_path, "guide", "G", "https://x.example", create=False),
            "documentation_nature_mismatch",
        ),
        # On ne rafraîchit qu'une copie.
        (
            lambda: save_raw_copy(tmp_path, "guide", ORIGIN, "x", create=False),
            "documentation_not_raw_copy",
        ),
        (
            lambda: save_raw_copy(tmp_path, "autre", Origin("crm", "", "abc"), "x", create=True),
            "documentation_origin_invalid",
        ),
        (
            lambda: save_raw_copy(
                tmp_path, "autre", Origin("crm", "../x.md", "a"), "x", create=True
            ),
            "documentation_origin_invalid",
        ),
        (lambda: delete_document(tmp_path, "absent"), "documentation_not_found"),
    ]
    for call, code in cases:
        with pytest.raises(DocumentationError) as refused:
            call()
        assert _code(refused) == code
    # Rien n'a changé.
    assert (tmp_path / "documentation/copie.md").read_text(encoding="utf-8") == README
    assert sorted(p.name for p in (tmp_path / "documentation").iterdir()) == [
        "copie.extend.yaml",
        "copie.md",
        "guide.md",
        "wiki.link.yaml",
    ]


# --- Copie de raw : la liaison ---------------------------------------------------------------


def test_etat_de_l_original(tmp_path: Path) -> None:
    _source(tmp_path)
    copy = save_raw_copy(tmp_path, "lisez-moi", ORIGIN, README, create=True)
    assert origin_state(tmp_path, copy.origin, _raw()) == ORIGIN_CURRENT
    assert (
        origin_state(tmp_path, copy.origin, _raw("# Lisez-moi\n\nVersion 2.\n")) == ORIGIN_CHANGED
    )
    # Raw pas connu ici : on ne dit rien, surtout pas « disparu ».
    assert origin_state(tmp_path, copy.origin, None) == ORIGIN_UNKNOWN


def test_copie_dont_l_original_a_disparu_reste_lisible(tmp_path: Path) -> None:
    _source(tmp_path)
    save_raw_copy(tmp_path, "lisez-moi", ORIGIN, README, create=True)
    # Le fichier n'est plus dans raw.
    copy, text = read_document(tmp_path, "lisez-moi")
    assert text == README
    assert origin_state(tmp_path, copy.origin, _raw(None)) == ORIGIN_MISSING
    # La source n'est plus dans la vue.
    (tmp_path / "sources/crm/manifest.yaml").unlink()
    assert origin_state(tmp_path, copy.origin, _raw()) == ORIGIN_MISSING
    assert read_document(tmp_path, "lisez-moi")[1] == README


def test_annexe_illisible_la_copie_reste_en_lecture_seule(tmp_path: Path) -> None:
    save_raw_copy(tmp_path, "lisez-moi", ORIGIN, README, create=True)
    annex = tmp_path / "documentation/lisez-moi.extend.yaml"
    for broken in (
        "origine: [",
        "version: 2\norigine: {source: crm}\n",
        "origine:\n  source: crm\n",
    ):
        annex.write_text(broken, encoding="utf-8")
        tree = read_tree(tmp_path)
        copy = tree.documents[0]
        assert (copy.nature, copy.origin, copy.readonly) == (NATURE_RAW_COPY, None, True)
        assert [(p.path, p.code) for p in tree.problems] == [
            ("documentation/lisez-moi.extend.yaml", "documentation_annex_invalid")
        ]
        assert tree.problems_of(copy) == tree.problems
        assert origin_state(tmp_path, copy.origin, _raw()) == ORIGIN_MISSING
        with pytest.raises(DocumentationError) as refused:
            save_local(tmp_path, "lisez-moi", "x", create=False)
        assert _code(refused) == "documentation_readonly"


def test_rafraichir_remplace_le_contenu_et_la_liaison(tmp_path: Path) -> None:
    _source(tmp_path)
    save_raw_copy(tmp_path, "lisez-moi", ORIGIN, README, create=True)
    newer = "# Lisez-moi\n\nVersion 2.\n"
    assert origin_state(tmp_path, ORIGIN, _raw(newer)) == ORIGIN_CHANGED
    refreshed = save_raw_copy(
        tmp_path,
        "lisez-moi",
        Origin("crm", "README.md", checksum(newer.encode())),
        newer,
        create=False,
    )
    assert read_document(tmp_path, "lisez-moi") == (refreshed, newer)
    assert origin_state(tmp_path, refreshed.origin, _raw(newer)) == ORIGIN_CURRENT


def test_deux_copies_du_meme_original_sont_independantes(tmp_path: Path) -> None:
    _source(tmp_path)
    save_raw_copy(tmp_path, "a/lisez-moi", ORIGIN, README, create=True)
    save_raw_copy(tmp_path, "b/lisez-moi", ORIGIN, README, create=True)
    newer = "# Lisez-moi\n\nVersion 2.\n"
    save_raw_copy(
        tmp_path, "a/lisez-moi", Origin("crm", "README.md", checksum(newer.encode())), newer,
        create=False,
    )  # fmt: skip
    states = {
        d.id: origin_state(tmp_path, d.origin, _raw(newer)) for d in read_tree(tmp_path).documents
    }
    assert states == {"a/lisez-moi": ORIGIN_CURRENT, "b/lisez-moi": ORIGIN_CHANGED}


# --- Déplacer, supprimer ---------------------------------------------------------------------


def test_deplacer_garde_la_nature_et_la_liaison(tmp_path: Path) -> None:
    _source(tmp_path)
    create_directory(tmp_path, "archives", "Archives")
    save_raw_copy(tmp_path, "lisez-moi", ORIGIN, README, create=True)
    save_link(tmp_path, "wiki", "Wiki", "https://x.example/a", create=True)
    save_local(tmp_path, "guide", GUIDE, create=True)

    copy = move_document(tmp_path, "lisez-moi", "archives")
    assert (copy.id, copy.nature, copy.origin) == ("archives/lisez-moi", NATURE_RAW_COPY, ORIGIN)
    assert origin_state(tmp_path, copy.origin, _raw()) == ORIGIN_CURRENT
    assert read_document(tmp_path, "archives/lisez-moi")[1] == README
    link = move_document(tmp_path, "wiki", "archives")
    assert (link.id, link.nature, link.url) == ("archives/wiki", NATURE_LINK, "https://x.example/a")
    local = move_document(tmp_path, "guide", "archives")
    assert (local.id, local.nature, local.title) == (
        "archives/guide",
        NATURE_LOCAL,
        "Guide d'architecture",
    )
    assert sorted(p.name for p in (tmp_path / "documentation").iterdir()) == ["archives"]
    # Retour à la racine ; rester sur place ne change rien.
    assert move_document(tmp_path, "archives/guide", "").id == "guide"
    assert move_document(tmp_path, "guide", "").id == "guide"


def test_deplacer_refus(tmp_path: Path) -> None:
    create_directory(tmp_path, "archives")
    save_local(tmp_path, "guide", GUIDE, create=True)
    save_link(tmp_path, "archives/guide", "G", "https://x.example", create=True)
    for directory, code in (
        ("archives", "documentation_document_exists"),
        ("absent", "documentation_directory_not_found"),
        ("Pas Un Slug", "documentation_directory_invalid"),
    ):
        with pytest.raises(DocumentationError) as refused:
            move_document(tmp_path, "guide", directory)
        assert _code(refused) == code, directory
    with pytest.raises(DocumentationError) as absent:
        move_document(tmp_path, "absent", "archives")
    assert _code(absent) == "documentation_not_found"
    assert find_document(tmp_path, "guide") is not None


def test_supprimer_un_document_retire_tous_ses_fichiers(tmp_path: Path) -> None:
    save_raw_copy(tmp_path, "a/lisez-moi", ORIGIN, README, create=True)
    save_local(tmp_path, "guide", GUIDE, create=True)
    delete_document(tmp_path, "a/lisez-moi")
    # Le répertoire vidé reste : son manifeste le fait exister dans Git.
    assert sorted(p.name for p in (tmp_path / "documentation/a").iterdir()) == ["repertoire.yaml"]
    tree = read_tree(tmp_path)
    assert [d.id for d in tree.documents] == ["guide"]
    assert [(d.id, d.title, d.declared) for d in tree.directories] == [("a", "a", True)]


# --- Répertoires -----------------------------------------------------------------------------


def test_repertoires(tmp_path: Path) -> None:
    created = create_directory(tmp_path, "architecture", " Guides d'architecture ")
    assert (created.id, created.title, created.declared) == (
        "architecture",
        "Guides d'architecture",
        True,
    )
    assert (tmp_path / "documentation/architecture/repertoire.yaml").read_text("utf-8") == (
        "titre: Guides d'architecture\n"
    )
    create_directory(tmp_path, "architecture/principes/socle")
    tree = read_tree(tmp_path)
    assert [(d.id, d.title, d.parent, d.declared) for d in tree.directories] == [
        ("architecture", "Guides d'architecture", "", True),
        ("architecture/principes", "principes", "architecture", False),
        ("architecture/principes/socle", "socle", "architecture/principes", True),
    ]
    # Renommer change le nom affiché, jamais le slug.
    renamed = rename_directory(tmp_path, "architecture", "Architecture")
    assert (renamed.id, renamed.title) == ("architecture", "Architecture")
    assert read_tree(tmp_path).directory("architecture") == renamed
    for call, code in (
        (lambda: create_directory(tmp_path, "architecture"), "documentation_directory_exists"),
        (lambda: create_directory(tmp_path, ""), "documentation_directory_invalid"),
        (lambda: create_directory(tmp_path, "Avec Espace"), "documentation_directory_invalid"),
        (lambda: create_directory(tmp_path, "x", "t" * 201), "documentation_title_too_long"),
        (lambda: rename_directory(tmp_path, "absent", "A"), "documentation_directory_not_found"),
        (lambda: delete_directory(tmp_path, "absent"), "documentation_directory_not_found"),
    ):
        with pytest.raises(DocumentationError) as refused:
            call()
        assert _code(refused) == code


def test_supprimer_un_repertoire_non_vide_demande_confirmation(tmp_path: Path) -> None:
    create_directory(tmp_path, "a/b")
    save_local(tmp_path, "a/b/guide", GUIDE, create=True)
    save_link(tmp_path, "a/wiki", "Wiki", "https://x.example", create=True)
    with pytest.raises(DocumentationError) as refused:
        delete_directory(tmp_path, "a")
    assert _code(refused) == "documentation_directory_not_empty"
    assert refused.value.args_dict == {"directory": "a", "count": "3"}
    assert find_document(tmp_path, "a/b/guide") is not None
    delete_directory(tmp_path, "a/b", recursive=True)
    assert [d.id for d in read_tree(tmp_path).documents] == ["a/wiki"]
    delete_directory(tmp_path, "a", recursive=True)
    assert not (tmp_path / "documentation/a").exists()
    # Un répertoire vide se supprime sans confirmation.
    create_directory(tmp_path, "vide")
    delete_directory(tmp_path, "vide")
    assert read_tree(tmp_path).directories == []


def test_repertoire_de_fichiers_non_reconnus_demande_confirmation(tmp_path: Path) -> None:
    """Ticket 56d1bf8f : « un fichier que rien ne reconnaît est signalé, jamais supprimé »
    — le compte annoncé porte sur tout ce que la suppression effacerait."""
    create_directory(tmp_path, "archi", "Architecture")
    folder = tmp_path / "documentation/archi"
    (folder / "schema.png").write_bytes(b"\x89PNG")
    (folder / "Guide.md").write_text("# Guide\n")
    with pytest.raises(DocumentationError) as refused:
        delete_directory(tmp_path, "archi")
    assert refused.value.args_dict == {"directory": "archi", "count": "2"}
    assert sorted(f.name for f in folder.iterdir()) == ["Guide.md", "repertoire.yaml", "schema.png"]
    delete_directory(tmp_path, "archi", recursive=True)
    assert not folder.exists()


@pytest.mark.parametrize(
    "layout",
    [
        {"notes.txt": "x"},  # autre extension
        {"Mal_Nomme.md": "# x\n"},  # nom invalide
        {"orpheline.extend.yaml": "version: 1\n"},  # annexe seule
        {".gitkeep": ""},  # fichier caché
        {"Sous_Dossier/a.md": "# a\n"},  # sous-répertoire au nom invalide
        {"sous/image.png": "x"},  # sous-répertoire de fichiers non reconnus
    ],
)
def test_contenu_non_reconnu_compte_rien_supprime(tmp_path: Path, layout: dict[str, str]) -> None:
    create_directory(tmp_path, "archi")
    folder = tmp_path / "documentation/archi"
    for rel, text in layout.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(text)
    with pytest.raises(DocumentationError) as refused:
        delete_directory(tmp_path, "archi")
    assert _code(refused) == "documentation_directory_not_empty"
    assert int(refused.value.args_dict["count"]) >= 1
    for rel in layout:
        assert (folder / rel).exists()


def test_lien_symbolique_compte_sans_etre_suivi(tmp_path: Path) -> None:
    create_directory(tmp_path, "archi")
    outside = tmp_path / "ailleurs"
    (outside / "sous").mkdir(parents=True)
    (outside / "sous/a.md").write_text("# a\n")
    (tmp_path / "documentation/archi/lien.md").symlink_to(outside / "sous/a.md")
    (tmp_path / "documentation/archi/dossier").symlink_to(outside / "sous")
    with pytest.raises(DocumentationError) as refused:
        delete_directory(tmp_path, "archi")
    # Les deux liens, pas le contenu de leur cible.
    assert refused.value.args_dict["count"] == "2"


def test_repertoire_au_seul_manifeste_supprime_sans_confirmation(tmp_path: Path) -> None:
    create_directory(tmp_path, "archi", "Architecture")
    delete_directory(tmp_path, "archi")
    assert not (tmp_path / "documentation/archi").exists()
    (tmp_path / "documentation/nu").mkdir(parents=True)
    delete_directory(tmp_path, "nu")
    assert not (tmp_path / "documentation/nu").exists()


# --- Liens symboliques du dépôt (ticket 15e80eea) ---------------------------------------------
# Un lien poussé sur la forge n'est jamais suivi : ni lu, ni écrit, ni supprimé.


def _linked_documentation(tmp_path: Path) -> LinkedTree:
    return linked_tree(
        tmp_path,
        files={"documentation/ok/guide.md": GUIDE},
        links={
            "documentation/secret.md": "{secret}",  # cible absolue
            "documentation/relatif.md": "../../serveur/secret.env",  # relatif, sort de la vue
            "documentation/interne.md": "ok/guide.md",  # la cible reste dans la vue
            "documentation/casse.md": "nulle-part.md",  # lien cassé
            "documentation/chaine.md": "secret.md",  # chaîne de liens
            "documentation/lie": "{outside}",  # répertoire lié
            "documentation/ok/repertoire.yaml": "{outside}/titre.yaml",  # manifeste lié
        },
        outside_files={"passwd.md": "# root:x:0:0\n", "titre.yaml": "titre: TITRE SECRET\n"},
    )


LINKED_IDS = ("secret", "relatif", "interne", "casse", "chaine", "lie/passwd")


def test_document_derriere_un_lien_introuvable_et_jamais_lu(tmp_path: Path) -> None:
    tree = _linked_documentation(tmp_path)
    # Sans garde, ces lectures suivent le lien : le fichier du serveur est bien là.
    assert (tree.root / "documentation/secret.md").read_text() == SECRET_TEXT
    assert (tree.root / "documentation/lie/passwd.md").is_file()
    for doc_id in LINKED_IDS:
        assert find_document(tree.root, doc_id) is None, doc_id
        with pytest.raises(DocumentationError) as refused:
            read_document(tree.root, doc_id)
        assert _code(refused) == "documentation_not_found", doc_id
    read = read_tree(tree.root)
    assert [d.id for d in read.documents] == ["ok/guide"]
    # Le manifeste lié d'un répertoire n'est pas lu : son slug reste son nom.
    assert [(d.id, d.title) for d in read.directories] == [("ok", "ok")]
    assert "SECRET" not in repr(read)


def test_documentation_derriere_un_repertoire_lie_vide_et_non_lue(tmp_path: Path) -> None:
    tree = linked_tree(
        tmp_path,
        files={"README.txt": "x\n"},
        links={"documentation": "{outside}"},
        outside_files={"passwd.md": "# root:x:0:0\n"},
    )
    assert (tree.root / "documentation/passwd.md").is_file()
    read = read_tree(tree.root)
    assert (read.documents, read.directories, read.problems) == ([], [], [])
    assert find_document(tree.root, "passwd") is None


def test_ecritures_a_travers_un_lien_refusees_sans_rien_toucher_dehors(tmp_path: Path) -> None:
    tree = _linked_documentation(tmp_path)
    refusals = [
        lambda: save_local(tree.root, "lie/nouveau", "# X\n", create=True),
        lambda: save_local(tree.root, "secret", "# X\n", create=True),
        lambda: save_local(tree.root, "casse", "# X\n", create=True),
        lambda: save_link(tree.root, "lie/wiki", "W", "https://x.example", create=True),
        lambda: save_raw_copy(tree.root, "lie/copie", ORIGIN, README, create=True),
        lambda: create_directory(tree.root, "lie"),
        lambda: create_directory(tree.root, "lie/sous"),
    ]
    for attempt in refusals:
        with pytest.raises(DocumentationError) as refused:
            attempt()
        assert _code(refused) == "draft_path_invalid"
    # Le répertoire lié n'existe pas pour l'espace : ni renommé, ni supprimé, ni cible
    # d'un déplacement.
    not_found = [
        lambda: rename_directory(tree.root, "lie", "Autre nom"),
        lambda: delete_directory(tree.root, "lie", recursive=True),
        lambda: move_document(tree.root, "ok/guide", "lie"),
    ]
    for attempt in not_found:
        with pytest.raises(DocumentationError) as refused:
            attempt()
        assert _code(refused) == "documentation_directory_not_found"
    # Un document lié est introuvable : ni modifié, ni déplacé, ni supprimé.
    for attempt in (
        lambda: save_local(tree.root, "secret", "# X\n", create=False),
        lambda: move_document(tree.root, "secret", "ok"),
        lambda: delete_document(tree.root, "secret"),
    ):
        with pytest.raises(DocumentationError) as refused:
            attempt()
        assert _code(refused) == "documentation_not_found"
    assert tree.intact()
    assert (tree.root / "documentation/lie").is_symlink()
    assert (tree.root / "documentation/secret.md").is_symlink()


def test_deplacer_sur_un_lien_refuse(tmp_path: Path) -> None:
    """Le fichier d'arrivée est un lien : le déplacement ne le remplace pas."""
    tree = linked_tree(
        tmp_path,
        files={"documentation/guide.md": GUIDE, "documentation/ok/repertoire.yaml": "titre: OK\n"},
        links={"documentation/ok/guide.md": "{secret}"},
    )
    with pytest.raises(DocumentationError) as refused:
        move_document(tree.root, "guide", "ok")
    assert _code(refused) == "draft_path_invalid"
    assert tree.intact()
    assert (tree.root / "documentation/guide.md").is_file()


# --- Fichiers écrits à la main ---------------------------------------------------------------


def test_problemes_vus_a_la_lecture(tmp_path: Path) -> None:
    base = tmp_path / "documentation"
    (base / "Mauvais Rep").mkdir(parents=True)
    (base / "ok").mkdir()
    (base / "ok/repertoire.yaml").write_text("titre: [", encoding="utf-8")
    (base / "README.md").write_text("# X\n", encoding="utf-8")
    (base / "image.png").write_bytes(b"\x89PNG")
    (base / ".gitkeep").write_text("", encoding="utf-8")
    (base / "seule.extend.yaml").write_text(dump_annex(ORIGIN), encoding="utf-8")
    (base / "double.md").write_text("# Double\n", encoding="utf-8")
    (base / "double.link.yaml").write_text(dump_link("D", "https://x.example"), encoding="utf-8")
    (base / "lien.link.yaml").write_text("titre: ''\nurl: pas-une-url\n", encoding="utf-8")
    (base / "casse.link.yaml").write_text("- liste\n", encoding="utf-8")
    tree = read_tree(tmp_path)
    assert sorted((p.path.removeprefix("documentation/"), p.code) for p in tree.problems) == [
        ("Mauvais Rep", "documentation_directory_name_invalid"),
        ("README.md", "documentation_name_invalid"),
        ("casse.link.yaml", "documentation_link_unreadable"),
        ("double.link.yaml", "documentation_slug_duplicate"),
        ("image.png", "documentation_file_unknown"),
        ("lien.link.yaml", "documentation_link_title_missing"),
        ("lien.link.yaml", "documentation_link_url_invalid"),
        ("ok/repertoire.yaml", "documentation_directory_unreadable"),
        ("seule.extend.yaml", "documentation_annex_orphan"),
    ]
    # Ce qui se lit reste lu : le Markdown l'emporte sur le lien de même slug.
    assert [(d.id, d.nature, d.title) for d in tree.documents] == [
        ("casse", NATURE_LINK, "casse"),
        ("double", NATURE_LOCAL, "Double"),
        ("lien", NATURE_LINK, "lien"),
    ]
    assert [(d.id, d.title, d.declared) for d in tree.directories] == [("ok", "ok", True)]


def test_base_d_un_theme(tmp_path: Path) -> None:
    """Les documents locaux à un thème reprennent le format, sous `themes/<slug>/`."""
    base = "themes/parcours-client"
    (tmp_path / base).mkdir(parents=True)
    (tmp_path / base / "manifest.yaml").write_text("label: Parcours client\n", encoding="utf-8")
    note = save_local(tmp_path, "note", "# Note\n", create=True, base=base)
    assert note.file == "themes/parcours-client/note.md"
    tree = read_tree(tmp_path, base, reserved=frozenset({"manifest.yaml"}))
    assert ([d.id for d in tree.documents], tree.problems) == (["note"], [])
    assert read_tree(tmp_path).documents == []


# --- Droits et dossier du travail ------------------------------------------------------------


def test_capacites_et_droit_du_chemin() -> None:
    assert {"documentation:read", "documentation:write"} <= ALL_CAPABILITIES
    assert {"documentation:read", "documentation:write"} <= SPACE_SCOPED
    assert write_capabilities("documentation/a/guide.md") == ("documentation:write",)
    assert write_capabilities("documentation/wiki.link.yaml") == ("documentation:write",)
    assert write_capabilities("documentation") == ()


def test_fichier_yaml_illisible_signale_par_la_regle_commune() -> None:
    found = ParseableRule().check_file("documentation/wiki.link.yaml", b"titre: [")
    assert found is not None and found.message_code == "file_unreadable"
    assert ParseableRule().check_file("documentation/guide.md", b"\xff") is None
