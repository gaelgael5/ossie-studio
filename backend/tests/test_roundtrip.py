"""Écriture YAML et JSON en aller-retour (enabler 14bb8eb8) : une écriture ne
change que les lignes dont le contenu change. Un test par critère d'acceptation."""

from __future__ import annotations

import difflib
import itertools
import json
import random
from pathlib import Path
from typing import Any

import pytest
import yaml
from ruamel.yaml import YAML

from ossie_studio.drafts.merge import merge_object, serialize
from ossie_studio.roundtrip import (
    dump_yaml,
    equal_values,
    render,
    update_json,
    update_yaml,
    write_document,
)
from ossie_studio.tree_guard import LinkedPathError, writing_under
from tests.link_repo import linked_tree


def _fresh(value: Any) -> str:
    return yaml.safe_dump(value, sort_keys=False, allow_unicode=True)


def _changed(before: str, after: str) -> list[str]:
    return [
        line
        for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="")
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    ]


COMMENTED = """# Application de facturation
cle: APP-07   # clé métier
type: application
nom: "App 7"
documentation: >-
  {long_text}
proprietes:
  # niveau métier
  criticite: haute
  zones:
  - eu
  - us
""".format(
    long_text="Un texte assez long pour qu'un rendu à 80 colonnes le replie sur "
    "plusieurs lignes, ce qui ne doit pas arriver."
)


def test_1_seule_la_ligne_modifiee_change_commentaires_gardes() -> None:
    new = yaml.safe_load(COMMENTED)
    new["proprietes"]["criticite"] = "basse"
    out = update_yaml(COMMENTED, new, _fresh)
    assert _changed(COMMENTED, out) == ["-  criticite: haute", "+  criticite: basse"]
    assert (
        "# Application de facturation" in out and "# clé métier" in out and "# niveau métier" in out
    )


def test_2_ordre_guillemets_indentation_et_textes_longs_conserves() -> None:
    new = yaml.safe_load(COMMENTED)
    new["nom"] = "App sept"
    out = update_yaml(COMMENTED, new, _fresh)
    assert _changed(COMMENTED, out) == ['-nom: "App 7"', '+nom: "App sept"']
    four = "racine:\n    enfant:\n        feuille: 1\n    autre: 2\n"
    changed = update_yaml(four, {"racine": {"enfant": {"feuille": 3}, "autre": 2}}, _fresh)
    assert changed == "racine:\n    enfant:\n        feuille: 3\n    autre: 2\n"


def test_3_json_indentation_et_ordre_des_cles() -> None:
    old = '{\n    "z": 1,\n    "a": "é"\n}\n'
    out = update_json(old, {"a": "é", "z": 2, "b": True}, json.dumps)
    assert out == '{\n    "z": 2,\n    "a": "é",\n    "b": true\n}\n'


def test_4_ajout_dans_une_liste_d_objets_sans_reordonner() -> None:
    old = "items:\n- name: a  # premier\n  v: 1\n- name: c\n  v: 3\n"
    new = {"items": [{"name": "a", "v": 1}, {"name": "b", "v": 2}, {"name": "c", "v": 3}]}
    out = update_yaml(old, new, _fresh)
    # Les éléments existants ne bougent pas, b s'insère à sa place ; le
    # commentaire du premier reste.
    assert [i["name"] for i in yaml.safe_load(out)["items"]] == ["a", "b", "c"]
    assert "# premier" in out


def test_4b_reordonnancement_voulu_respecte_ou_ordre_du_fichier_garde() -> None:
    old = "items:\n- name: c\n  v: 3\n- name: a\n  v: 1\n"
    new = {"items": [{"name": "a", "v": 1}, {"name": "b", "v": 2}, {"name": "c", "v": 3}]}
    # Par défaut, l'ordre voulu par l'application fait foi (niveaux réordonnés…).
    assert [i["name"] for i in yaml.safe_load(update_yaml(old, new, _fresh))["items"]] == [
        "a",
        "b",
        "c",
    ]
    # keep_order (valeurs.json) : ordre du fichier, b après son prédécesseur a.
    kept = update_yaml(old, new, _fresh, keep_order=True)
    assert [i["name"] for i in yaml.safe_load(kept)["items"]] == ["c", "a", "b"]


def test_partie_nouvelle_au_style_de_l_application() -> None:
    def flow(value: Any) -> str:
        return yaml.safe_dump(value, sort_keys=False, default_flow_style=None)

    old = "# graphique\nnoeuds:\n  A: {x: 1, y: 2}\n"
    out = update_yaml(old, {"noeuds": {"A": {"x": 1, "y": 2}, "B": {"x": 3, "y": 4}}}, flow)
    assert out == "# graphique\nnoeuds:\n  A: {x: 1, y: 2}\n  B: {x: 3, y: 4}\n"


def test_5_ecriture_sans_changement_aucun_diff(tmp_path: Path) -> None:
    target = tmp_path / "objet.yaml"
    target.write_text(COMMENTED, encoding="utf-8")
    before = target.stat().st_mtime_ns
    write_document(target, yaml.safe_load(COMMENTED), _fresh)
    assert target.read_text(encoding="utf-8") == COMMENTED
    assert target.stat().st_mtime_ns == before  # pas même réécrit


def test_6_cas_limites() -> None:
    # Sans saut de ligne final, CRLF.
    assert update_yaml("a: 1\r\nb: 2", {"a": 1, "b": 3}, _fresh) == "a: 1\r\nb: 3"
    # Accents.
    assert update_yaml("nom: 'Événement'\n", {"nom": "Évé"}, _fresh) == "nom: 'Évé'\n"
    # Ancres et alias.
    old = "base: &b\n    x: 1\nautre: *b\nn: 1\n"
    out = update_yaml(old, {"base": {"x": 1}, "autre": {"x": 1}, "n": 2}, _fresh)
    assert out == "base: &b\n    x: 1\nautre: *b\nn: 2\n"
    # Plusieurs documents : rendu neuf, sans erreur.
    assert update_yaml("a: 1\n---\nb: 2\n", {"a": 2}, _fresh) == "a: 2\n"
    # Texte illisible : rendu neuf.
    assert update_yaml("a: [cassé\n", {"a": 1}, _fresh) == "a: 1\n"


def test_7_nouveau_fichier_rendu_stable(tmp_path: Path) -> None:
    target = tmp_path / "nouveau.yaml"
    write_document(target, {"b": 1, "a": [1, 2]}, _fresh)
    first = target.read_text(encoding="utf-8")
    write_document(target, {"b": 1, "a": [1, 2]}, _fresh)
    assert target.read_text(encoding="utf-8") == first == _fresh({"b": 1, "a": [1, 2]})


def test_cle_ajoutee_a_sa_place_dans_un_fichier_trie() -> None:
    old = "description: x\nproperties:\n  a:\n    type: string\n  c:\n    type: string\ntitle: T\n"
    new = yaml.safe_load(old)
    new["properties"]["b"] = {"type": "integer"}
    out = update_yaml(old, new, _fresh)
    assert _changed(old, out) == ["+  b:", "+    type: integer"]


def test_fusion_ecrite_sur_le_brouillon_garde_ses_commentaires() -> None:
    """Le résultat d'une fusion s'écrit sur la version du brouillon."""
    base = b"a: 1\nb: 1\n"
    theirs = b"a: 1\nb: 2\n"
    mine = b"# commentaire du brouillon\na: 5  # retouche\nb: 1\n"
    merged = merge_object("x.yaml", base, theirs, mine)
    assert merged.kind == "auto"
    assert merged.result == b"# commentaire du brouillon\na: 5  # retouche\nb: 2\n"
    assert serialize("x.yaml", {"a": 1}) == b"a: 1\n"  # sans texte existant : rendu neuf


def test_render_hors_yaml_json_rendu_neuf() -> None:
    assert render("note.md", "ancien", "x", lambda v: f"neuf {v}") == "neuf x"


def test_cartographie_objet_modifie_garde_ses_commentaires(tmp_path: Path) -> None:
    """Intégration : `save_object` sur un objet commenté ne change que sa ligne."""
    from dataclasses import replace

    from ossie_studio.cartographie.space import read_cartographie, save_object

    types = tmp_path / "cartographie/types"
    types.mkdir(parents=True)
    (types / "processus.schema.yaml").write_text(
        "title: Processus\nx-archimate: BusinessProcess\ntype: object\n"
    )
    target = tmp_path / "cartographie/objets/processus/prc-x.yaml"
    target.parent.mkdir(parents=True)
    before = (
        "# relu par l'équipe métier\ncle: PRC-X\ntype: processus\nnom: Vente  # libellé court\n"
    )
    target.write_text(before)
    # Un objet est désigné par `type/CLÉ` (ticket 421832ee).
    _path, obj = read_cartographie(tmp_path).objects["processus/PRC-X"]
    save_object(tmp_path, replace(obj, name="Vente en ligne"), create=False)
    after = target.read_text()
    assert _changed(before, after) == [
        "-nom: Vente  # libellé court",
        # Le commentaire garde sa colonne ; la valeur plus longue la dépasse.
        "+nom: Vente en ligne # libellé court",
    ]


def test_referentiel_valeurs_ordre_garde_nouvelle_valeur_a_sa_place(tmp_path: Path) -> None:
    """Gael (28/11) : l'ordre des valeurs existantes est gardé, une nouvelle valeur
    se place dans l'ordre des clés ; le diff ne montre que la valeur ajoutée."""
    from ossie_studio.referentiels.repo import write_referentiel

    model = {
        "type": "object",
        "x-key": ["code"],
        "properties": {"code": {"type": "string"}, "nom": {"type": "string"}},
        "required": ["code"],
    }
    write_referentiel(tmp_path, "pays", model, [{"code": "FR", "nom": "France"}], create=True)
    values = tmp_path / "referentiels/pays/valeurs.json"
    # Un humain a réordonné le fichier : DE après FR.
    values.write_text(
        '[\n  {\n    "code": "FR",\n    "nom": "France"\n  },\n'
        '  {\n    "code": "DE",\n    "nom": "Allemagne"\n  }\n]\n'
    )
    before = values.read_text()
    write_referentiel(
        tmp_path,
        "pays",
        model,
        [
            {"code": "FR", "nom": "France"},
            {"code": "DE", "nom": "Allemagne"},
            {"code": "ES", "nom": "Espagne"},
        ],
        create=False,
    )
    after = values.read_text()
    # Ordre gardé (FR, DE) ; ES après son prédécesseur dans l'ordre des clés (DE).
    assert [v["code"] for v in json.loads(after)] == ["FR", "DE", "ES"]
    assert all(line.startswith("+") for line in _changed(before, after))


# --- Lot b : domaines, assets, gouvernance, imports (14bb8eb8) ---------------------


def test_domaine_commente_garde_ses_commentaires(tmp_path: Path) -> None:
    """Les fichiers d'un domaine (ticket 8962ed8d : `<domaine>.domain.yaml` et un jeu de
    fichiers par dataset) s'écrivent en aller-retour."""
    from dataclasses import replace

    from ossie_studio.domains.documents import Dataset, Domain, read_domain, write_domain

    produit = Dataset("Produit", "shop.produit", True, False, description="Un produit.")
    write_domain(tmp_path, Domain(name="shop", label="Shop", datasets=[produit]))
    head = tmp_path / "domaines/shop.domain.yaml"
    before = "# domaine relu en comité\n" + head.read_text()
    head.write_text(before)
    dataset = tmp_path / "domaines/shop.produit.dataset.yaml"
    dataset_before = "# dataset relu en comité\n" + dataset.read_text()
    dataset.write_text(dataset_before)
    extend = tmp_path / "domaines/shop.produit.extend.yaml"
    extend_before = "# rien à dire\n" + extend.read_text()
    extend.write_text(extend_before)
    domain = read_domain(tmp_path, "shop")
    assert domain is not None
    domain.datasets[0].description = "Un produit en promotion."
    write_domain(tmp_path, replace(domain, label="Vente à l'article"))
    after = head.read_text()
    assert after.startswith("# domaine relu en comité\n")
    assert [line for line in _changed(before, after) if "label" not in line] == []
    dataset_after = dataset.read_text()
    assert dataset_after.startswith("# dataset relu en comité\n")
    assert [ln for ln in _changed(dataset_before, dataset_after) if "description" not in ln] == []
    assert extend.read_text() == extend_before  # rien n'y change : pas réécrit


def test_asset_extend_ne_change_que_la_description(tmp_path: Path) -> None:
    from ossie_studio.sources.asset_files import load_asset, write_asset

    file = tmp_path / "sources/s/assets/commande.schema.yaml"
    write_asset(file, {"$id": "commande.schema.yaml", "title": "Commande", "x-description": "A"})
    ext = file.with_name("commande.extend.yaml")
    before = "# travail de l'équipe data\n" + ext.read_text()
    ext.write_text(before)
    asset = load_asset(file)
    asset["x-description"] = "B"
    schema_before = file.read_text()
    write_asset(file, asset)
    assert file.read_text() == schema_before  # schéma inchangé : pas réécrit
    after = ext.read_text()
    assert after.startswith("# travail de l'équipe data\n")
    assert len(_changed(before, after)) == 2


def test_regle_de_tags_commentee(tmp_path: Path) -> None:
    from dataclasses import replace

    from ossie_studio.governance.tag_rules import TagRule, rule_path, write_tag_rule

    rule = TagRule("pii", "PII", ("*.cs",), {"name": ("email",)}, ("pii",))
    write_tag_rule(tmp_path, rule)
    target = tmp_path / rule_path("pii")
    before = "# validée par la gouvernance\n" + target.read_text()
    target.write_text(before)
    write_tag_rule(tmp_path, replace(rule, name="Données personnelles"))
    after = target.read_text()
    assert _changed(before, after) == ["-name: PII", "+name: Données personnelles"]


def test_declaration_d_import_commentee(tmp_path: Path) -> None:
    from dataclasses import replace

    from ossie_studio.imports.declaration import ImportDeclaration
    from ossie_studio.imports.files import write_import

    decl = ImportDeclaration("pays", "Pays", "csv", separator=";")
    write_import(tmp_path, "referentiels/r/imports", decl, "{}", b"a;b\n", create=True)
    target = tmp_path / "referentiels/r/imports/pays.yaml"
    before = "# fichier fourni par la DSI\n" + target.read_text()
    target.write_text(before)
    write_import(tmp_path, "referentiels/r/imports", replace(decl, label="Pays ISO"),
                 "{}", b"a;b\n", create=False)  # fmt: skip
    after = target.read_text()
    assert _changed(before, after) == ["-label: Pays", "+label: Pays ISO"]


@pytest.mark.parametrize("kind", ["cible_existante", "lien_casse"])
def test_ecriture_sur_un_lien_symbolique_refusee_sans_toucher_la_cible(
    tmp_path: Path, kind: str
) -> None:
    """Tickets 280c9dc9 et 15e80eea : l'écrivain commun à la gouvernance, la
    cartographie, les domaines et les référentiels n'écrit jamais à travers un lien
    symbolique du dépôt (il lirait puis réécrirait un fichier du serveur)."""
    tree = linked_tree(
        tmp_path,
        {"governance/tags/pii.yaml": "label: PII\n"},
        {"governance/tags/lie.yaml": "{secret}" if kind == "cible_existante" else "{outside}/x"},
    )
    with pytest.raises(LinkedPathError):
        write_document(tree.root / "governance/tags/lie.yaml", {"label": "PWNED"}, _fresh)
    assert tree.intact()
    assert (tree.root / "governance/tags/lie.yaml").is_symlink()
    # Un fichier ordinaire s'écrit toujours.
    write_document(tree.root / "governance/tags/pii.yaml", {"label": "Autre"}, _fresh)
    assert (tree.root / "governance/tags/pii.yaml").read_text() == "label: Autre\n"


def test_ecriture_sous_un_dossier_lie_refusee_pendant_une_ecriture_du_brouillon(
    tmp_path: Path,
) -> None:
    """Tickets 280c9dc9 et 15e80eea : pendant une écriture du brouillon (racine de la
    vue connue), un dossier parent lié est refusé aussi — c'est le cas des écrivains de
    la cartographie, qui ne reçoivent qu'un chemin."""
    tree = linked_tree(
        tmp_path, {"cartographie/a.yaml": "a: 1\n"}, {"cartographie/lie": "{outside}"}
    )
    target = tree.root / "cartographie/lie/x.yaml"
    with writing_under(tree.root), pytest.raises(LinkedPathError):
        write_document(target, {"label": "PWNED"}, _fresh)
    assert tree.intact()
    with writing_under(tree.root):
        write_document(tree.root / "cartographie/b.yaml", {"label": "B"}, _fresh)
    assert (tree.root / "cartographie/b.yaml").read_text() == "label: B\n"


# --- Textes que YAML 1.1 lit autrement (ticket e7237858) ----------------------------

# Textes que PyYAML écrit sans guillemets et que ruamel (YAML 1.2) relit comme des
# nombres : un seul dans le document faisait perdre leurs guillemets aux autres valeurs.
_TRIGGERS = [
    "08", "09", "08000", "0612345678", "1e3", "1E5", "2e10", "12e03", "1.5e3", "1.e3",
    "4e2", "6E-3", "1e-3", "0o17", "+.5",
]  # fmt: skip
# Textes que `yaml.safe_load` lit comme un booléen ou un nombre s'ils n'ont pas de
# guillemets.
_AMBIGUOUS = [
    "yes", "Yes", "YES", "no", "No", "NO", "on", "On", "ON", "off", "Off", "OFF", "12:30",
]  # fmt: skip


def _typed(value: Any) -> Any:
    """La valeur avec ses types : `True` n'est pas `1`, `"8"` n'est pas `8`."""
    if isinstance(value, dict):
        return {(type(k).__name__, k): _typed(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_typed(v) for v in value]
    return (type(value).__name__, value)


def _read_ruamel(text: str) -> Any:
    return YAML(typ="safe", pure=True).load(text)


def _assert_read_back(text: str, expected: Any) -> None:
    """Les deux lectures (PyYAML, ruamel) rendent la valeur écrite, types compris."""
    assert _typed(yaml.safe_load(text)) == _typed(expected), text
    assert _typed(_read_ruamel(text)) == _typed(expected), text


def test_texte_ambigu_enregistre_a_cote_d_un_code_postal_reste_un_texte(tmp_path: Path) -> None:
    """Le scénario du ticket : un objet de cartographie qui porte `08000`."""
    from ossie_studio.referentiels.model import dump_model

    target = tmp_path / "CRM.yaml"
    head = {"cle": "CRM", "nom": "CRM Ventes"}
    first = head | {"proprietes": {"code_postal": "08000", "pays": "FR"}}
    write_document(target, first, dump_model)
    changed = {"code_postal": "08000", "pays": "NO", "astreinte": "Yes", "ouverture": "12:30"}
    second = head | {"proprietes": changed}
    write_document(target, second, dump_model)
    text = target.read_text(encoding="utf-8")
    assert "pays: 'NO'" in text and "astreinte: 'Yes'" in text and "ouverture: '12:30'" in text
    _assert_read_back(text, second)


@pytest.mark.parametrize("trigger", _TRIGGERS)
def test_texte_ambigu_ajoute_ou_modifie_dans_un_document_a_declencheur(trigger: str) -> None:
    """Valeur de dictionnaire, élément de liste, clé : relus tels qu'écrits."""
    old = _fresh({"cle": "APP", "ref": trigger, "pays": "FR", "zones": ["FR"], "sous": {"a": "b"}})
    for text in _AMBIGUOUS:
        new = {
            "cle": "APP",
            "ref": trigger,
            "pays": text,  # valeur modifiée
            "zones": ["FR", text],  # élément ajouté
            "sous": {"a": "b", text: "clé ajoutée"},
            "ajout": text,  # valeur ajoutée
            "bloc": {"x": [text], "y": {text: text}},  # partie entière ajoutée
        }
        _assert_read_back(update_yaml(old, new, _fresh), new)


@pytest.mark.parametrize("trigger", _TRIGGERS)
def test_declencheur_en_cle_ou_en_element_de_liste(trigger: str) -> None:
    old = _fresh({"codes": {trigger: "Ardennes"}, "liste": [trigger], "pays": "FR"})
    new = {
        "codes": {trigger: "Ardennes", "on": "No", "off": {"no": "YES"}},
        "liste": [trigger, "Off"],
        "pays": "NO",
    }
    _assert_read_back(update_yaml(old, new, _fresh), new)


def test_nombre_a_exposant_ajoute_a_cote_d_un_declencheur_reste_un_nombre() -> None:
    """ruamel écrit `1e+16`, que PyYAML relit comme un texte : même famille."""
    old = _fresh({"code": "08000"})
    new = {"code": "08000", "seuil": 1e16, "pas": 1e-07, "liste": [1e22, -1e-10]}
    new["sous"] = {"x": 1e16}
    _assert_read_back(update_yaml(old, new, _fresh), new)
    # Sous une clé que ruamel relit autrement, la partie n'a plus de rendu neuf à suivre.
    keyed = {"code": "08000", "08": {"seuil": 1e16, "infini": float("inf"), "pays": "NO"}}
    _assert_read_back(update_yaml(old, keyed, _fresh), keyed)


def test_texte_ambigu_garde_ses_guillemets_quelle_que_soit_la_cause_du_repli() -> None:
    """Le rendu neuf peut ne pas se relire à l'identique pour d'autres raisons."""
    import datetime
    import math

    old = "pays: FR\n"
    # NaN n'est jamais égal à lui-même.
    out = update_yaml(old, {"pays": "NO", "mesure": float("nan"), "mode": "on"}, _fresh)
    read = yaml.safe_load(out)
    assert read["pays"] == "NO" and read["mode"] == "on" and math.isnan(read["mesure"])
    # Une date avec fuseau : ruamel la relit dans un type à lui.
    moment = datetime.datetime(2026, 12, 8, 10, 0, tzinfo=datetime.UTC)
    stamped = {"pays": "NO", "vu": moment, "mode": "Off"}
    assert yaml.safe_load(update_yaml(old, stamped, _fresh)) == stamped
    # Un rendu neuf qui ne dit pas tout, ou que ruamel ne relit pas.
    new = {"pays": "NO", "mode": {"on": "Yes"}, "liste": ["No", 1e16]}
    partial = update_yaml(old, new, lambda value: _fresh({"pays": value["pays"]}))
    _assert_read_back(partial, new)
    _assert_read_back(update_yaml(old, new, lambda _value: "a: [cassé\n"), new)


def test_document_sans_declencheur_memes_octets_qu_avant() -> None:
    """Le témoin du ticket : sans `08000`, le texte écrit ne change pas."""
    old = "cle: CRM\nnom: CRM Ventes\nproprietes:\n  pays: FR\n"
    new = {
        "cle": "CRM",
        "nom": "CRM Ventes",
        "proprietes": {"pays": "NO", "astreinte": "Yes", "ouverture": "12:30", "seuil": 1e16},
    }
    assert update_yaml(old, new, _fresh) == (
        "cle: CRM\nnom: CRM Ventes\nproprietes:\n  pays: 'NO'\n  astreinte: 'Yes'\n"
        "  ouverture: '12:30'\n  seuil: 1.0e+16\n"
    )


def test_avec_ou_sans_declencheur_seule_sa_ligne_differe() -> None:
    """Une partie ajoutée garde le style de l'application (ici un point par ligne)
    même quand le document porte un déclencheur."""

    def flow(value: Any) -> str:
        return yaml.safe_dump(value, sort_keys=False, default_flow_style=None)

    old = "noeuds:\n  A: {x: 1, y: 2}\n"
    new = {"noeuds": {"A": {"x": 1, "y": 2}, "B": {"x": 3, "y": 4, "pays": "NO"}}}
    plain = update_yaml(old, new, flow)
    assert plain == "noeuds:\n  A: {x: 1, y: 2}\n  B: {x: 3, y: 4, pays: 'NO'}\n"
    for trigger in _TRIGGERS:
        with_trigger = update_yaml(old + f"code: {trigger}\n", new | {"code": trigger}, flow)
        assert with_trigger == plain + f"code: '{trigger}'\n"


def test_fusion_ecrite_sur_le_brouillon_texte_ambigu_reste_un_texte() -> None:
    """Critère 5 : `serialize(..., like=)` a la même garantie."""
    like = b"# brouillon\ncle: CRM\ncode_postal: 08000\npays: FR\n"
    value = {"cle": "CRM", "code_postal": "08000", "pays": "NO", "astreinte": "Yes", "on": "12:30"}
    out = serialize("x.yaml", value, like=like).decode("utf-8")
    assert out.startswith("# brouillon\n")
    _assert_read_back(out, value)


def test_json_inchange_par_les_textes_ambigus() -> None:
    old = '{\n  "code": "08000",\n  "pays": "FR"\n}\n'
    out = update_json(old, {"code": "08000", "pays": "NO", "seuil": 1e16}, json.dumps)
    assert out == '{\n  "code": "08000",\n  "pays": "NO",\n  "seuil": 1e+16\n}\n'


_TEXTS = [
    *_TRIGGERS, *_AMBIGUOUS, "FR", "CRM Ventes", "é", "a: b", "", "x\ny", "- x", "#x", "true",
    "null", "~", "y", "N", "42", "010", "0x1F", "1_000", "2026-12-08", "=", ".inf", "1.",
]  # fmt: skip
# Avec les nombres que ruamel lit dans un déclencheur (`08` -> 8, `1e3` -> 1000.0,
# `0o17` -> 15, `+.5` -> 0.5, `010` -> 10) : un tel nombre qui remplace le texte se
# relit nombre (ticket 89f17422).
_NUMBERS = [
    0, 1, -7, 42, 10**20, 1.5, 40.0, 1e22, 1e-07, 1.5e300, float("inf"),
    8, 9, 1000.0, 15, 0.5, 10, 100000.0, 1500.0, 0.001, 0.006,
]  # fmt: skip
_KEYS = ["nom", "pays", "code", "mode", "liste", "sous", "on", "no", "yes", "off", "08", "1e3"]


def _random_scalar(rng: random.Random) -> Any:
    roll = rng.random()
    if roll < 0.65:
        return rng.choice(_TEXTS)
    if roll < 0.85:
        return rng.choice(_NUMBERS)
    return rng.choice([True, False, None])


def _random_value(rng: random.Random, depth: int) -> Any:
    roll = rng.random()
    if depth >= 3 or roll < 0.55:
        return _random_scalar(rng)
    if roll < 0.8:
        return {rng.choice(_KEYS): _random_value(rng, depth + 1) for _ in range(rng.randint(0, 4))}
    # Jamais d'élément nul dans une liste : ruamel l'écrit `- ` seul, et une liste qui
    # commence ainsi fait lever IndexError à l'écriture suivante (autre défaut voisin).
    items = [_random_value(rng, depth + 1) for _ in range(rng.randint(0, 4))]
    return [item for item in items if item is not None]


def _retouched(rng: random.Random, node: Any) -> Any:
    """Une copie de `node` avec des valeurs ajoutées, modifiées ou retirées."""
    if isinstance(node, dict):
        kept = {k: v for k, v in node.items() if rng.random() > 0.1}
        out = {
            k: _random_value(rng, 2) if rng.random() < 0.2 else _retouched(rng, v)
            for k, v in kept.items()
        }
        for _ in range(rng.choice([0, 0, 1, 2])):
            out.setdefault(rng.choice(_KEYS), _random_value(rng, 2))
        return out
    if isinstance(node, list):
        items = [_retouched(rng, v) for v in node if rng.random() > 0.1]
        if rng.random() < 0.3:
            items.insert(rng.randint(0, len(items)), _random_value(rng, 2))
        return [item for item in items if item is not None]
    return _random_scalar(rng) if rng.random() < 0.2 else node


def test_tirage_aleatoire_relecture_egale_a_la_valeur_ecrite() -> None:
    """Critère 3 : le cycle réel — premier rendu, puis deux enregistrements de valeurs
    retouchées — avec les trois rendus neufs de l'application. Graine fixe."""
    from ossie_studio.parsers.conventions import dump_schema
    from ossie_studio.referentiels.model import dump_model

    rng = random.Random(20261208)  # noqa: S311 — tirage rejouable, pas un secret
    for index in range(240):
        fresh = (_fresh, dump_schema, dump_model)[index % 3]
        value = {rng.choice(_KEYS): _random_value(rng, 1) for _ in range(rng.randint(1, 6))}
        text = fresh(value)
        for _ in range(2):
            value = _retouched(rng, value)
            text = render("objet.yaml", text, value, fresh)
            _assert_read_back(text, value)


# Ticket ab5e8cf9 : ruamel écrit une valeur vide en tête de liste sous la forme d'une
# ligne `- ` seule, que sa devinette d'indentation (`load_yaml_guess_indent`) ne sait
# pas lire : l'écriture suivante du fichier levait IndexError.
@pytest.mark.parametrize(
    "value",
    [
        {"valeurs": [None, "a"]},
        {"valeurs": [None, None]},
        {"l": [[None, "a"], ["b"]]},
        {"l": [{"x": [None, 1]}]},
        {"valeurs": ["a", None, "b"]},
    ],
    ids=["en_tete", "seuls_null", "tete_imbriquee", "sous_une_cle_imbriquee", "au_milieu"],
)
def test_liste_a_valeur_vide_se_reecrit_sans_erreur(value: dict[str, Any]) -> None:
    text = render("f.yaml", "x: 1\n", value, _fresh)
    assert yaml.safe_load(text) == value
    changed = {**value, "y": 2}
    again = render("f.yaml", text, changed, _fresh)
    assert yaml.safe_load(again) == changed
    assert yaml.safe_load(render("f.yaml", again, value, _fresh)) == value


@pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_fichier_deja_ecrit_avec_une_ligne_tiret_seule_reste_modifiable(eol: str) -> None:
    """Un fichier écrit avant la correction (`- ` seul) s'écrit de nouveau, et seule la
    ligne modifiée change, fins de ligne comprises."""
    old = eol.join(["nom: liste", "valeurs:", "- ", "- a", ""])
    out = update_yaml(old, {"nom": "autre", "valeurs": [None, "a"]}, _fresh)
    assert out == old.replace("nom: liste", "nom: autre")


def test_indentation_devinee_inchangee_sans_valeur_vide() -> None:
    old = "valeurs:\n    -   a\n    -   b\nnom: x\n"
    out = update_yaml(old, {"valeurs": ["a", "b", "c"], "nom": "x"}, _fresh)
    assert out == "valeurs:\n    -   a\n    -   b\n    -   c\nnom: x\n"


# --- Ancien texte que les deux lectures ne lisent pas pareil (ticket 89f17422) --------
# ruamel (YAML 1.2) lit `08` comme 8, PyYAML (YAML 1.1, la lecture de l'application)
# comme le texte « 08 ». Quand un nombre égal pour ruamel remplaçait un tel texte, le
# nœud d'origine était gardé : l'application relisait toujours le texte.
@pytest.mark.parametrize(
    ("written", "number"),
    [
        ("08", 8), ("09", 9), ("1e3", 1000.0), ("0o17", 15), ("+.5", 0.5), ("010", 10),
        ("1.5e3", 1500.0),
    ],
)  # fmt: skip
def test_nombre_qui_remplace_un_texte_lu_autrement_se_relit_nombre(
    tmp_path: Path, written: str, number: float
) -> None:
    target = tmp_path / "f.yaml"
    target.write_text(f"a: {written}\nb: x\n", encoding="utf-8")
    write_document(target, {"a": number, "b": "x"}, dump_yaml)
    _assert_read_back(target.read_text(encoding="utf-8"), {"a": number, "b": "x"})
    # Dans une liste et sous une clé imbriquée, à côté d'une valeur inchangée.
    target.write_text(f"l:\n- {written}\n- y\nm:\n  n: {written}\n", encoding="utf-8")
    write_document(target, {"l": [number, "y"], "m": {"n": number}}, dump_yaml)
    _assert_read_back(target.read_text(encoding="utf-8"), {"l": [number, "y"], "m": {"n": number}})


def test_texte_lu_nombre_par_l_application_remplace_par_le_meme_texte() -> None:
    """`12:30` nu : un texte pour ruamel, 750 pour PyYAML. Le document qui y met le texte
    « 12:30 » change pour l'application : il s'écrit, entre guillemets."""
    out = update_yaml("a: 12:30\nb: x\n", {"a": "12:30", "b": "x"}, dump_yaml)
    _assert_read_back(out, {"a": "12:30", "b": "x"})


def test_document_inchange_pour_les_deux_lectures_rendu_a_l_octet() -> None:
    old = "# tête\na: 8   # nombre\nb: '08'\nc: 1.0e+3\nd: [1, 2]\n"
    assert update_yaml(old, {"a": 8, "b": "08", "c": 1000.0, "d": [1, 2]}, dump_yaml) == old
    # Seule la valeur modifiée bouge ; un texte lu pareil par les deux garde son écriture.
    out = update_yaml(old, {"a": 9, "b": "08", "c": 1000.0, "d": [1, 2]}, dump_yaml)
    assert _changed(old, out) == ["-a: 8   # nombre", "+a: 9   # nombre"]


# --- Ancre, alias, clé de fusion (ticket C5) --------------------------------------------


def _reads(text: str, expected: Any) -> None:
    """Le texte, relu comme le relit l'application, vaut la valeur demandée."""
    assert equal_values(yaml.safe_load(text), expected), text


ANCHORED = "base: &b\n  x: 1\nother: *b\n"
MERGED = "base: &b\n  x: 1\n  y: 2\nchild:\n  <<: *b\n  z: 3\n"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (ANCHORED, {"base": {"x": 1}, "other": {"x": 2}}),  # modification côté alias
        (ANCHORED, {"base": {"x": 5}, "other": {"x": 1}}),  # modification côté ancre
        (MERGED, {"base": {"x": 1, "y": 2}, "child": {"y": 2, "z": 3}}),  # clé héritée retirée
        ("a: &v hello\nb: *v\n", {"a": "hello", "b": "salut"}),  # alias d'un texte simple
        ("a: &v hello\nb: *v\n", {"a": "salut", "b": "hello"}),
        ("l: &l [1, 2]\nm:\n- *l\n- 3\n", {"l": [1, 2], "m": [[1, 2, 9], 3]}),  # dans une liste
        (
            "a: &t {k: 1}\nb: *t\nc: *t\n",  # ancre utilisée trois fois
            {"a": {"k": 1}, "b": {"k": 2}, "c": {"k": 1}},
        ),
        (
            "p: &id001\n- a\n- b\nq: *id001\n",  # écrit autrefois par `dump_yaml`
            {"p": ["a", "b"], "q": ["a", "c"]},
        ),
    ],
)
def test_valeur_partagee_modifiee_d_un_seul_cote(old: str, new: dict[str, Any]) -> None:
    out = update_yaml(old, new, dump_yaml)
    _reads(out, new)


def test_ancre_intacte_si_la_modification_ne_la_touche_pas() -> None:
    """Une clé sans rapport avec l'ancre change : seules ses lignes bougent, l'ancre et
    l'alias restent (pas de rendu neuf)."""
    old = "# tête\nbase: &b\n  x: 1\nother: *b\nc: 3\n"
    new = {"base": {"x": 1}, "other": {"x": 1}, "c": 4}
    out = update_yaml(old, new, dump_yaml)
    _reads(out, new)
    assert _changed(old, out) == ["-c: 3", "+c: 4"]


def test_rendu_neuf_sans_ancre_ni_alias() -> None:
    shared = ["a", "b"]
    text = dump_yaml({"p": shared, "q": shared})
    assert "&" not in text and "*" not in text
    assert yaml.safe_load(text) == {"p": ["a", "b"], "q": ["a", "b"]}
    # Puis une seule des deux copies change : écriture en aller-retour, valeur juste.
    new = {"p": ["a", "b"], "q": ["a", "c"]}
    out = update_yaml(text, new, dump_yaml)
    _reads(out, new)
    assert _changed(text, out) == ["-- b", "+- c"]


# --- Ticket C16 : fins de ligne du fichier et marqueur de document -----------------


def _json_fresh(value: Any) -> str:
    return json.dumps(value, indent=2) + "\n"


def test_fichier_yaml_en_crlf_garde_ses_fins_de_ligne(tmp_path: Path) -> None:
    target = tmp_path / "doc.yaml"
    before = b"# commentaire\r\na: 1\r\nb: 2\r\nc: 3\r\n"
    target.write_bytes(before)
    write_document(target, {"a": 1, "b": 5, "c": 3}, dump_yaml)
    after = target.read_bytes()
    assert after == b"# commentaire\r\na: 1\r\nb: 5\r\nc: 3\r\n"
    assert _changed(before.decode(), after.decode()) == ["-b: 2", "+b: 5"]


def test_fichier_json_en_crlf_garde_ses_fins_de_ligne(tmp_path: Path) -> None:
    target = tmp_path / "doc.json"
    target.write_bytes(b'{\r\n  "a": 1,\r\n  "b": 2\r\n}\r\n')
    write_document(target, {"a": 1, "b": 5}, _json_fresh)
    assert target.read_bytes() == b'{\r\n  "a": 1,\r\n  "b": 5\r\n}\r\n'


@pytest.mark.parametrize("name", ["doc.yaml", "doc.json"])
def test_fichier_crlf_sans_saut_de_ligne_final(tmp_path: Path, name: str) -> None:
    target = tmp_path / name
    if name.endswith(".json"):
        target.write_bytes(b'{\r\n  "a": 1,\r\n  "b": 2\r\n}')
        write_document(target, {"a": 1, "b": 5}, _json_fresh)
        assert target.read_bytes() == b'{\r\n  "a": 1,\r\n  "b": 5\r\n}'
    else:
        target.write_bytes(b"a: 1\r\nb: 2")
        write_document(target, {"a": 1, "b": 5}, dump_yaml)
        assert target.read_bytes() == b"a: 1\r\nb: 5"


def test_fichier_qui_melange_crlf_et_lf_prend_la_fin_de_ligne_majoritaire(
    tmp_path: Path,
) -> None:
    """Règle : le fichier est réécrit avec la fin de ligne de la majorité de ses
    lignes ; à égalité, LF."""
    target = tmp_path / "doc.yaml"
    target.write_bytes(b"a: 1\r\nb: 2\r\nc: 3\nd: 4\r\n")
    write_document(target, {"a": 1, "b": 5, "c": 3, "d": 4}, dump_yaml)
    assert target.read_bytes() == b"a: 1\r\nb: 5\r\nc: 3\r\nd: 4\r\n"
    target.write_bytes(b"a: 1\nb: 2\nc: 3\r\nd: 4\n")
    write_document(target, {"a": 1, "b": 5, "c": 3, "d": 4}, dump_yaml)
    assert target.read_bytes() == b"a: 1\nb: 5\nc: 3\nd: 4\n"
    target.write_bytes(b"a: 1\r\nb: 2\n")
    write_document(target, {"a": 1, "b": 5}, dump_yaml)
    assert target.read_bytes() == b"a: 1\nb: 5\n"


@pytest.mark.parametrize("name", ["doc.yaml", "doc.json"])
@pytest.mark.parametrize("eol", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_fichier_non_modifie_pas_reecrit(tmp_path: Path, name: str, eol: bytes) -> None:
    target = tmp_path / name
    if name.endswith(".json"):
        before = b"{" + eol + b'  "a": 1' + eol + b"}" + eol
    else:
        before = b"# note" + eol + b"a: 1" + eol
    target.write_bytes(before)
    stamp = target.stat().st_mtime_ns
    write_document(target, {"a": 1}, dump_yaml if name.endswith(".yaml") else _json_fresh)
    assert target.read_bytes() == before
    assert target.stat().st_mtime_ns == stamp


def test_fichier_lf_inchange_a_l_octet_hors_de_la_ligne_modifiee(tmp_path: Path) -> None:
    target = tmp_path / "doc.yaml"
    target.write_bytes(b"# note\na: 1\nb: 2\n")
    write_document(target, {"a": 1, "b": 5}, dump_yaml)
    assert target.read_bytes() == b"# note\na: 1\nb: 5\n"


_NEW = {"b": 2, "a": 5, "liste": ["x", "y"]}


@pytest.mark.parametrize(
    "head",
    [
        "# en-tête du fichier\n---\n",
        "---\n",
        "# première\n# seconde\n---\n",
        "\n# après une ligne vide\n\n---  # marqueur commenté\n",
    ],
    ids=["commentaire", "premiere_ligne", "plusieurs_commentaires", "ligne_vide"],
)
@pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_marqueur_de_document_garde_la_mise_en_forme(head: str, eol: str) -> None:
    old = (head + "b: 2  # garde\na: 1\nliste: [x, y]\n").replace("\n", eol)
    out = update_yaml(old, _NEW, dump_yaml)
    assert out == old.replace(f"a: 1{eol}", f"a: 5{eol}")
    assert yaml.safe_load(out) == _NEW


def test_marqueur_de_fin_garde() -> None:
    old = "# en-tête\n---\nb: 2  # garde\na: 1\nliste: [x, y]\n...\n# fin\n"
    out = update_yaml(old, _NEW, dump_yaml)
    assert out == old.replace("a: 1\n", "a: 5\n")
    assert update_yaml(old, {"b": 2, "a": 1, "liste": ["x", "y"]}, dump_yaml) == old


def test_deux_documents_toujours_rendus_a_neuf() -> None:
    old = "# en-tête\n---\nb: 2  # garde\na: 1\n---\nz: 1\n"
    assert update_yaml(old, {"b": 2, "a": 5}, dump_yaml) == dump_yaml({"b": 2, "a": 5})
    old = "b: 2  # garde\na: 1\n...\n---\nz: 1\n"
    assert update_yaml(old, {"b": 2, "a": 5}, dump_yaml) == dump_yaml({"b": 2, "a": 5})


def test_marqueur_de_document_par_write_document_en_crlf(tmp_path: Path) -> None:
    target = tmp_path / "doc.yaml"
    target.write_bytes(b"# en-t\xc3\xaate\r\n---\r\nb: 2  # garde\r\na: 1\r\nliste: [x, y]\r\n")
    write_document(target, _NEW, dump_yaml)
    assert target.read_bytes() == (
        b"# en-t\xc3\xaate\r\n---\r\nb: 2  # garde\r\na: 5\r\nliste: [x, y]\r\n"
    )


# --- Ticket D18 : textes que les deux lecteurs YAML relisent autrement -------------

_BREAKS = ["\x85", "\u2028", "\u2029"]


@pytest.mark.parametrize("brk", _BREAKS, ids=["nel", "ls", "ps"])
@pytest.mark.parametrize(
    "text", ["ligne{}suite", "{}debut", "fin{}", "{}"], ids=["milieu", "debut", "fin", "seul"]
)
def test_saut_de_ligne_unicode_relu_a_l_identique(brk: str, text: str) -> None:
    value = text.format(brk)
    for new in ({"k": value}, {value: 1, "w": 1}, {"liste": ["a", value]}):
        for out in (
            update_yaml("k: a\nw: 1\nliste: [a]\n", new, dump_yaml),
            render("doc.yaml", None, new, dump_yaml),
            # Un rendu neuf qui n'est pas celui de l'application : la protection vient
            # de l'aller-retour lui-même.
            update_yaml("k: a\nw: 1\nliste: [a]\n", new, _fresh),
        ):
            assert yaml.safe_load(out) == new, out
            assert YAML(typ="safe").load(out) == new, out


@pytest.mark.parametrize("brk", _BREAKS, ids=["nel", "ls", "ps"])
def test_saut_de_ligne_unicode_dans_un_texte_deja_entre_guillemets_simples(brk: str) -> None:
    out = update_yaml("k: 'a'\nw: 1\n", {"k": f"a{brk}b", "w": 1}, dump_yaml)
    assert yaml.safe_load(out) == {"k": f"a{brk}b", "w": 1}


def test_texte_que_ruamel_lit_comme_un_nombre_s_enregistre() -> None:
    out = update_yaml("k: a\n", {"k": "-_"}, dump_yaml)
    assert yaml.safe_load(out) == {"k": "-_"}
    assert YAML(typ="safe").load(out) == {"k": "-_"}


def test_fichier_qui_porte_deja_un_tel_texte_reste_modifiable() -> None:
    out = update_yaml("sep: -_\nk: a\n", {"sep": "-_", "k": "b"}, dump_yaml)
    assert yaml.safe_load(out) == {"sep": "-_", "k": "b"}


def test_rendu_neuf_protege_un_texte_que_ruamel_lirait_autrement() -> None:
    assert dump_yaml({"sep": "-_"}) == "sep: '-_'\n"
    # Un texte ordinaire reste écrit sans guillemets.
    assert dump_yaml({"k": "valeur"}) == "k: valeur\n"


_AMBIGUOUS = "-+._0o18e:x"


@pytest.mark.parametrize("first", list(_AMBIGUOUS))
def test_tous_les_textes_courts_du_jeu_de_caracteres_ambigus(first: str) -> None:
    """Tous les textes de 1 à 4 caractères pris dans `_AMBIGUOUS`, groupés par leur
    premier caractère (le test se répartit entre les processus de pytest-xdist)."""
    failures = []
    for size in range(4):
        for chars in itertools.product(_AMBIGUOUS, repeat=size):
            value = first + "".join(chars)
            new = {"w": 1, "v": value}
            try:
                out = update_yaml("w: 1\n", new, dump_yaml)
            except Exception as error:  # le test relève toute exception
                failures.append((value, repr(error)))
                continue
            if yaml.safe_load(out) != new:
                failures.append((value, out))
    assert failures == []
