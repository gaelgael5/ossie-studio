"""`patch_document` sur un document XML (epic docflow 0dcc66bc « Recherche approfondie
de bugs ») : ce qui entoure l'élément racine (DOCTYPE, commentaires, instructions de
traitement) est gardé (ticket 457a417e) ; la valeur d'un attribut ou d'un texte est un
texte, jamais « None » ni « True » (ticket 5ec9f05e) ; ce que lxml refuse (commentaire
traité comme un élément, caractère de contrôle) devient un refus nommé (ticket 69523901).
Exemples inventés : une boutique en ligne."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI

from ossie_studio.cartographie.decision import new_decision_xml
from ossie_studio.cartographie.process import check_bpmn_schema, parse_process
from ossie_studio.mcp_surface.doc_paths import Operation, PathError, apply_xml
from ossie_studio.mcp_surface.document_writes import PatchDocumentArgs
from ossie_studio.mcp_surface.write_guide import standards
from tests.space_fixture import ApiSpace
from tests.test_mcp_decisions import _entry as _decision_entry
from tests.test_mcp_decisions import dmn_space  # noqa: F401
from tests.test_mcp_document_writes import _draft, _patch, _write, space  # noqa: F401
from tests.test_mcp_patch_xpath_bounds import DMN, SVG, _detail, _written
from tests.test_mcp_sequence_drawing import ICONS, _icon, _read, drawing_space  # noqa: F401
from tests.test_mcp_sequences import seq_space  # noqa: F401

DECLARATION = "<?xml version='1.0' encoding='UTF-8'?>\n"
SURROUNDED = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<!DOCTYPE r SYSTEM "r.dtd">\n'
    "<!-- avant -->\n"
    '<?acme outil="1"?>\n'
    '<r><!-- dedans --><a n="1"/></r>\n'
    "<!-- après -->\n"
)
SET_N = Operation("set", "/r/a/@n", "2")


def _around(doctype: str, document: str) -> str:
    """Le document, avec ce DOCTYPE, un commentaire et une instruction autour de la racine."""
    head, sep, rest = document.partition("?>")
    if not sep or not head.startswith("<?xml"):
        head, sep, rest = "", "", document
    prolog = f"{head}{sep}\n" if sep else ""
    return f'{prolog}{doctype}<!-- licence -->\n<?acme outil="1"?>\n{rest.strip()}\n<!-- fin -->\n'


# --- Critère 1 : le document de la preuve ---------------------------------------------------


def test_le_doctype_les_commentaires_et_les_instructions_hors_racine_sont_gardes() -> None:
    assert apply_xml(SURROUNDED, [SET_N]) == (
        DECLARATION + '<!DOCTYPE r SYSTEM "r.dtd">\n'
        "<!-- avant -->\n"
        '<?acme outil="1"?>\n'
        '<r><!-- dedans --><a n="2"/></r>\n'
        "<!-- après -->\n"
    )


# --- Critère 2 : cas limites ----------------------------------------------------------------


@pytest.mark.parametrize(
    "doctype",
    [
        "<!DOCTYPE r>",
        '<!DOCTYPE r SYSTEM "r.dtd">',
        '<!DOCTYPE r PUBLIC "-//Acme//DTD R 1.0//EN" "r.dtd">',
    ],
    ids=["sans-identifiant", "system", "public"],
)
def test_chaque_forme_de_doctype_est_gardee(doctype: str) -> None:
    assert apply_xml(f'{doctype}\n<r><a n="1"/></r>', [SET_N]) == (
        f'{DECLARATION}{doctype}\n<r><a n="2"/></r>\n'
    )


def test_document_sans_rien_autour_de_la_racine_rendu_comme_avant() -> None:
    assert apply_xml('<?xml version="1.0"?>\n<r><a n="1"/></r>\n', [SET_N]) == (
        f'{DECLARATION}<r><a n="2"/></r>\n'
    )
    # Sans déclaration XML : elle est ajoutée, comme avant.
    assert apply_xml('<r><a n="1"/></r>', [SET_N]) == f'{DECLARATION}<r><a n="2"/></r>\n'


# --- Critère 3 : un DOCTYPE qui déclare des entités ----------------------------------------


def test_doctype_qui_declare_des_entites_garde_tel_quel_sans_les_developper() -> None:
    text = (
        '<!DOCTYPE r [<!ENTITY e "boutique"> <!ENTITY f SYSTEM "file:///etc/hostname">]>\n'
        '<r><a n="1">&e;&f;</a></r>'
    )
    out = apply_xml(text, [SET_N])
    # Les références restent des références : rien n'est développé ni lu.
    assert '<a n="2">&e;&f;</a>' in out
    assert '<!ENTITY e "boutique">' in out and "file:///etc/hostname" in out
    assert "boutique</a>" not in out
    # Le fichier rendu reste bien formé, et se relit pareil.
    assert apply_xml(out, [Operation("set", "/r/a/@n", "2")]) == out


def test_sous_ensemble_interne_avec_crochets_et_chevrons_recopie_en_entier() -> None:
    """Un commentaire avant le DOCTYPE, et un sous-ensemble interne dont les guillemets, les
    commentaires et les instructions portent `]` et `>` : tout est recopié, dans l'ordre."""
    doctype = (
        "<!DOCTYPE r [\n"
        '  <!ENTITY e "a]>b">\n'
        "  <!-- un ]> dans un commentaire -->\n"
        "  <?acme x]>y?>\n"
        "  <!ATTLIST r v CDATA '>'>\n"
        "]>"
    )
    text = f'<?xml version="1.0"?>\n<!-- en-tête -->\n{doctype}\n<r><a n="1"/></r>'
    assert apply_xml(text, [SET_N]) == (
        f'{DECLARATION}<!-- en-tête -->\n{doctype}\n<r><a n="2"/></r>\n'
    )


# --- Critère 4 : processus, décision, icône -------------------------------------------------


def test_processus_avec_doctype_et_commentaires_passe_ses_validateurs() -> None:
    text = _around("<!DOCTYPE bpmn:definitions>\n", _detail("PRC-AUTOUR"))
    out = apply_xml(text, [Operation("set", "//bpmn:process/@name", "Prise de commande en ligne")])
    assert '<!DOCTYPE bpmn:definitions>\n<!-- licence -->\n<?acme outil="1"?>\n' in out
    assert out.endswith("</bpmn:definitions>\n<!-- fin -->\n")
    assert 'name="Prise de commande en ligne"' in out
    parse_process(out)
    check_bpmn_schema(out)


def test_decision_et_icone_gardent_ce_qui_entoure_la_racine() -> None:
    decision = apply_xml(
        _around("<!DOCTYPE definitions>\n", DMN),
        [Operation("set", "//dmn:decision/@name", "Remise fidélité")],
    )
    assert decision.startswith(f"{DECLARATION}<!DOCTYPE definitions>\n<!-- licence -->\n")
    assert decision.endswith("</definitions>\n<!-- fin -->\n")
    icon = apply_xml(_around("", SVG), [Operation("set", "/svg:svg/svg:rect/@width", "16")])
    assert icon.startswith(f'{DECLARATION}<!-- licence -->\n<?acme outil="1"?>\n<svg ')
    assert 'width="16"' in icon and icon.endswith("</svg>\n<!-- fin -->\n")


async def test_patch_document_garde_le_doctype_d_un_processus(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
) -> None:
    file = "cartographie/processus/prc-autour.bpmn"
    content = _around("<!DOCTYPE bpmn:definitions>\n", _detail("PRC-AUTOUR"))
    entry = {"document_type": "processus", "identity": {"key": "PRC-AUTOUR"}, "content": content}
    error, body = await _write(app, space, [entry])
    assert not error, body
    error, patched = await _patch(
        app, space, "processus", {"key": "PRC-AUTOUR"}, body["documents"][0]["version"],
        [{"op": "set", "path": "//bpmn:process/@name", "value": "Prise de commande en ligne"}],
    )  # fmt: skip
    assert not error, patched
    text = (await _draft(app, space, file) or b"").decode()
    assert '<!DOCTYPE bpmn:definitions>\n<!-- licence -->\n<?acme outil="1"?>\n' in text
    assert text.endswith("<!-- fin -->\n") and "Prise de commande en ligne" in text


async def test_patch_document_garde_les_commentaires_d_une_decision(
    app: FastAPI,
    dmn_space: ApiSpace,  # noqa: F811
) -> None:
    content = _around(
        "<!DOCTYPE definitions>\n",
        new_decision_xml("DMN-REMISE", "Remise", "DEC-REMISE", "decision"),
    )
    error, body = await _write(app, dmn_space, [_decision_entry("DMN-REMISE", content)])
    assert not error, body
    written = body["documents"][0]
    error, patched = await _patch(
        app, dmn_space, "decision", {"key": "DMN-REMISE"}, written["version"],
        [{"op": "set", "path": "//dmn:decision/@name", "value": "Remise accordée"}],
    )  # fmt: skip
    assert not error, patched
    text = (await _draft(app, dmn_space, written["path"]) or b"").decode()
    assert "<!DOCTYPE definitions>\n<!-- licence -->\n" in text
    assert text.endswith("<!-- fin -->\n") and 'name="Remise accordée"' in text


async def test_une_icone_garde_ses_commentaires_et_refuse_toujours_un_doctype(
    app: FastAPI,
    drawing_space: ApiSpace,  # noqa: F811
) -> None:
    caisse = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        '<rect x="3" y="9" width="18" height="11"/></svg>'
    )
    error, refused = await _write(
        app, drawing_space, [_icon("panier", _around("<!DOCTYPE svg>\n", caisse))]
    )
    assert error, refused
    error, body = await _write(app, drawing_space, [_icon("panier", _around("", caisse))])
    assert not error, body
    read = await _read(app, drawing_space, "icone_sequence", {"name": "panier"})
    error, patched = await _patch(
        app, drawing_space, "icone_sequence", {"name": "panier"}, read["version"],
        [{"op": "set", "path": "/svg:svg/svg:rect/@width", "value": "16"}],
    )  # fmt: skip
    assert not error, patched
    text = (await _draft(app, drawing_space, f"{ICONS}/panier.svg") or b"").decode()
    assert text.startswith(f'{DECLARATION}<!-- licence -->\n<?acme outil="1"?>\n<svg ')
    assert 'width="16"' in text and text.endswith("<!-- fin -->\n")


# --- Critère 5 : le standard dit vrai -------------------------------------------------------


def test_le_standard_annonce_ce_qui_est_garde() -> None:
    standard = " ".join(standards()["xpath"]["markdown"].split())
    assert (
        "keeps its prefixes, its DOCTYPE line, its comments and processing instructions" in standard
    )


# --- Ticket 5ec9f05e : la valeur d'un attribut ou d'un texte est un texte ------------------

SMALL = '<r id="r1"><a n="1">texte</a><b/>fin</r>'
# Un attribut ajouté, un attribut remplacé, un texte, un texte de fin.
TARGETS = [
    ("add", "/r/@note"),
    ("set", "/r/a/@n"),
    ("set", "/r/a/text()"),
    ("set", "/r/text()"),
]


def _refused(text: str, *operations: Operation) -> PathError:
    with pytest.raises(PathError) as refused:
        apply_xml(text, list(operations))
    return refused.value


@pytest.mark.parametrize(("op", "path"), TARGETS, ids=["add-attr", "set-attr", "texte", "fin"])
@pytest.mark.parametrize(
    "value", [None, True, False, ["x"], {"k": 1}, float("nan")], ids=lambda v: repr(v)
)
def test_valeur_qui_n_est_pas_un_texte_refusee(op: str, path: str, value: Any) -> None:
    refused = _refused(SMALL, Operation(op, path, value))
    assert (refused.code, refused.index) == ("write_xpath_value_invalid", 0)


@pytest.mark.parametrize(("op", "path"), TARGETS, ids=["add-attr", "set-attr", "texte", "fin"])
def test_texte_vide_et_nombre_acceptes(op: str, path: str) -> None:
    empty = apply_xml(SMALL, [Operation(op, path, "")])
    number = apply_xml(SMALL, [Operation(op, path, 16)])
    if path.endswith("text()"):
        assert ">texte<" not in empty if path == "/r/a/text()" else "fin" not in empty
        assert ">16<" in number
    else:
        name = path.rsplit("@", 1)[1]
        assert f'{name}=""' in empty and f'{name}="16"' in number


def test_un_processus_ne_recoit_ni_none_ni_true() -> None:
    process = _detail("PRC-VALEUR")
    for value in (None, True):
        refused = _refused(process, Operation("set", "/*/@id", value))
        assert refused.code == "write_xpath_value_invalid"


def test_remove_n_exige_aucune_valeur() -> None:
    out = apply_xml(SMALL, [Operation("remove", "/r/a/@n"), Operation("remove", "/r/text()")])
    assert out.endswith('<r id="r1"><a>texte</a><b/></r>\n')


def test_le_rang_de_l_operation_en_cause_est_nomme() -> None:
    refused = _refused(SMALL, Operation("set", "/r/a/@n", "2"), Operation("set", "/r/@id", None))
    assert (refused.code, refused.index) == ("write_xpath_value_invalid", 1)


async def test_patch_document_refuse_une_valeur_absente_et_n_ecrit_rien(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
) -> None:
    file = "cartographie/processus/prc-valeur.bpmn"
    version = await _written(app, space, "PRC-VALEUR", _detail("PRC-VALEUR"))
    before = await _draft(app, space, file)
    for missing in (
        {"op": "set", "path": "/*/@id"},
        {"op": "set", "path": "/*/@id", "value": True},
    ):
        error, refused = await _patch(
            app, space, "processus", {"key": "PRC-VALEUR"}, version,
            [{"op": "set", "path": "//bpmn:process/@name", "value": "Vente en ligne"}, missing],
        )  # fmt: skip
        assert error, refused
        problem = refused["errors"][0]
        assert (problem["path"], problem["code"]) == (
            "$.operations[1].path",
            "write_xpath_value_invalid",
        )
    assert await _draft(app, space, file) == before


def test_le_texte_d_aide_de_value_dit_la_regle() -> None:
    schema = PatchDocumentArgs.model_json_schema()
    help_text = schema["$defs"]["OperationArg"]["properties"]["value"]["description"]
    assert "a missing value, a boolean, a list or an object is refused" in help_text


# --- Ticket 69523901 : ce que lxml refuse devient un refus nommé ----------------------------

NODES = '<r id="r1"><!-- note --><a n="1">texte</a><?acme outil="1"?><b/>fin</r>'


@pytest.mark.parametrize("path", ["//comment()", "//processing-instruction()"])
@pytest.mark.parametrize("op", ["add", "set"])
def test_un_commentaire_ou_une_instruction_ne_recoit_ni_enfant_ni_remplacant(
    op: str, path: str
) -> None:
    refused = _refused(NODES, Operation(op, path, '<a n="2"/>'))
    assert (refused.code, refused.index) == ("write_xpath_invalid", 0)


def test_un_attribut_ne_s_ajoute_pas_a_un_commentaire() -> None:
    refused = _refused(NODES, Operation("add", "//comment()/@n", "1"))
    assert refused.code == "write_path_not_single"


def test_un_commentaire_se_retire_et_le_texte_qui_le_suit_reste() -> None:
    out = apply_xml(NODES, [Operation("remove", "//comment()")])
    assert out.endswith('<r id="r1"><a n="1">texte</a><?acme outil="1"?><b/>fin</r>\n')
    out = apply_xml(NODES, [Operation("remove", "//processing-instruction()")])
    assert out.endswith('<r id="r1"><!-- note --><a n="1">texte</a><b/>fin</r>\n')
    mixed = apply_xml("<r><t>un <!-- c -->deux</t></r>", [Operation("remove", "//comment()")])
    assert mixed.endswith("<r><t>un deux</t></r>\n")


def test_un_commentaire_hors_de_la_racine_ne_se_modifie_pas() -> None:
    text = "<!-- licence --><r/>"
    for op in ("add", "set", "remove"):
        refused = _refused(text, Operation(op, "/comment()", "<a/>"))
        assert refused.code == "write_xpath_invalid"


@pytest.mark.parametrize(("op", "path"), TARGETS, ids=["add-attr", "set-attr", "texte", "fin"])
@pytest.mark.parametrize("char", ["\x01", "\x00", "\x1f", "\ufffe", "\ud800"])
def test_caractere_que_xml_n_admet_pas_refuse(op: str, path: str, char: str) -> None:
    refused = _refused(SMALL, Operation(op, path, f"a{char}b"))
    assert (refused.code, refused.index) == ("write_xpath_value_invalid", 0)
    assert f"U+{ord(char):04X}" in refused.message


def test_tabulation_et_retours_a_la_ligne_acceptes() -> None:
    out = apply_xml(SMALL, [Operation("set", "/r/a/text()", "un\tdeux\r\ntrois")])
    assert "un\tdeux" in out


@pytest.mark.parametrize("name", ["1x", "a²", "-x"])
def test_nom_d_attribut_refuse_sans_erreur_interne(name: str) -> None:
    refused = _refused(SMALL, Operation("add", f"/r/@{name}", "v"))
    assert refused.code == "write_xpath_invalid"


def test_dans_un_lot_le_rang_est_nomme_et_rien_n_est_ecrit() -> None:
    refused = _refused(
        NODES,
        Operation("set", "/r/a/@n", "2"),
        Operation("add", "//comment()", "<b/>"),
    )
    assert (refused.code, refused.index) == ("write_xpath_invalid", 1)
    refused = _refused(SMALL, Operation("set", "/r/a/@n", "2"), Operation("set", "/r/@id", "a\x01"))
    assert (refused.code, refused.index) == ("write_xpath_value_invalid", 1)


async def test_patch_document_refuse_un_commentaire_ou_un_caractere_de_controle(
    app: FastAPI,
    space: ApiSpace,  # noqa: F811
) -> None:
    file = "cartographie/processus/prc-noeud.bpmn"
    content = _detail("PRC-NOEUD").replace(
        "<bpmn:process ", "<!-- relu par la boutique --><bpmn:process ", 1
    )
    version = await _written(app, space, "PRC-NOEUD", content)
    before = await _draft(app, space, file)
    assert before is not None and b"<!-- relu par la boutique -->" in before
    for operation, code in (
        (
            {"op": "add", "path": "//comment()", "value": "<bpmn:task id='t'/>"},
            "write_xpath_invalid",
        ),
        ({"op": "set", "path": "/*/@id", "value": "a\x01b"}, "write_xpath_value_invalid"),
    ):
        error, refused = await _patch(
            app, space, "processus", {"key": "PRC-NOEUD"}, version,
            [{"op": "set", "path": "//bpmn:process/@name", "value": "Vente en ligne"}, operation],
        )  # fmt: skip
        assert error, refused
        problem = refused["errors"][0]
        assert (problem["path"], problem["code"]) == ("$.operations[1].path", code)
    assert await _draft(app, space, file) == before
