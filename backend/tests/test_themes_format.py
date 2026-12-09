"""Format et rangement d'un thème (enabler docflow c652580c, epic « Thèmes — des
répertoires thématiques de raccourcis vers la cartographie et la documentation »).

Un répertoire par thème (`themes/<slug>/`), son manifeste (label, description,
références) et ses documents locaux, lus et écrits par un service commun. Une référence
porte l'identifiant que l'application emploie déjà (type du registre, identité de
l'index) ; ajoutée deux fois, elle n'est écrite qu'une fois ; cassée, elle laisse le
thème lisible et se liste. Un slug déjà pris est refusé ; renommer le label ne change
pas le slug.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.authz.catalog import ALL_CAPABILITIES, SPACE_SCOPED
from ossie_studio.authz.paths import WRITE_CAPABILITIES, write_capabilities
from ossie_studio.doc_index.extract import index_file
from ossie_studio.documentation.format import NATURE_LOCAL, move_document, read_tree, save_local
from ossie_studio.drafts.validation import ParseableRule
from ossie_studio.mcp_surface.document_types import DOCUMENT_TYPES
from ossie_studio.slugs import is_valid_slug
from ossie_studio.themes.format import (
    CARTO_MODEL,
    CARTO_OBJECT,
    DECISION,
    DOCUMENTATION,
    PROCESS,
    REFERENCE_TYPES,
    SEQUENCE,
    Reference,
    Theme,
    ThemeError,
    add_references,
    broken_references,
    create_theme,
    delete_local_document,
    delete_theme,
    dump_manifest,
    identity_of,
    local_documents,
    parse_manifest,
    read_local_document,
    read_theme,
    read_themes,
    reference_exists,
    remove_reference,
    save_local_document,
    suggest_slug,
    themes_referencing,
    update_theme,
)
from tests.link_repo import LinkedTree, linked_tree

SLUG = "parcours-client"
MANIFEST = f"themes/{SLUG}/manifest.yaml"

CRM = Reference(CARTO_OBJECT, "application/APP-CRM")
VUE = Reference(CARTO_MODEL, "vue-client")
COMMANDE = Reference(SEQUENCE, "SEQ-COMMANDE")
PRISE = Reference(PROCESS, "PRC-PRISE-COMMANDE")
REMISE = Reference(DECISION, "DMN-REMISE")
GUIDE = Reference(DOCUMENTATION, "architecture/guide")

# Chaque élément vit à son emplacement habituel : le fichier que son service déduit de
# son identité.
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


def _put(root: Path, rel: str, content: str | bytes) -> None:
    file = root / rel
    file.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        file.write_bytes(content)
    else:
        file.write_text(content, encoding="utf-8")


def _elements(root: Path) -> None:
    for path, content in ELEMENTS.values():
        _put(root, path, content)


def _theme(root: Path, slug: str = SLUG, label: str = "Parcours client") -> Theme:
    _elements(root)
    create_theme(root, slug, label)
    return add_references(root, slug, ALL)


def _code(refused: pytest.ExceptionInfo[ThemeError]) -> str:
    return refused.value.code


def _problems(root: Path) -> list[tuple[str, str]]:
    return sorted((p.path, p.code) for p in read_themes(root).problems)


# --- Les identifiants : ceux que l'application emploie déjà ----------------------------------


def test_types_de_reference_sont_ceux_du_registre() -> None:
    """Une référence est typée par le nom du type de document du registre et porte son
    identité : le registre en déduit le fichier dont la présence fait exister l'élément."""
    registered = {t.name: t for t in DOCUMENT_TYPES}
    # Le type `documentation` entre au registre avec l'index de l'espace Documentation.
    assert set(REFERENCE_TYPES) - set(registered) <= {DOCUMENTATION}
    assert REFERENCE_TYPES == (
        CARTO_OBJECT,
        CARTO_MODEL,
        SEQUENCE,
        PROCESS,
        DECISION,
        DOCUMENTATION,
    )
    for reference, (path, _content) in ELEMENTS.items():
        doc_type = registered.get(reference.type)
        if doc_type is None:
            continue
        identity = identity_of(reference)
        assert tuple(identity) == tuple(f.name for f in doc_type.identity)
        if reference.type != DOCUMENTATION:
            assert doc_type.locate(None, identity).path == path


def test_identite_telle_que_l_index_l_ecrit() -> None:
    assert CRM.key == "carto_objet:application/APP-CRM"
    assert GUIDE.key == "documentation:architecture/guide"
    assert identity_of(CRM) == {"type": "application", "key": "APP-CRM"}
    assert identity_of(VUE) == {"slug": "vue-client"}
    assert identity_of(COMMANDE) == {"key": "SEQ-COMMANDE"}
    assert identity_of(GUIDE) == {"path": "architecture/guide"}
    for reference in (CRM, VUE, COMMANDE, PRISE, REMISE):
        path, content = ELEMENTS[reference]
        assert reference.key in index_file(path, content.encode()).keys


def test_reference_bien_formee() -> None:
    assert all(r.is_valid() for r in ALL)
    for bad in (
        Reference(CARTO_OBJECT, "APP-CRM"),  # une clé seule : le type est obligatoire
        Reference(CARTO_OBJECT, "application/app-crm"),
        Reference(CARTO_MODEL, "Vue Client"),
        Reference(SEQUENCE, "seq-commande"),
        Reference(PROCESS, "cartographie/processus/prc.bpmn"),  # jamais un chemin
        Reference(DECISION, ""),
        Reference(DOCUMENTATION, "Architecture/Guide"),
        Reference(DOCUMENTATION, "documentation/architecture/guide.md"),
        Reference("contrat", "CTR-1"),
    ):
        assert not bad.is_valid(), bad


# --- Le manifeste ----------------------------------------------------------------------------


def test_ecriture_deterministe_et_relue(tmp_path: Path) -> None:
    _elements(tmp_path)
    created = create_theme(
        tmp_path,
        SLUG,
        "  Parcours   client ",
        "Ce que traverse un client, de la commande à la facture.\n",
    )
    assert created == Theme(
        SLUG, "Parcours client", "Ce que traverse un client, de la commande à la facture."
    )
    theme = add_references(tmp_path, SLUG, reversed(ALL))
    text = (tmp_path / MANIFEST).read_text(encoding="utf-8")
    assert text == (
        "label: Parcours client\n"
        "description: Ce que traverse un client, de la commande à la facture.\n"
        "references:\n"
        "- type: carto_objet\n  id: application/APP-CRM\n"
        "- type: carto_modele\n  id: vue-client\n"
        "- type: sequence\n  id: SEQ-COMMANDE\n"
        "- type: processus\n  id: PRC-PRISE-COMMANDE\n"
        "- type: decision\n  id: DMN-REMISE\n"
        "- type: documentation\n  id: architecture/guide\n"
    )
    assert theme.references == ALL
    assert parse_manifest(SLUG, text) == (theme, [])
    assert dump_manifest(theme) == text
    assert read_theme(tmp_path, SLUG) == theme
    # Le slug est le nom du répertoire : il n'est pas écrit dans le manifeste.
    assert SLUG not in text


def test_ordre_des_references_independant_des_ajouts(tmp_path: Path) -> None:
    _elements(tmp_path)
    for ref in ("application/APP-ZED", "acteur/ACT-CLIENT"):
        type_slug, key = ref.split("/")
        _put(
            tmp_path,
            f"cartographie/objets/{type_slug}/{key.lower()}.yaml",
            f"cle: {key}\ntype: {type_slug}\nnom: {key}\n",
        )
    zed, client = (
        Reference(CARTO_OBJECT, "application/APP-ZED"),
        Reference(CARTO_OBJECT, "acteur/ACT-CLIENT"),
    )
    create_theme(tmp_path, "un", "Même thème")
    add_references(tmp_path, "un", [GUIDE, zed, CRM, COMMANDE, client])
    create_theme(tmp_path, "deux", "Même thème")
    for reference in (client, COMMANDE, CRM, zed, GUIDE):
        add_references(tmp_path, "deux", [reference])
    one = read_theme(tmp_path, "un")
    assert one is not None
    # Par type dans l'ordre des répertoires de l'écran, puis par identité.
    assert one.references == (client, CRM, zed, COMMANDE, GUIDE)
    assert (tmp_path / "themes/un/manifest.yaml").read_bytes() == (
        tmp_path / "themes/deux/manifest.yaml"
    ).read_bytes()


def test_espace_sans_theme(tmp_path: Path) -> None:
    found = read_themes(tmp_path)
    assert (found.themes, found.problems) == ([], [])
    assert read_theme(tmp_path, SLUG) is None
    assert themes_referencing(tmp_path, CRM) == []
    created = create_theme(tmp_path, SLUG, "Parcours client")
    assert (tmp_path / MANIFEST).read_text(encoding="utf-8") == "label: Parcours client\n"
    assert read_themes(tmp_path).themes == [created]


def test_themes_tries_par_label(tmp_path: Path) -> None:
    create_theme(tmp_path, "zebre", "Alpha")
    create_theme(tmp_path, "alpha", "Écoles")
    create_theme(tmp_path, "beta", "banques")
    found = read_themes(tmp_path)
    assert [(t.slug, t.label) for t in found.themes] == [
        ("zebre", "Alpha"),
        ("beta", "banques"),
        ("alpha", "Écoles"),
    ]
    assert found.get("beta") == Theme("beta", "banques")
    assert found.get("absent") is None


# --- Créer : le slug -------------------------------------------------------------------------


def test_slug_propose_depuis_le_label() -> None:
    assert suggest_slug("Parcours client") == "parcours-client"
    assert suggest_slug("  Été 2026 : l'offre B2B ! ") == "ete-2026-l-offre-b2b"
    assert suggest_slug("???") == ""
    long = suggest_slug("mot " * 40)
    assert len(long) <= 64 and is_valid_slug(long)


def test_slug_deja_pris_refuse(tmp_path: Path) -> None:
    """Critère 4 : un slug déjà pris par un autre thème est refusé, jamais suffixé."""
    create_theme(tmp_path, SLUG, "Parcours client")
    before = (tmp_path / MANIFEST).read_bytes()
    with pytest.raises(ThemeError) as refused:
        create_theme(tmp_path, SLUG, "Un autre thème")
    assert (_code(refused), refused.value.args_dict) == ("theme_slug_taken", {"slug": SLUG})
    assert (tmp_path / MANIFEST).read_bytes() == before
    assert [t.slug for t in read_themes(tmp_path).themes] == [SLUG]
    # Deux thèmes peuvent porter le même label : seul le slug les distingue.
    create_theme(tmp_path, "parcours-client-2", "Parcours client")
    assert [t.slug for t in read_themes(tmp_path).themes] == [SLUG, "parcours-client-2"]


def test_creer_refus(tmp_path: Path) -> None:
    for bad in ("", "Parcours", "parcours client", "a/b", "-a", "a--b", "../x", "a" * 65):
        with pytest.raises(ThemeError) as refused:
            create_theme(tmp_path, bad, "Label")
        assert _code(refused) == "theme_slug_invalid", bad
    with pytest.raises(ThemeError) as refused:
        create_theme(tmp_path, SLUG, "   ")
    assert _code(refused) == "theme_label_missing"
    with pytest.raises(ThemeError) as refused:
        create_theme(tmp_path, SLUG, "x" * 201)
    assert _code(refused) == "theme_label_too_long"
    assert not (tmp_path / "themes").exists()


# --- Modifier : le label change, jamais le slug -----------------------------------------------


def test_renommer_le_label_ne_change_pas_le_slug(tmp_path: Path) -> None:
    """Critère 5 : le répertoire du thème, ses références et ses documents ne bougent pas."""
    _theme(tmp_path)
    update_theme(tmp_path, SLUG, description="Du premier contact à la facture.")
    save_local_document(tmp_path, SLUG, "note", "# Note\n", create=True)
    renamed = update_theme(tmp_path, SLUG, label="  Parcours du client B2B ")
    assert renamed == Theme(SLUG, "Parcours du client B2B", "Du premier contact à la facture.", ALL)
    assert read_theme(tmp_path, SLUG) == renamed
    assert sorted(p.name for p in (tmp_path / "themes").iterdir()) == [SLUG]
    assert [d.file for d in local_documents(tmp_path, SLUG)] == [f"themes/{SLUG}/note.md"]
    assert (
        (tmp_path / MANIFEST)
        .read_text(encoding="utf-8")
        .startswith(
            "label: Parcours du client B2B\ndescription: Du premier contact à la facture.\n"
        )
    )
    # La description se change seule, et se vide.
    assert update_theme(tmp_path, SLUG, description="").description == ""
    assert read_theme(tmp_path, SLUG) == Theme(SLUG, "Parcours du client B2B", "", ALL)


def test_modifier_refus(tmp_path: Path) -> None:
    _theme(tmp_path)
    before = (tmp_path / MANIFEST).read_bytes()
    with pytest.raises(ThemeError) as refused:
        update_theme(tmp_path, SLUG, label="  ")
    assert _code(refused) == "theme_label_missing"
    with pytest.raises(ThemeError) as refused:
        update_theme(tmp_path, SLUG, label="x" * 201)
    assert _code(refused) == "theme_label_too_long"
    for missing in ("absent", "Pas Un Slug"):
        with pytest.raises(ThemeError) as refused:
            update_theme(tmp_path, missing, label="Label")
        assert _code(refused) == "theme_not_found"
    assert (tmp_path / MANIFEST).read_bytes() == before


# --- Références ------------------------------------------------------------------------------


def test_ajouter_une_reference_deja_presente_ne_cree_pas_de_doublon(tmp_path: Path) -> None:
    """Critère 2."""
    _elements(tmp_path)
    create_theme(tmp_path, SLUG, "Parcours client")
    assert add_references(tmp_path, SLUG, [CRM]).references == (CRM,)
    padded = Reference(" carto_objet ", " application/APP-CRM ")
    theme = add_references(tmp_path, SLUG, [CRM, padded, COMMANDE, COMMANDE])
    assert theme.references == (CRM, COMMANDE)
    text = (tmp_path / MANIFEST).read_text(encoding="utf-8")
    assert text.count("application/APP-CRM") == 1 and text.count("SEQ-COMMANDE") == 1
    assert add_references(tmp_path, SLUG, [COMMANDE, CRM]) == theme
    assert (tmp_path / MANIFEST).read_text(encoding="utf-8") == text
    # Déjà là et disparue depuis : l'ajout reste sans effet, il n'est pas refusé.
    (tmp_path / ELEMENTS[CRM][0]).unlink()
    assert add_references(tmp_path, SLUG, [CRM]) == theme


def test_ajouter_refus(tmp_path: Path) -> None:
    _elements(tmp_path)
    create_theme(tmp_path, SLUG, "Parcours client")
    add_references(tmp_path, SLUG, [CRM])
    before = (tmp_path / MANIFEST).read_bytes()
    cases = [
        (Reference("contrat", "CTR-1"), "theme_reference_type_unknown"),
        (Reference(CARTO_OBJECT, "APP-CRM"), "theme_reference_id_invalid"),
        (
            Reference(SEQUENCE, "cartographie/sequences/seq-commande.mmd"),
            "theme_reference_id_invalid",
        ),
        (Reference(DOCUMENTATION, "Architecture/Guide"), "theme_reference_id_invalid"),
        (Reference(CARTO_OBJECT, "application/APP-ABSENTE"), "theme_reference_unknown"),
        (Reference(CARTO_MODEL, "vue-absente"), "theme_reference_unknown"),
        (Reference(SEQUENCE, "SEQ-ABSENTE"), "theme_reference_unknown"),
        (Reference(PROCESS, "PRC-ABSENT"), "theme_reference_unknown"),
        (Reference(DECISION, "DMN-ABSENTE"), "theme_reference_unknown"),
        (Reference(DOCUMENTATION, "architecture/absent"), "theme_reference_unknown"),
    ]
    for reference, code in cases:
        # Tout ou rien : la référence valide qui précède n'est pas écrite non plus.
        with pytest.raises(ThemeError) as refused:
            add_references(tmp_path, SLUG, [COMMANDE, reference])
        assert _code(refused) == code, reference
        assert refused.value.args_dict == {"slug": SLUG, "type": reference.type, "id": reference.id}
        assert (tmp_path / MANIFEST).read_bytes() == before
    with pytest.raises(ThemeError) as refused:
        add_references(tmp_path, "absent", [CRM])
    assert _code(refused) == "theme_not_found"


def test_retirer_une_reference_efface_le_lien_jamais_l_original(tmp_path: Path) -> None:
    _theme(tmp_path)
    theme = remove_reference(tmp_path, SLUG, COMMANDE)
    assert theme.references == (CRM, VUE, PRISE, REMISE, GUIDE)
    assert read_theme(tmp_path, SLUG) == theme
    assert all((tmp_path / path).is_file() for path, _content in ELEMENTS.values())
    with pytest.raises(ThemeError) as refused:
        remove_reference(tmp_path, SLUG, COMMANDE)
    assert _code(refused) == "theme_reference_not_in_theme"
    # Une référence cassée se retire comme les autres.
    (tmp_path / ELEMENTS[VUE][0]).unlink()
    assert remove_reference(tmp_path, SLUG, VUE).references == (CRM, PRISE, REMISE, GUIDE)
    # Le dernier lien retiré, le thème reste.
    for reference in (CRM, PRISE, REMISE, GUIDE):
        remove_reference(tmp_path, SLUG, reference)
    assert (tmp_path / MANIFEST).read_text(encoding="utf-8") == "label: Parcours client\n"


def test_un_element_dans_plusieurs_themes(tmp_path: Path) -> None:
    _elements(tmp_path)
    for slug, label, references in (
        ("ventes", "Ventes", [CRM, COMMANDE]),
        ("parcours-client", "Parcours client", [CRM]),
        ("finance", "Finance", [REMISE]),
    ):
        create_theme(tmp_path, slug, label)
        add_references(tmp_path, slug, references)
    assert [t.slug for t in themes_referencing(tmp_path, CRM)] == ["parcours-client", "ventes"]
    assert [t.slug for t in themes_referencing(tmp_path, COMMANDE)] == ["ventes"]
    assert themes_referencing(tmp_path, GUIDE) == []
    # Retirer l'élément d'un thème ne le retire pas des autres.
    remove_reference(tmp_path, "ventes", CRM)
    assert [t.slug for t in themes_referencing(tmp_path, CRM)] == ["parcours-client"]


# --- Références cassées ------------------------------------------------------------------------


@pytest.mark.parametrize("gone", ALL, ids=[r.type for r in ALL])
def test_reference_cassee_le_theme_reste_lisible(tmp_path: Path, gone: Reference) -> None:
    """Critère 3, par catégorie : l'élément supprimé ailleurs, le thème se lit comme
    avant et le service liste la référence cassée."""
    theme = _theme(tmp_path)
    assert broken_references(tmp_path, theme) == []
    assert all(reference_exists(tmp_path, r) for r in ALL)
    (tmp_path / ELEMENTS[gone][0]).unlink()
    assert read_theme(tmp_path, SLUG) == theme
    found = read_themes(tmp_path)
    assert (found.themes, found.problems) == ([theme], [])
    assert broken_references(tmp_path, theme) == [gone]
    assert not reference_exists(tmp_path, gone)
    # Rien n'est retiré ni remplacé : le manifeste garde la référence.
    assert (
        gone
        in parse_manifest(SLUG, (tmp_path / MANIFEST).read_text(encoding="utf-8"))[0].references
    )
    # L'élément revenu, la référence n'est plus cassée.
    _put(tmp_path, *ELEMENTS[gone])
    assert broken_references(tmp_path, theme) == []


def test_objet_dont_la_cle_a_change_est_introuvable(tmp_path: Path) -> None:
    theme = _theme(tmp_path)
    _put(tmp_path, ELEMENTS[CRM][0], "cle: APP-GRC\ntype: application\nnom: GRC\n")
    assert broken_references(tmp_path, theme) == [CRM]


def test_document_deplace_change_d_identite(tmp_path: Path) -> None:
    """L'identité d'un document de la Documentation est son chemin : déplacé, il n'est
    plus celui que le thème référence."""
    theme = _theme(tmp_path)
    (tmp_path / "documentation/archives").mkdir()
    move_document(tmp_path, GUIDE.id, "archives")
    assert broken_references(tmp_path, theme) == [GUIDE]
    assert reference_exists(tmp_path, Reference(DOCUMENTATION, "archives/guide"))


def test_document_de_toute_nature_se_reference(tmp_path: Path) -> None:
    _put(tmp_path, "documentation/wiki.link.yaml", "titre: Wiki\nurl: https://wiki.example.com\n")
    create_theme(tmp_path, SLUG, "Parcours client")
    wiki = Reference(DOCUMENTATION, "wiki")
    assert add_references(tmp_path, SLUG, [wiki]).references == (wiki,)


# --- Supprimer un thème -----------------------------------------------------------------------


def test_supprimer_un_theme_garde_les_originaux_et_retire_ses_documents(tmp_path: Path) -> None:
    _theme(tmp_path)
    save_local_document(tmp_path, SLUG, "note", "# Note\n", create=True)
    create_theme(tmp_path, "autre", "Autre")
    delete_theme(tmp_path, SLUG)
    assert not (tmp_path / "themes" / SLUG).exists()
    assert all((tmp_path / path).is_file() for path, _content in ELEMENTS.values())
    assert [t.slug for t in read_themes(tmp_path).themes] == ["autre"]
    assert read_theme(tmp_path, SLUG) is None
    for missing in (SLUG, "Pas Un Slug", ".."):
        with pytest.raises(ThemeError) as refused:
            delete_theme(tmp_path, missing)
        assert _code(refused) == "theme_not_found"
    # Le slug est libre : un thème du même slug se recrée, vide.
    assert create_theme(tmp_path, SLUG, "Parcours client") == Theme(SLUG, "Parcours client")
    assert local_documents(tmp_path, SLUG) == []


# --- Lecture qui signale sans bloquer ------------------------------------------------------------


def test_manifeste_illisible_signale_les_autres_themes_restent_lus(tmp_path: Path) -> None:
    good = _theme(tmp_path, "bon", "Bon")
    _put(tmp_path, "themes/casse/manifest.yaml", "label: [")
    _put(tmp_path, "themes/liste/manifest.yaml", "- a\n- b\n")
    _put(tmp_path, "themes/binaire/manifest.yaml", b"\xff\xfe")
    found = read_themes(tmp_path)
    assert found.themes == [good]
    assert _problems(tmp_path) == [
        ("themes/binaire/manifest.yaml", "theme_unreadable"),
        ("themes/casse/manifest.yaml", "theme_unreadable"),
        ("themes/liste/manifest.yaml", "theme_unreadable"),
    ]
    assert [p.code for p in found.problems_of("casse")] == ["theme_unreadable"]
    assert found.problems_of("bon") == []
    assert themes_referencing(tmp_path, CRM) == [good]
    # On ne réécrit pas un manifeste qu'on n'a pas su lire ; son slug reste pris.
    before = (tmp_path / "themes/casse/manifest.yaml").read_bytes()
    for write in (
        lambda: read_theme(tmp_path, "casse"),
        lambda: update_theme(tmp_path, "casse", label="Réparé"),
        lambda: add_references(tmp_path, "casse", [CRM]),
        lambda: remove_reference(tmp_path, "casse", CRM),
    ):
        with pytest.raises(ThemeError) as refused:
            write()
        assert _code(refused) == "theme_unreadable"
    with pytest.raises(ThemeError) as refused:
        create_theme(tmp_path, "casse", "Cassé")
    assert _code(refused) == "theme_slug_taken"
    assert (tmp_path / "themes/casse/manifest.yaml").read_bytes() == before
    # Il se supprime.
    delete_theme(tmp_path, "casse")
    assert ("themes/casse/manifest.yaml", "theme_unreadable") not in _problems(tmp_path)


def test_manifeste_ecrit_a_la_main(tmp_path: Path) -> None:
    _elements(tmp_path)
    _put(
        tmp_path,
        "themes/a-la-main/manifest.yaml",
        "description: 12\n"
        "references:\n"
        "- type: contrat\n  id: CTR-1\n"
        "- type: sequence\n  id: seq minuscule\n"
        "- type: carto_objet\n  id: application/APP-CRM\n"
        "- type: carto_objet\n  id: application/APP-CRM\n"
        "- pas-un-objet\n"
        "- type: processus\n"
        "- type: decision\n  id: 12\n",
    )
    found = read_themes(tmp_path)
    unknown, malformed = Reference("contrat", "CTR-1"), Reference(SEQUENCE, "seq minuscule")
    # Le label absent : le slug en tient lieu. Un type inconnu se range après les autres.
    assert found.themes == [Theme("a-la-main", "a-la-main", "12", (CRM, malformed, unknown))]
    assert [(p.code, p.args) for p in found.problems] == [
        ("theme_label_missing", {"slug": "a-la-main"}),
        ("theme_references_invalid", {"slug": "a-la-main"}),
        ("theme_reference_type_unknown", {"slug": "a-la-main", "type": "contrat", "id": "CTR-1"}),
        (
            "theme_reference_id_invalid",
            {"slug": "a-la-main", "type": "sequence", "id": "seq minuscule"},
        ),
        (
            "theme_reference_duplicate",
            {"slug": "a-la-main", "type": "carto_objet", "id": "application/APP-CRM"},
        ),
    ]
    assert {p.path for p in found.problems} == {"themes/a-la-main/manifest.yaml"}
    assert found.problems[0].payload() == {
        "path": "themes/a-la-main/manifest.yaml",
        "code": "theme_label_missing",
        "args": {"slug": "a-la-main"},
    }
    # Une référence mal formée ne mène nulle part : elle compte parmi les cassées.
    assert broken_references(tmp_path, found.themes[0]) == [malformed, unknown]
    # Elle se retire comme les autres ; le manifeste réécrit n'a plus de doublon.
    theme = remove_reference(tmp_path, "a-la-main", unknown)
    assert theme.references == (CRM, malformed)
    assert (tmp_path / "themes/a-la-main/manifest.yaml").read_text(encoding="utf-8") == (
        "label: a-la-main\n"
        "description: '12'\n"
        "references:\n"
        "- type: carto_objet\n  id: application/APP-CRM\n"
        "- type: sequence\n  id: seq minuscule\n"
    )
    assert [p.code for p in read_themes(tmp_path).problems] == ["theme_reference_id_invalid"]


def test_manifeste_vide_ou_rubrique_mal_formee() -> None:
    theme, problems = parse_manifest("vide", "")
    assert (theme, [p.code for p in problems]) == (Theme("vide", "vide"), ["theme_label_missing"])
    theme, problems = parse_manifest("x", "label: X\nreferences: carto_objet\n")
    assert (theme, [p.code for p in problems]) == (Theme("x", "X"), ["theme_references_invalid"])
    with pytest.raises(ThemeError) as refused:
        parse_manifest("x", "label: [")
    assert _code(refused) == "theme_unreadable"


def test_ce_que_themes_contient_d_autre(tmp_path: Path) -> None:
    create_theme(tmp_path, "bon", "Bon")
    _put(tmp_path, "themes/README.md", "# Thèmes\n")
    _put(tmp_path, "themes/.gitkeep", "")
    _put(tmp_path, "themes/Mon Theme/manifest.yaml", "label: Mon thème\n")
    _put(tmp_path, "themes/sans-manifeste/note.md", "# Note\n")
    found = read_themes(tmp_path)
    assert [t.slug for t in found.themes] == ["bon"]
    assert _problems(tmp_path) == [
        ("themes/Mon Theme", "theme_slug_invalid"),
        ("themes/README.md", "theme_file_unknown"),
        ("themes/sans-manifeste", "theme_manifest_missing"),
    ]
    # Un répertoire sans manifeste : pas un thème, mais son slug est pris.
    with pytest.raises(ThemeError) as refused:
        read_theme(tmp_path, "sans-manifeste")
    assert _code(refused) == "theme_manifest_missing"
    with pytest.raises(ThemeError) as refused:
        create_theme(tmp_path, "sans-manifeste", "Sans manifeste")
    assert _code(refused) == "theme_slug_taken"
    assert (tmp_path / "themes/sans-manifeste/note.md").is_file()


def test_repertoire_sans_aucun_fichier_n_est_pas_un_theme(tmp_path: Path) -> None:
    """Git ne garde pas un répertoire vide : celui qu'un thème supprimé dans le brouillon
    laisse dans la copie de travail n'est ni un thème ni un problème, et son slug reste
    libre (ticket eae7f3df)."""
    _theme(tmp_path)
    (tmp_path / f"themes/{SLUG}/brouillons").mkdir()
    delete_theme(tmp_path, SLUG)
    # La copie de travail est refaite : les fichiers supprimés, leurs répertoires restés.
    (tmp_path / f"themes/{SLUG}/brouillons").mkdir(parents=True)
    assert (read_themes(tmp_path).themes, _problems(tmp_path)) == ([], [])
    assert read_theme(tmp_path, SLUG) is None
    assert themes_referencing(tmp_path, CRM) == []
    for call in (
        lambda: delete_theme(tmp_path, SLUG),
        lambda: update_theme(tmp_path, SLUG, label="X"),
        lambda: add_references(tmp_path, SLUG, [CRM]),
        lambda: local_documents(tmp_path, SLUG),
    ):
        with pytest.raises(ThemeError) as refused:
            call()
        assert _code(refused) == "theme_not_found"
    assert create_theme(tmp_path, SLUG, "Parcours client") == Theme(SLUG, "Parcours client")
    assert [t.slug for t in read_themes(tmp_path).themes] == [SLUG]


# --- Documents locaux au thème ---------------------------------------------------------------


def test_documents_locaux_au_theme(tmp_path: Path) -> None:
    """Critère 1 : le service lit et écrit les documents locaux, au format des documents
    locaux de la Documentation (du Markdown et rien d'autre)."""
    theme = _theme(tmp_path)
    text = "# Note de cadrage\n\nLe texte.\n"
    note = save_local_document(tmp_path, SLUG, "note", text, create=True)
    assert (note.id, note.title, note.nature, note.file) == (
        "note",
        "Note de cadrage",
        NATURE_LOCAL,
        f"themes/{SLUG}/note.md",
    )
    assert (tmp_path / note.file).read_text(encoding="utf-8") == text
    save_local_document(tmp_path, SLUG, "annexe", "sans titre\n", create=True)
    changed = save_local_document(tmp_path, SLUG, "note", "# Cadrage\n", create=False)
    assert changed.title == "Cadrage"
    assert [(d.id, d.title) for d in local_documents(tmp_path, SLUG)] == [
        ("annexe", "annexe"),
        ("note", "Cadrage"),
    ]
    assert read_local_document(tmp_path, SLUG, "note") == (changed, "# Cadrage\n")
    # Le manifeste n'est pas un document ; le thème et ses références ne bougent pas.
    assert read_theme(tmp_path, SLUG) == theme
    assert read_themes(tmp_path).problems == []
    # Local au thème : absent de l'espace Documentation, et des autres thèmes.
    assert [d.id for d in read_tree(tmp_path).documents] == [GUIDE.id]
    create_theme(tmp_path, "autre", "Autre")
    assert local_documents(tmp_path, "autre") == []
    save_local_document(tmp_path, "autre", "note", "# Autre note\n", create=True)
    delete_local_document(tmp_path, SLUG, "note")
    assert [d.id for d in local_documents(tmp_path, SLUG)] == ["annexe"]
    assert [d.title for d in local_documents(tmp_path, "autre")] == ["Autre note"]
    delete_local_document(tmp_path, SLUG, "annexe")
    assert local_documents(tmp_path, SLUG) == []
    assert read_theme(tmp_path, SLUG) == theme


def test_documents_locaux_refus(tmp_path: Path) -> None:
    create_theme(tmp_path, SLUG, "Parcours client")
    save_local_document(tmp_path, SLUG, "note", "# Note\n", create=True)
    with pytest.raises(ThemeError) as refused:
        save_local_document(tmp_path, SLUG, "note", "# Autre\n", create=True)
    assert (_code(refused), refused.value.args_dict) == (
        "theme_document_exists",
        {"slug": SLUG, "document": "note"},
    )
    assert (tmp_path / f"themes/{SLUG}/note.md").read_text(encoding="utf-8") == "# Note\n"
    with pytest.raises(ThemeError) as refused:
        save_local_document(tmp_path, SLUG, "absent", "# X\n", create=False)
    assert _code(refused) == "theme_document_not_found"
    with pytest.raises(ThemeError) as refused:
        read_local_document(tmp_path, SLUG, "absent")
    assert _code(refused) == "theme_document_not_found"
    with pytest.raises(ThemeError) as refused:
        delete_local_document(tmp_path, SLUG, "absent")
    assert _code(refused) == "theme_document_not_found"
    # À plat dans le répertoire du thème : l'identité d'un document est son slug.
    for bad in ("", "Note", "sous-rep/note", "../note", "manifest.yaml"):
        with pytest.raises(ThemeError) as refused:
            save_local_document(tmp_path, SLUG, bad, "# X\n", create=True)
        assert _code(refused) == "theme_document_slug_invalid", bad
    for call in (
        lambda: local_documents(tmp_path, "absent"),
        lambda: read_local_document(tmp_path, "absent", "note"),
        lambda: save_local_document(tmp_path, "absent", "note", "# X\n", create=True),
        lambda: delete_local_document(tmp_path, "Pas Un Slug", "note"),
    ):
        with pytest.raises(ThemeError) as refused:
            call()
        assert _code(refused) == "theme_not_found"
    assert not (tmp_path / "themes/absent").exists()
    _put(tmp_path, f"themes/{SLUG}/binaire.md", b"\xff\xfe")
    with pytest.raises(ThemeError) as refused:
        read_local_document(tmp_path, SLUG, "binaire")
    assert _code(refused) == "theme_document_unreadable"


def test_ce_que_le_repertoire_d_un_theme_contient_d_autre(tmp_path: Path) -> None:
    """Un thème ne range que son manifeste et des documents locaux à plat : le reste est
    signalé, jamais supprimé."""
    create_theme(tmp_path, SLUG, "Parcours client")
    base = f"themes/{SLUG}"
    save_local(tmp_path, "note", "# Note\n", create=True, base=base)
    _put(tmp_path, f"{base}/binaire.md", b"\xff\xfe")
    _put(tmp_path, f"{base}/README.md", "# X\n")
    _put(tmp_path, f"{base}/image.png", b"\x89PNG")
    _put(tmp_path, f"{base}/.gitkeep", "")
    _put(tmp_path, f"{base}/copie.md", "# Copie\n")
    _put(
        tmp_path,
        f"{base}/copie.extend.yaml",
        "version: 1\norigine:\n  source: crm\n  chemin: README.md\n  empreinte: abc\n",
    )
    _put(tmp_path, f"{base}/wiki.link.yaml", "titre: Wiki\nurl: https://wiki.example.com\n")
    _put(tmp_path, f"{base}/seule.extend.yaml", "version: 1\n")
    _put(tmp_path, f"{base}/sous-rep/autre.md", "# Autre\n")
    _put(tmp_path, f"{base}/sous-rep/casse.link.yaml", "- liste\n")
    (tmp_path / base / "Mauvais Rep").mkdir()
    assert [(p.removeprefix(f"{base}/"), code) for p, code in _problems(tmp_path)] == [
        ("Mauvais Rep", "theme_directory_unsupported"),
        ("README.md", "theme_document_name_invalid"),
        ("binaire.md", "theme_document_unreadable"),
        ("copie.extend.yaml", "theme_document_unsupported"),
        ("copie.md", "theme_document_unsupported"),
        ("image.png", "theme_file_unknown"),
        ("seule.extend.yaml", "theme_file_unknown"),
        ("sous-rep", "theme_directory_unsupported"),
        ("wiki.link.yaml", "theme_document_unsupported"),
    ]
    found = read_themes(tmp_path)
    assert found.themes == [Theme(SLUG, "Parcours client")]
    assert len(found.problems_of(SLUG)) == 9
    # Ce qui se lit reste lu : les documents locaux à plat, l'illisible compris.
    assert [(d.id, d.title) for d in local_documents(tmp_path, SLUG)] == [
        ("binaire", "binaire"),
        ("note", "Note"),
    ]
    # Une copie de raw ou un lien externe ne se lit, ne s'écrit ni ne se supprime ici.
    for document in ("copie", "wiki"):
        for call in (
            lambda d=document: read_local_document(tmp_path, SLUG, d),
            lambda d=document: save_local_document(tmp_path, SLUG, d, "# X\n", create=False),
            lambda d=document: delete_local_document(tmp_path, SLUG, d),
        ):
            with pytest.raises(ThemeError) as refused:
                call()
            assert _code(refused) == "theme_document_unsupported", document
    assert (tmp_path / base / "copie.md").read_text(encoding="utf-8") == "# Copie\n"
    assert (tmp_path / base / "wiki.link.yaml").is_file()


# --- Liens symboliques du dépôt (ticket 15e80eea) ---------------------------------------------


def _linked_themes(tmp_path: Path) -> LinkedTree:
    manifest = dump_manifest(Theme(SLUG, "Parcours client"))
    return linked_tree(
        tmp_path,
        files={MANIFEST: manifest, f"themes/{SLUG}/note.md": "# Note\n"},
        links={
            f"themes/{SLUG}/secret.md": "{secret}",
            f"themes/{SLUG}/casse.md": "nulle-part.md",
            f"themes/{SLUG}/interne.md": "note.md",
            "themes/manifeste-lie/manifest.yaml": "{outside}/manifest.yaml",
            "themes/manifeste-lie/note.md": "{secret}",
            "themes/theme-lie": "{outside}",
        },
        outside_files={"manifest.yaml": "label: THEME SECRET\n", "passwd.md": "# root\n"},
    )


def test_document_local_derriere_un_lien_introuvable_et_jamais_lu(tmp_path: Path) -> None:
    tree = _linked_themes(tmp_path)
    assert [d.id for d in local_documents(tree.root, SLUG)] == ["note"]
    for document in ("secret", "casse", "interne"):
        with pytest.raises(ThemeError) as refused:
            read_local_document(tree.root, SLUG, document)
        assert refused.value.code == "theme_document_not_found", document
        with pytest.raises(ThemeError) as refused:
            delete_local_document(tree.root, SLUG, document)
        assert refused.value.code == "theme_document_not_found", document
        with pytest.raises(ThemeError) as refused:
            save_local_document(tree.root, SLUG, document, "# X\n", create=True)
        assert refused.value.code == "theme_document_refused", document
        assert (tree.root / f"themes/{SLUG}/{document}.md").is_symlink()
    assert tree.intact()


def test_manifeste_de_theme_derriere_un_lien_jamais_lu(tmp_path: Path) -> None:
    tree = _linked_themes(tmp_path)
    read = read_themes(tree.root)
    assert [t.slug for t in read.themes] == [SLUG]
    assert "SECRET" not in repr(read)
    assert ("themes/manifeste-lie", "theme_manifest_missing") in {
        (p.path, p.code) for p in read.problems
    }
    with pytest.raises(ThemeError) as refused:
        read_theme(tree.root, "manifeste-lie")
    assert refused.value.code == "theme_manifest_missing"
    # Un thème dont le répertoire est un lien n'existe pas ; rien n'y est écrit.
    assert read_theme(tree.root, "theme-lie") is None
    with pytest.raises(ThemeError) as refused:
        update_theme(tree.root, "manifeste-lie", label="Autre")
    assert refused.value.code in {"theme_manifest_missing", "draft_path_invalid"}
    assert tree.intact()


def test_dossier_themes_derriere_un_lien_vide_et_non_lu(tmp_path: Path) -> None:
    tree = linked_tree(
        tmp_path,
        files={"README.txt": "x\n"},
        links={"themes": "{outside}"},
        outside_files={"note.md": "# x\n"},
    )
    (tree.outside / "dehors").mkdir()
    (tree.outside / "dehors" / "manifest.yaml").write_text("label: DEHORS\n", encoding="utf-8")
    assert (tree.root / "themes/dehors/manifest.yaml").is_file()  # sans garde : lu
    assert read_themes(tree.root).themes == []
    assert read_theme(tree.root, "dehors") is None
    with pytest.raises(ThemeError) as refused:
        create_theme(tree.root, "neuf", "Neuf")
    assert refused.value.code == "draft_path_invalid"
    assert not (tree.outside / "neuf").exists()


# --- Droits et dossier du travail ------------------------------------------------------------


def test_capacites_et_droit_du_chemin() -> None:
    assert {"themes:read", "themes:write"} <= ALL_CAPABILITIES
    assert {"themes:read", "themes:write"} <= SPACE_SCOPED
    assert "themes:write" in WRITE_CAPABILITIES
    assert write_capabilities("themes/x/manifest.yaml") == ("themes:write",)
    assert write_capabilities("themes/x/note.md") == ("themes:write",)
    assert write_capabilities("themes") == ()


def test_manifeste_illisible_signale_par_la_regle_commune() -> None:
    found = ParseableRule().check_file("themes/x/manifest.yaml", b"label: [")
    assert found is not None and found.message_code == "file_unreadable"
    assert ParseableRule().check_file("themes/x/manifest.yaml", b"label: X\n") is None
    assert ParseableRule().check_file("themes/x/note.md", b"\xff") is None
