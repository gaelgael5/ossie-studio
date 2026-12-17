"""Nommage des contrats d'une source (ticket docflow 02db8d37) : le calcul seul, sans
base. Exemples inventés : une librairie et une boutique en ligne."""

from __future__ import annotations

import pytest

from ossie_studio.sources.contract_naming import (
    NamingInput,
    NamingRule,
    Proposal,
    collected_stem,
    contract_key,
    current_proposal,
    duplicate_keys,
    propose,
    rule_from_mapping,
    split_words,
    template_problem,
    validate_naming,
)
from ossie_studio.sources.manifest import ManifestError, dump_manifest, parse_manifest

_CODE = "Livres.code.openapi.yaml"


def _item(
    title: str = "",
    collected: str = _CODE,
    origin: str = "src/Livres.cs",
    label: str = "Librairie",
) -> NamingInput:
    return NamingInput(title, collected, origin, label)


def _name(template: str, words: tuple[str, ...] = (), **item: str) -> Proposal:
    return propose(NamingRule(template, words), _item(**item))


# --- Critères d'acceptation ---------------------------------------------------------------


def test_titre_sans_les_mots_retires() -> None:
    got = _name("{titre}", ("ApiController", "Controller"), title="LivresRecommandesApiController")
    assert got == Proposal("LIVRES RECOMMANDES", "LIVRES-RECOMMANDES", by_rule=True)


def test_titre_sans_extension_de_fichier() -> None:
    """Gael, 17/12/2026 : le titre d'un contrat trouvé qui vaut son nom de fichier perd
    `.yaml`, `.yml` ou `.json` sans qu'on ajoute « yaml » aux mots à retirer."""
    assert _name("{titre}", title="Commandes_v1.0.yaml").name == "COMMANDES V1 0"
    assert _name("{titre}", title="stocks.JSON").name == "STOCKS"
    assert _name("{titre}", title="API Commandes").name == "API COMMANDES"


def test_prefixe_et_dossier_compte_depuis_la_fin() -> None:
    got = _name(
        "BOUTIQUE {dossier:2} {titre}",
        ("Controller",),
        title="PaniersController",
        origin="src/Boutique.Catalogue.Web/Areas/Livres/Controllers/PaniersController.cs",
    )
    assert got.name == "BOUTIQUE LIVRES PANIERS"
    assert got.key == "BOUTIQUE-LIVRES-PANIERS"


def test_dossier_hors_limites_vide() -> None:
    assert _name("{dossier:1} {dossier:9} {titre}", title="Avis").name == "SRC AVIS"


def test_variable_inconnue_ou_mal_ecrite_refusee() -> None:
    assert template_problem("{inconnu}") == "{inconnu}"
    assert template_problem("BOUTIQUE {titre") == "{titre"
    assert template_problem("{titre}}") == "}"
    assert template_problem("{dossier:0}") == "{dossier:0}"
    assert template_problem("{dossier}") == "{dossier}"
    assert template_problem("{{titre}}") == "{"
    assert template_problem("X {titre} {fichier} {dossier:12} {source}") is None


def test_trois_champs_vides_pas_de_regle() -> None:
    assert rule_from_mapping({"template": "  ", "remove_words": [" ", ""]}) is None
    assert rule_from_mapping({"template": "", "key_template": ""}) is None
    assert rule_from_mapping({"template": "{titre}", "remove_words": [" Web ", ""]}) == (
        NamingRule("{titre}", ("Web",))
    )


def test_gabarit_vide_avec_des_mots_est_une_regle() -> None:
    # Ticket d24ccd99 : des mots seuls, ou un gabarit de clé seul, font une règle.
    assert rule_from_mapping({"template": "  ", "remove_words": ["Controller"]}) == (
        NamingRule("", ("Controller",))
    )
    assert rule_from_mapping({"remove_words": ["Web"]}) == NamingRule("", ("Web",))
    assert rule_from_mapping({"key_template": "{titre}"}) == NamingRule("", (), "{titre}")


def test_mots_seuls_retirent_de_la_proposition_d_avant() -> None:
    # Critère du ticket d24ccd99 : contrat reconstruit `LivresWebController`.
    item = _item(title="LivresWebController", collected="LivresWebController.code.openapi.yaml")
    assert current_proposal(item).name == "CTR LIVRESWEBCONTROLLER"
    got = propose(NamingRule("", ("Controller", "Web")), item)
    assert got == Proposal("CTR LIVRES", "CTR-LIVRES", by_rule=True)


def test_mots_seuls_sur_un_contrat_sans_radical_partent_du_titre() -> None:
    item = _item(title="API Avis Web", collected="contracts/avis/contrat.full.openapi.yaml")
    got = propose(NamingRule("", ("web",)), item)
    assert got == Proposal("API AVIS", "API-AVIS", by_rule=True)


def test_mots_seuls_qui_ne_laissent_rien_repli_sur_la_proposition_d_avant() -> None:
    bare = _item(title="Controller", collected="contracts/a/contrat.full.openapi.yaml")
    assert propose(NamingRule("", ("Controller",)), bare) == current_proposal(bare)


def test_gabarit_de_cle_seul_garde_le_nom_d_avant() -> None:
    item = _item(collected="contracts/api/commandes-v2.contrat.full.openapi.yaml")
    got = propose(NamingRule("", (), "BOUTIQUE {fichier}"), item)
    assert got == Proposal("CTR COMMANDES", "BOUTIQUE-COMMANDES", by_rule=True)


def test_deux_classes_meme_cle() -> None:
    words = ("ApiController", "Controller")
    found = [
        _name("{titre}", words, title="AvisController", collected="a.code.openapi.yaml"),
        _name("{titre}", words, title="AvisApiController", collected="b.code.openapi.yaml"),
        _name("{titre}", words, title="LivresController", collected="c.code.openapi.yaml"),
    ]
    assert [p.key for p in found] == ["AVIS", "AVIS", "LIVRES"]
    assert duplicate_keys(found) == {"AVIS"}


# --- Découpe et retrait ---------------------------------------------------------------------


def test_decoupe_camelcase_et_separateurs() -> None:
    assert split_words("LivresRecommandesApiController") == [
        "Livres",
        "Recommandes",
        "Api",
        "Controller",
    ]
    assert split_words("APIController") == ["API", "Controller"]
    assert split_words("catalogue-livres_neufs.v2") == ["catalogue", "livres", "neufs", "v2"]


def test_chiffres_restent_avec_le_mot() -> None:
    assert split_words("LivresV2Controller") == ["Livres", "V2", "Controller"]
    assert _name("{titre}", ("Controller",), title="LivresV2Controller").name == "LIVRES V2"


def test_casse_ignoree_et_mot_entier() -> None:
    # `web` retire le mot Web, pas le début de Webinaires.
    got = _name("{titre}", ("web",), title="WebinairesWebCatalogue")
    assert got.name == "WEBINAIRES CATALOGUE"


def test_mot_compose_retire_la_suite_seulement() -> None:
    # `ApiController` ne retire ni `Api` seul ni `Controller` seul.
    got = _name("{titre}", ("ApiController",), title="ApiLivresController")
    assert got.name == "API LIVRES CONTROLLER"


def test_accents_gardes_dans_le_nom_retires_de_la_cle() -> None:
    got = _name("{titre}", ("Contrôleur",), title="ÉditionsAnciennesContrôleur")
    assert got == Proposal("ÉDITIONS ANCIENNES", "EDITIONS-ANCIENNES", by_rule=True)


def test_texte_fixe_garde_meme_s_il_est_dans_la_liste() -> None:
    got = _name("BOUTIQUE {titre}", ("Boutique",), title="BoutiquePaniers")
    assert got.name == "BOUTIQUE PANIERS"


def test_source_et_fichier() -> None:
    got = _name(
        "{source} {fichier}",
        collected="contracts/api/catalogue-v2.contrat.full.openapi.yaml",
        label="Ma librairie",
    )
    assert got.name == "MA LIBRAIRIE CATALOGUE"


def test_fichier_d_une_copie_sans_radical_vient_de_l_origine() -> None:
    got = _name(
        "{fichier}",
        collected="contracts/api/avis/contrat.full.openapi.yaml",
        origin="api/avis/avis-clients_v1.2.yaml",
    )
    assert got.name == "AVIS CLIENTS"


# --- Clé et repli ---------------------------------------------------------------------------


def test_cle_trop_longue_coupee_avec_empreinte() -> None:
    long_a = contract_key("livres " * 12 + "anciens")
    long_b = contract_key("livres " * 12 + "neufs")
    assert len(long_a) <= 64 and len(long_b) <= 64
    assert long_a != long_b
    # La même empreinte que `fileKey` de l'écran (FNV-1a, base 36), vérifiée sur un cas.
    assert contract_key("a" * 80) == "A" * 57 + "-MJQHN9"


def test_nom_vide_repli_sur_la_proposition_d_avant() -> None:
    got = _name(
        "{titre}", ("Controller",), title="Controller", collected="Paniers.code.openapi.yaml"
    )
    assert got == current_proposal(_item(collected="Paniers.code.openapi.yaml"))
    assert got.by_rule is False


def test_sans_regle_proposition_d_avant() -> None:
    item = _item(collected="contracts/api/commandes-v2.contrat.full.openapi.yaml")
    assert propose(None, item) == Proposal(
        "CTR COMMANDES", "COMMANDES-V2-CONTRAT-FULL-OPENAPI", by_rule=False
    )
    bare = _item(title="API Avis", collected="contracts/avis/contrat.full.openapi.yaml")
    assert propose(None, bare) == Proposal("API Avis", "CTR-API-AVIS", by_rule=False)


@pytest.mark.parametrize(
    ("path", "stem"),
    [
        ("contracts/a/commandes.contrat.full.openapi.yaml", "commandes"),
        ("contracts/a/schema.contrat.full.graphql.json", "schema"),
        ("contracts/a/evenements.contrat.full.avro.avsc", "evenements"),
        ("contracts/a/contrat.full.wsdl", ""),
        ("Livres.code.openapi.yaml", "Livres"),
    ],
)
def test_radical_du_fichier_collecte(path: str, stem: str) -> None:
    assert collected_stem(path) == stem


# --- Manifeste ------------------------------------------------------------------------------

_MANIFEST = """version: 2
slug: librairie
label: Librairie
type: git
connection: github
parameters: {repository: o/r, branch: main, parsers: [markdown]}
"""


def test_manifeste_garde_la_regle() -> None:
    text = _MANIFEST + "contract_naming: {template: 'LIB {titre}', remove_words: [Controller]}\n"
    manifest = parse_manifest(text)
    assert manifest.contract_naming == {"template": "LIB {titre}", "remove_words": ["Controller"]}
    assert parse_manifest(dump_manifest(manifest)) == manifest


def test_manifeste_sans_regle_inchange() -> None:
    manifest = parse_manifest(_MANIFEST)
    assert manifest.contract_naming is None
    assert "contract_naming" not in dump_manifest(manifest)
    blank = parse_manifest(_MANIFEST + "contract_naming: {template: ''}\n")
    assert blank.contract_naming is None
    assert "contract_naming" not in dump_manifest(blank)


def test_manifeste_garde_des_mots_seuls_sans_gabarit() -> None:
    # Ticket d24ccd99 : gabarit vide accepté quand les mots sont donnés, et omis à l'écriture.
    text = _MANIFEST + "contract_naming: {template: '', remove_words: [Controller]}\n"
    manifest = parse_manifest(text)
    assert manifest.contract_naming == {"remove_words": ["Controller"]}
    assert parse_manifest(dump_manifest(manifest)) == manifest


def test_manifeste_refuse_une_regle_invalide() -> None:
    with pytest.raises(ManifestError) as refused:
        parse_manifest(_MANIFEST + "contract_naming: {template: '{inconnu}', autre: 1}\n")
    assert refused.value.fields == [
        "unknown_key:contract_naming.autre",
        "contract_naming_template_invalid",
    ]
    assert validate_naming({"template": "{titre}", "remove_words": "Web"}) == [
        "contract_naming_words_invalid"
    ]
    assert validate_naming("x") == ["contract_naming_invalid"]


# --- Gabarit de clé (ticket 9b83d39f) ----------------------------------------------------

_ORIGIN = "src/Boutique.Web/Areas/Livres/Controllers/RecommandesApiController.cs"


def _keyed(key_template: str) -> Proposal:
    rule = NamingRule("{source} {dossier:2} {titre}", ("ApiController", "Controller"), key_template)
    return propose(rule, _item(title="RecommandesApiController", origin=_ORIGIN, label="Boutique"))


def test_gabarit_de_cle_donne_la_cle_sans_toucher_au_nom() -> None:
    got = _keyed("{dossier:2}-{titre}")
    assert got == Proposal("BOUTIQUE LIVRES RECOMMANDES", "LIVRES-RECOMMANDES", by_rule=True)


def test_gabarit_de_cle_vide_cle_tiree_du_nom() -> None:
    assert _keyed("").key == "BOUTIQUE-LIVRES-RECOMMANDES"


def test_gabarit_de_cle_qui_ne_laisse_rien_cle_tiree_du_nom() -> None:
    # `{dossier:9}` est hors limites : le gabarit de clé ne donne rien.
    rule = NamingRule("{titre}", ("Controller",), "{dossier:9}")
    assert propose(rule, _item(title="AvisController")).key == "AVIS"


def test_gabarit_de_cle_trop_long_coupe_avec_empreinte() -> None:
    long = "Recommandes" * 8
    got = propose(NamingRule("{titre}", (), "{titre} A"), _item(title=long))
    other = propose(NamingRule("{titre}", (), "{titre} B"), _item(title=long))
    assert len(got.key) == 64
    assert got.key != other.key


def test_gabarit_de_cle_inconnu_refuse() -> None:
    assert validate_naming({"template": "{titre}", "key_template": "{inconnu}"}) == [
        "contract_naming_template_invalid"
    ]
    assert validate_naming({"template": "{titre}", "key_template": 3}) == [
        "contract_naming_invalid"
    ]


def test_manifeste_garde_le_gabarit_de_cle_seulement_rempli() -> None:
    text = _MANIFEST + "contract_naming: {template: '{titre}', key_template: ' {fichier} '}\n"
    manifest = parse_manifest(text)
    assert manifest.contract_naming == {"template": "{titre}", "key_template": "{fichier}"}
    assert parse_manifest(dump_manifest(manifest)) == manifest
    blank = parse_manifest(_MANIFEST + "contract_naming: {template: '{titre}', key_template: ''}\n")
    assert blank.contract_naming == {"template": "{titre}"}
