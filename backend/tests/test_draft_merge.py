"""Fusion à trois par propriétés."""

from __future__ import annotations

import json

import pytest
import yaml

from ossie_studio.drafts.merge import (
    CONFLICT_MARKER,
    MISSING,
    ObjectMerge,
    merge3,
    merge_object,
    set_pointer,
)
from ossie_studio.errors import ApiError


def test_proprietes_differentes_fusion_auto() -> None:
    base = {"title": "A", "type": "object", "x": 1}
    theirs = {"title": "A publié", "type": "object", "x": 1}
    mine = {"title": "A", "type": "object", "x": 2}
    result = merge3(base, theirs, mine)
    assert result.conflicts == []
    assert result.merged == {"title": "A publié", "type": "object", "x": 2}


def test_meme_propriete_conflit_avec_pointeur() -> None:
    base = {"properties": {"x": {"type": "string"}}}
    theirs = {"properties": {"x": {"type": "integer"}}}
    mine = {"properties": {"x": {"type": "number"}}}
    result = merge3(base, theirs, mine)
    assert [c.pointer for c in result.conflicts] == ["/properties/x/type"]
    conflict = result.conflicts[0]
    assert (conflict.base, conflict.theirs, conflict.mine) == ("string", "integer", "number")


def test_liste_sans_identifiant_conflit_atomique() -> None:
    """Éléments sans clé commune : la liste reste indivisible (f9bd4d93)."""
    base = {"l": [{"x": 1}]}
    result = merge3(base, {"l": [{"x": 1}, {"x": 2}]}, {"l": [{"x": 1}, {"x": 3}]})
    assert [c.pointer for c in result.conflicts] == ["/l"]


def test_liste_de_tags_fusionnee_comme_un_ensemble() -> None:
    result = merge3({"tags": ["a"]}, {"tags": ["a", "b"]}, {"tags": ["a", "c"]})
    assert result.conflicts == []
    assert result.merged == {"tags": ["a", "b", "c"]}


def test_identifiants_en_double_liste_atomique() -> None:
    base = {"l": [{"name": "a"}]}
    theirs = {"l": [{"name": "a"}, {"name": "a", "v": 1}]}
    mine = {"l": [{"name": "a"}, {"name": "b"}]}
    assert [c.pointer for c in merge3(base, theirs, mine).conflicts] == ["/l"]


FIELDS_BASE = {
    "datasets": [
        {
            "name": "client",
            "fields": [
                {"name": "id_client", "type": "string"},
                {"name": "segment", "description": "Segment"},
                {"name": "date_creation", "type": "date"},
            ],
        }
    ]
}


def _fields(*items: dict[str, str]) -> dict[str, object]:
    return {"datasets": [{"name": "client", "fields": list(items)}]}


ID = {"name": "id_client", "type": "string"}
DATE = {"name": "date_creation", "type": "date"}
PAYS = {"name": "pays", "type": "string"}
EMAIL = {"name": "email_contact", "type": "string"}


def test_cas_de_la_maquette_un_seul_conflit_sur_segment() -> None:
    """Maquette du 28/11 : `pays` ajouté côté publié, `email_contact` dans le
    brouillon, `segment` modifié des deux côtés."""
    theirs = _fields(ID, {"name": "segment", "description": "Niveau client A/B/C"}, PAYS, DATE)
    mine = _fields(ID, {"name": "segment", "description": "Segment commercial"}, DATE, EMAIL)
    result = merge3(FIELDS_BASE, theirs, mine)
    assert [c.pointer for c in result.conflicts] == ["/datasets/client/fields/segment/description"]
    names = [f["name"] for f in result.merged["datasets"][0]["fields"]]
    assert names == ["id_client", "segment", "pays", "date_creation", "email_contact"]
    assert sorted(result.auto) == [
        "/datasets/client/fields/email_contact",
        "/datasets/client/fields/pays",
    ]


def test_element_supprime_d_un_cote_inchange_de_l_autre() -> None:
    theirs = _fields(ID, DATE)
    mine = _fields(ID, {"name": "segment", "description": "Segment"}, DATE)
    result = merge3(FIELDS_BASE, theirs, mine)
    assert result.conflicts == []
    assert [f["name"] for f in result.merged["datasets"][0]["fields"]] == [
        "id_client",
        "date_creation",
    ]


def test_element_supprime_d_un_cote_modifie_de_l_autre_conflit() -> None:
    theirs = _fields(ID, DATE)
    mine = _fields(ID, {"name": "segment", "description": "Autre"}, DATE)
    result = merge3(FIELDS_BASE, theirs, mine)
    assert [c.pointer for c in result.conflicts] == ["/datasets/client/fields/segment"]
    assert result.conflicts[0].theirs is MISSING


def test_element_ajoute_des_deux_cotes() -> None:
    same = merge3(FIELDS_BASE, _fields(ID, DATE, PAYS), _fields(ID, DATE, PAYS))
    assert same.conflicts == []
    theirs = _fields(ID, DATE, {"name": "pays", "type": "string"})
    mine = _fields(ID, DATE, {"name": "pays", "type": "code"})
    result = merge3({"datasets": [{"name": "client", "fields": [ID, DATE]}]}, theirs, mine)
    assert [c.pointer for c in result.conflicts] == ["/datasets/client/fields/pays/type"]


def test_set_pointer_dans_une_liste_par_identifiant() -> None:
    doc = _fields(ID, {"name": "segment", "description": "x"})
    set_pointer(doc, "/datasets/client/fields/segment/description", "y")
    assert doc["datasets"][0]["fields"][1] == {"name": "segment", "description": "y"}
    set_pointer(doc, "/datasets/client/fields/segment", MISSING)
    assert doc["datasets"][0]["fields"] == [ID]
    set_pointer(doc, "/datasets/client/fields/pays", PAYS)
    assert doc["datasets"][0]["fields"] == [ID, PAYS]


def test_meme_changement_des_deux_cotes_sans_conflit() -> None:
    result = merge3({"k": 1}, {"k": 2}, {"k": 2})
    assert result.conflicts == [] and result.merged == {"k": 2}


def test_suppression_d_un_cote_sans_modification_de_l_autre() -> None:
    result = merge3({"a": 1, "b": 2}, {"a": 1}, {"a": 1, "b": 2})
    assert result.merged == {"a": 1}
    result = merge3({"a": 1, "b": 2}, {"a": 1, "b": 2}, {"a": 1})
    assert result.merged == {"a": 1}


def test_ajout_de_cle_d_un_seul_cote_garde() -> None:
    result = merge3({"a": 1}, {"a": 1, "t": 1}, {"a": 1, "m": 2})
    assert result.merged == {"a": 1, "t": 1, "m": 2}


def test_merge_object_json_serialise_comme_l_application() -> None:
    base = json.dumps({"a": 1, "b": 1}).encode()
    theirs = json.dumps({"a": 2, "b": 1}).encode()
    mine = json.dumps({"a": 1, "b": 3}).encode()
    merged = merge_object("sources/s/raw/O.schema.yaml", base, theirs, mine)
    assert merged.kind == "auto"
    assert merged.result == b"a: 2\nb: 3\n"  # schéma : YAML déterministe (dump_schema)


def test_merge_object_yaml_conflit() -> None:
    merged = merge_object("sources/s/manifest.yaml", b"label: A\n", b"label: B\n", b"label: C\n")
    assert merged.kind == "conflict"
    assert [c.pointer for c in merged.conflicts] == ["/label"]


def test_supprime_cote_publie_modifie_brouillon() -> None:
    merged = merge_object("sources/s/manifest.yaml", b"label: A\n", None, b"label: C\n")
    assert merged.kind == "deleted_upstream"
    assert merged.theirs is MISSING and merged.mine == {"label": "C"}


def test_supprime_brouillon_modifie_cote_publie() -> None:
    merged = merge_object("sources/s/manifest.yaml", b"label: A\n", b"label: B\n", None)
    assert merged.kind == "deleted_in_draft"


def test_cree_des_deux_cotes_meme_chemin() -> None:
    merged = merge_object("sources/s/manifest.yaml", None, b"label: B\nx: 1\n", b"label: C\ny: 2\n")
    assert merged.kind == "conflict"
    assert [c.pointer for c in merged.conflicts] == ["/label"]


def test_fichier_inconnu_repli_texte() -> None:
    clean = merge_object("doc.txt", b"a\nb\nc\n", b"A\nb\nc\n", b"a\nb\nC\n")
    assert clean.kind == "text" and clean.result == b"A\nb\nC\n"
    clash = merge_object("doc.txt", b"a\n", b"b\n", b"c\n")
    assert clash.kind == "text_conflict"


FICHE = "cartographie/generated/application/paiement.indexation.gab.md"


@pytest.mark.parametrize(
    ("base", "theirs", "mine"),
    [
        (b"---\nancienne\n", b"---\npubliee\n", b"---\nbrouillon\n"),  # changée des deux côtés
        (None, b"---\npubliee\n", b"---\nbrouillon\n"),  # créée des deux côtés
        (b"---\nancienne\n", None, b"---\nbrouillon\n"),  # supprimée côté publié
        (b"---\nancienne\n", b"---\npubliee\n", None),  # supprimée dans le brouillon
    ],
)
def test_conflit_sur_une_fiche_jamais_presente(
    base: bytes | None, theirs: bytes | None, mine: bytes | None
) -> None:
    """Epic bc81f597, ticket cae6084d : un conflit sur une fiche produite n'est jamais
    présenté à la personne. La fusion garde la version du brouillon ; la publication
    recalcule la fiche sur l'état fusionné (`cartographie/production.py`)."""
    merged = merge_object(FICHE, base, theirs, mine)
    assert merged.kind == "auto" and merged.result == mine
    assert merged.conflicts == [] and merged.marked is None


def test_un_markdown_ordinaire_garde_le_repli_texte() -> None:
    """Seules les fiches produites échappent à la fusion : un autre Markdown se fusionne
    comme du texte, conflit compris."""
    clash = merge_object("documentation/page.md", b"a\n", b"b\n", b"c\n")
    assert clash.kind == "text_conflict"


def test_set_pointer() -> None:
    doc = {"properties": {"x": {"type": "number"}}}
    assert set_pointer(doc, "/properties/x/type", "integer") == {
        "properties": {"x": {"type": "integer"}}
    }
    assert set_pointer(doc, "/properties/x", MISSING) == {"properties": {}}


def test_set_pointer_garde_le_type_des_cles_yaml() -> None:
    doc = {"responses": {200: {"description": "ok"}}}
    set_pointer(doc, "/responses/200/description", "OK")
    assert doc == {"responses": {200: {"description": "OK"}}}


def test_choix_sur_un_pointeur_d_element_applique() -> None:
    """Critère 6 de f9bd4d93 : `theirs` sur un conflit d'élément est appliqué."""
    from ossie_studio.drafts.preparation import resolved_content

    path = "modeles/client.json"
    theirs_doc = _fields(ID, {"name": "segment", "description": "Niveau"}, PAYS, DATE)
    mine_doc = _fields(ID, {"name": "segment", "description": "Commercial"}, DATE, EMAIL)
    theirs = json.dumps(theirs_doc).encode()
    merged = merge_object(
        path, json.dumps(FIELDS_BASE).encode(), theirs, json.dumps(mine_doc).encode()
    )
    pointer = "/datasets/client/fields/segment/description"
    content = resolved_content(path, merged, {pointer: "theirs"}, None, theirs)
    assert content is not None
    fields = json.loads(content)["datasets"][0]["fields"]
    assert fields[1] == {"name": "segment", "description": "Niveau"}
    assert [f["name"] for f in fields] == [
        "id_client",
        "segment",
        "pays",
        "date_creation",
        "email_contact",
    ]


# Ticket e0552995 : deux champs d'identité en concurrence. À la fusion, `name` n'est pas
# unique dans la base (deux « Contrôle ») : les éléments sont rapprochés par `id`. Dans
# la seule liste fusionnée, `name` redevient unique : le choix doit garder `id`.
ETAPES_PATH = "cartographie/processus/P.yaml"
ETAPES_BASE = {
    "etapes": [
        {"id": "e1", "name": "Contrôle", "duree": 1},
        {"id": "e2", "name": "Contrôle", "duree": 1},
    ]
}
ETAPES_THEIRS = {
    "etapes": [
        {"id": "e1", "name": "Contrôle", "duree": 2},
        {"id": "e2", "name": "Contrôle final", "duree": 1},
    ]
}
ETAPES_MINE = {
    "etapes": [
        {"id": "e1", "name": "Contrôle", "duree": 3},
        {"id": "e2", "name": "Contrôle", "duree": 1},
    ]
}


def _yaml(value: object) -> bytes:
    return yaml.safe_dump(value, sort_keys=False, allow_unicode=True).encode()


def _etapes_merge() -> ObjectMerge:
    merged = merge_object(ETAPES_PATH, _yaml(ETAPES_BASE), _yaml(ETAPES_THEIRS), _yaml(ETAPES_MINE))
    assert [c.pointer for c in merged.conflicts] == ["/etapes/e1/duree"]
    return merged


def _resolve(resolutions: dict[str, object]) -> object:
    from ossie_studio.drafts.preparation import resolved_content

    out = resolved_content(ETAPES_PATH, _etapes_merge(), resolutions, None, _yaml(ETAPES_THEIRS))
    assert out is not None
    return yaml.safe_load(out)["etapes"]


@pytest.mark.parametrize(("choice", "duree"), [("theirs", 2), ("mine", 3), ({"value": 7}, 7)])
def test_choix_sur_element_identite_concurrente_applique_au_bon_element(
    choice: object, duree: int
) -> None:
    assert _resolve({"/etapes/e1/duree": choice}) == [
        {"id": "e1", "name": "Contrôle", "duree": duree},
        {"id": "e2", "name": "Contrôle final", "duree": 1},
    ]


def test_retrait_d_element_identite_concurrente_retire_le_bon_element() -> None:
    resolutions = {"/etapes/e1/duree": "theirs", "/etapes/e2": {"remove": True}}
    assert _resolve(resolutions) == [{"id": "e1", "name": "Contrôle", "duree": 2}]


def test_pointeur_vers_un_element_inconnu_refuse_sans_ajout() -> None:
    with pytest.raises(ApiError) as caught:
        _resolve({"/etapes/e1/duree": "theirs", "/etapes/e9/duree": {"value": 5}})
    assert caught.value.code == "merge_choice_invalid"


def test_element_entier_repris_par_une_fleche_est_ajoute() -> None:
    """L'ajout reste possible quand c'est le sens du choix : l'élément entier, avec
    l'identifiant que désigne le pointeur."""
    e3 = {"id": "e3", "name": "Archivage", "duree": 1}
    etapes = _resolve({"/etapes/e1/duree": "theirs", "/etapes/e3": {"value": e3}})
    assert [e["id"] for e in etapes] == ["e1", "e2", "e3"]  # type: ignore[attr-defined]


def test_element_ajoute_sans_l_identifiant_du_pointeur_refuse() -> None:
    with pytest.raises(ApiError) as caught:
        _resolve({"/etapes/e1/duree": "theirs", "/etapes/e3": {"value": {"duree": 1}}})
    assert caught.value.code == "merge_choice_invalid"


def test_texte_propose_marque_l_element_en_conflit() -> None:
    from ossie_studio.drafts.preparation import proposed_text

    text = proposed_text(ETAPES_PATH, _etapes_merge())
    assert text is not None
    etapes = yaml.safe_load(text)["etapes"]
    assert etapes == [
        {"id": "e1", "name": "Contrôle", "duree": CONFLICT_MARKER},
        {"id": "e2", "name": "Contrôle final", "duree": 1},
    ]


def test_conflit_sur_un_element_supprime_dans_le_brouillon_marque_et_reprise() -> None:
    """L'élément entier est en conflit (modifié côté publié, supprimé dans le brouillon) :
    absent de la fusion, sa marque est ajoutée au texte proposé, et le choix « publié »
    le reprend."""
    from ossie_studio.drafts.preparation import proposed_text, resolved_content

    mine = {"etapes": [ETAPES_MINE["etapes"][1]]}
    merged = merge_object(ETAPES_PATH, _yaml(ETAPES_BASE), _yaml(ETAPES_THEIRS), _yaml(mine))
    assert [c.pointer for c in merged.conflicts] == ["/etapes/e1"]
    text = proposed_text(ETAPES_PATH, merged)
    assert text is not None and CONFLICT_MARKER in yaml.safe_load(text)["etapes"]
    out = resolved_content(ETAPES_PATH, merged, {"/etapes/e1": "theirs"}, None, _yaml(mine))
    assert out is not None
    assert [e["id"] for e in yaml.safe_load(out)["etapes"]] == ["e2", "e1"]


# Ticket 9790826a : `1 == True` en Python ; la fusion doit distinguer un booléen d'un
# entier, comme l'écriture en aller-retour (`roundtrip`), mais garder 400 == 400.0.
def _bool_merge(base: object, theirs: object, mine: object) -> ObjectMerge:
    return merge_object("domaines/x.yaml", _yaml(base), _yaml(theirs), _yaml(mine))


def test_correction_1_en_true_survit_a_la_fusion_et_reste_au_brouillon() -> None:
    from ossie_studio.drafts.preparation import _same

    theirs = {"nom": "client", "obligatoire": 1, "libelle": "Client final"}
    merged = _bool_merge(
        {"nom": "client", "obligatoire": 1, "libelle": "Client"},
        theirs,
        {"nom": "client", "obligatoire": True, "libelle": "Client"},
    )
    assert merged.kind == "auto"
    result = yaml.safe_load(merged.result or b"")
    assert result == {"nom": "client", "obligatoire": True, "libelle": "Client final"}
    assert result["obligatoire"] is True
    assert not _same("domaines/x.yaml", merged.result, _yaml(theirs))


def test_correction_1_en_true_survit_a_la_fusion_d_un_json() -> None:
    from ossie_studio.drafts.preparation import _same

    path = "modeles/client.json"
    theirs = json.dumps({"obligatoire": 1, "libelle": "Client final"}).encode()
    merged = merge_object(
        path,
        json.dumps({"obligatoire": 1, "libelle": "Client"}).encode(),
        theirs,
        json.dumps({"obligatoire": True, "libelle": "Client"}).encode(),
    )
    assert json.loads(merged.result or b"") == {"obligatoire": True, "libelle": "Client final"}
    assert not _same(path, merged.result, theirs)


def test_true_cote_publie_garde_par_la_fusion() -> None:
    merged = _bool_merge(
        {"obligatoire": 1, "libelle": "Client"},
        {"obligatoire": True, "libelle": "Client"},
        {"obligatoire": 1, "libelle": "Client final"},
    )
    result = yaml.safe_load(merged.result or b"")
    assert result["obligatoire"] is True and result["libelle"] == "Client final"


def test_true_contre_1_des_deux_cotes_conflit() -> None:
    merged = _bool_merge({"obligatoire": 0}, {"obligatoire": True}, {"obligatoire": 1})
    assert merged.kind == "conflict"
    assert [c.pointer for c in merged.conflicts] == ["/obligatoire"]


def test_400_et_400_0_restent_le_meme_nombre() -> None:
    from ossie_studio.drafts.preparation import _same

    merged = _bool_merge({"max": 400}, {"max": 400.0}, {"max": 400})
    assert merged.kind == "auto" and merged.conflicts == []
    assert _same("domaines/x.yaml", b"max: 400\n", b"max: 400.0\n")


def test_seul_ecart_1_contre_true_n_est_pas_le_publie() -> None:
    from ossie_studio.drafts.preparation import _same

    assert not _same("domaines/x.yaml", b"obligatoire: true\n", b"obligatoire: 1\n")
    assert not _same("domaines/x.yaml", b"obligatoire: false\n", b"obligatoire: 0\n")


# Ticket 2366382d : un choix que le serveur ne comprend pas, sur un conflit, est refusé ;
# il écrivait `null` dans le fichier.
def _duree(base: object, theirs: object, mine: object, resolutions: dict[str, object]) -> object:
    from ossie_studio.drafts.preparation import resolved_content

    merged = merge_object("x.yaml", _yaml(base), _yaml(theirs), _yaml(mine))
    assert merged.kind == "conflict"
    out = resolved_content("x.yaml", merged, resolutions, None, _yaml(theirs))
    assert out is not None
    return yaml.safe_load(out)


@pytest.mark.parametrize("choice", ["their", "published", "base", 42, {"valeur": 2}, {}, None])
def test_choix_inconnu_sur_un_conflit_refuse(choice: object) -> None:
    with pytest.raises(ApiError) as caught:
        _duree({"duree": 1}, {"duree": 2}, {"duree": 3}, {"/duree": choice})
    assert caught.value.code == "merge_choice_invalid"
    assert caught.value.args_dict == {"pointer": "/duree"}


@pytest.mark.parametrize(
    ("choice", "expected"),
    [("theirs", {"duree": 2}), ("mine", {"duree": 3}), ({"value": 2}, {"duree": 2})],
)
def test_choix_compris_sur_un_conflit_applique(choice: object, expected: object) -> None:
    assert _duree({"duree": 1}, {"duree": 2}, {"duree": 3}, {"/duree": choice}) == expected


def test_valeur_null_explicite_ecrit_null() -> None:
    assert _duree({"duree": 1}, {"duree": 2}, {"duree": 3}, {"/duree": {"value": None}}) == {
        "duree": None
    }


def test_cote_sans_la_propriete_ou_retrait_retire_la_propriete() -> None:
    base, theirs, mine = {"duree": 1, "x": 1}, {"x": 1}, {"duree": 3, "x": 1}
    assert _duree(base, theirs, mine, {"/duree": "theirs"}) == {"x": 1}
    assert _duree(base, theirs, mine, {"/duree": {"remove": True}}) == {"x": 1}


def test_un_choix_invalide_parmi_plusieurs_refuse_le_tout() -> None:
    with pytest.raises(ApiError) as caught:
        _duree(
            {"a": 1, "b": 1},
            {"a": 2, "b": 2},
            {"a": 3, "b": 3},
            {"/a": "theirs", "/b": "their"},
        )
    assert caught.value.args_dict == {"pointer": "/b"}
