"""Préréglages de nommage des contrats (ticket docflow 369cfbd2) : la référence dans le
manifeste, la règle effective, la lecture des fichiers — sans base. Exemples inventés :
une boutique en ligne, un préréglage « Contrôleurs »."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.sources.contract_naming import (
    NamingRule,
    effective_rule,
    normalized_naming,
    preset_missing,
    section_rule,
    validate_naming,
)
from ossie_studio.sources.manifest import ManifestError, dump_manifest, parse_manifest
from ossie_studio.sources.naming_presets import (
    NamingPreset,
    PresetFile,
    delete_preset,
    file_facts,
    parse_preset,
    preset_document,
    preset_slug_of,
    preset_users,
    presets_in_index,
    read_preset_files,
    write_preset,
)
from ossie_studio.sources.raw_facts import IndexedSources
from ossie_studio.sources.raw_facts import file_facts as source_facts
from ossie_studio.sources.service import read_sources_tree

_MANIFEST = """version: 2
slug: boutique
label: Boutique
type: git
connection: github
parameters: {repository: o/r, branch: main, parsers: [markdown]}
"""
_RULE = NamingRule("{titre}", ("ApiController", "Controller"))
_PRESETS = {"controleurs": _RULE}


def test_regle_effective_resout_le_prereglage() -> None:
    assert section_rule({"preset": "controleurs"}, _PRESETS) == _RULE
    # Règle propre : le préréglage n'y est pour rien.
    own = {"template": "BOUTIQUE {titre}"}
    assert section_rule(own, _PRESETS) == NamingRule("BOUTIQUE {titre}")
    assert section_rule(None, _PRESETS) is None
    # Préréglage absent : pas de règle (proposition actuelle), et l'absence se voit.
    assert section_rule({"preset": "disparu"}, _PRESETS) is None
    assert preset_missing({"preset": "disparu"}, _PRESETS)
    assert not preset_missing({"preset": "controleurs"}, _PRESETS)
    assert not preset_missing(own, {})


def test_reference_exclusive_d_une_regle_propre() -> None:
    assert validate_naming({"preset": "controleurs"}) == []
    assert validate_naming({"preset": "controleurs", "template": "{titre}"}) == [
        "contract_naming_preset_exclusive"
    ]
    assert validate_naming({"preset": "Pas Un Slug"}) == ["contract_naming_preset_invalid"]
    assert normalized_naming({"preset": "controleurs"}) == {"preset": "controleurs"}


def test_manifeste_garde_la_reference() -> None:
    manifest = parse_manifest(_MANIFEST + "contract_naming: {preset: controleurs}\n")
    assert manifest.contract_naming == {"preset": "controleurs"}
    assert parse_manifest(dump_manifest(manifest)) == manifest
    # La règle appliquée à l'exposition : le préréglage résolu (ticket 1ffc4aab, même entrée).
    assert effective_rule(manifest, _PRESETS) == _RULE
    assert effective_rule(manifest) is None
    with pytest.raises(ManifestError) as refused:
        parse_manifest(_MANIFEST + "contract_naming: {preset: controleurs, remove_words: [x]}\n")
    assert refused.value.fields == ["contract_naming_preset_exclusive"]


def test_fichier_de_prereglage_sans_collision_avec_une_source() -> None:
    assert preset_slug_of("sources/controleurs.naming.yaml") == "controleurs"
    # Dans le dossier d'une source, ou nom qui n'est pas un slug : pas un préréglage.
    assert preset_slug_of("sources/boutique/controleurs.naming.yaml") is None
    assert preset_slug_of("sources/Controleurs.naming.yaml") is None
    assert preset_slug_of("governance/controleurs.naming.yaml") is None


def test_parse_prereglage() -> None:
    data = {"label": "Contrôleurs", "template": "{titre}", "remove_words": ["ApiController"]}
    preset, errors = parse_preset("controleurs", data)
    assert errors == []
    assert preset == NamingPreset(
        "controleurs", "Contrôleurs", NamingRule("{titre}", ("ApiController",))
    )
    # Sans libellé : le slug.
    assert parse_preset("ctrl", {"template": "{titre}"})[0] == NamingPreset(
        "ctrl", "ctrl", NamingRule("{titre}")
    )
    # Gabarit de clé facultatif (ticket 9b83d39f), gardé dans le fichier seulement rempli.
    keyed = parse_preset("ctrl", {"template": "{titre}", "key_template": " {dossier:2} "})[0]
    assert keyed is not None
    assert keyed.rule == NamingRule("{titre}", (), "{dossier:2}")
    assert preset_document(keyed) == {
        "label": "ctrl",
        "template": "{titre}",
        "key_template": "{dossier:2}",
    }
    assert parse_preset("x", {"template": "{titre}", "key_template": "{inconnu}"}) == (
        None,
        ["contract_naming_template_invalid"],
    )
    assert parse_preset("x", {"template": ""}) == (None, ["contract_naming_rule_empty"])
    # Des mots seuls font un préréglage (ticket d24ccd99), sans gabarit dans le fichier.
    words_only = parse_preset("mots", {"label": "Mots", "remove_words": ["Controller"]})[0]
    assert words_only is not None
    assert words_only.rule == NamingRule("", ("Controller",))
    assert preset_document(words_only) == {"label": "Mots", "remove_words": ["Controller"]}
    assert parse_preset("x", {"template": "{inconnu}", "autre": 1}) == (
        None,
        ["unknown_key:autre", "contract_naming_template_invalid"],
    )
    assert parse_preset("x", ["pas", "un", "document"]) == (
        None,
        ["contract_naming_preset_invalid"],
    )


def test_ecrire_lire_supprimer_et_sources_qui_l_utilisent(tmp_path: Path) -> None:
    preset = NamingPreset("controleurs", "Contrôleurs", _RULE)
    write_preset(tmp_path, preset)
    (tmp_path / "sources/abime.naming.yaml").write_text("template: [\n")
    (tmp_path / "sources/boutique").mkdir()
    (tmp_path / "sources/boutique/manifest.yaml").write_text(
        _MANIFEST + "contract_naming: {preset: controleurs}\n"
    )
    assert read_preset_files(tmp_path) == [
        PresetFile(
            "abime", "sources/abime.naming.yaml", None, ("contract_naming_preset_unreadable",)
        ),
        PresetFile("controleurs", "sources/controleurs.naming.yaml", preset, ()),
    ]
    # Le fichier à la racine de `sources/` n'est pas lu comme une source.
    assert [e.slug for e in read_sources_tree(tmp_path)] == ["boutique"]
    naming = [
        (e.slug, e.manifest.contract_naming) for e in read_sources_tree(tmp_path) if e.manifest
    ]
    assert preset_users(naming, "controleurs") == ["boutique"]
    assert preset_users(naming, "autre") == []
    assert delete_preset(tmp_path, "controleurs")
    assert not delete_preset(tmp_path, "controleurs")


def test_index_garde_le_texte_du_prereglage() -> None:
    text = b"label: C\ntemplate: '{titre}'\nremove_words: [Controller]\n"
    facts = file_facts("sources/controleurs.naming.yaml", text)
    assert facts is not None
    assert source_facts("sources/controleurs.naming.yaml", text) == facts
    assert file_facts("sources/boutique/manifest.yaml", text) is None
    files = {"sources/controleurs.naming.yaml": ("blob", facts)}
    assert presets_in_index(files) == {"controleurs": NamingRule("{titre}", ("Controller",))}
    # Les sources de l'index ne le prennent pas pour une source.
    assert IndexedSources(files).slugs() == []
