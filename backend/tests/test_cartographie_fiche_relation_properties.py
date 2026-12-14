"""Propriétés d'une relation écrites sur chaque ligne de la fiche, choisies sens par sens
(epic bc81f597 « Producteurs de contenu », ticket 6991e1d8).

Gael (11/12/2026) : « Dans les flux à gauche, je veux choisir les propriétés du flux que je
veux afficher dans la fiche. je veux les cocher » ; décisions : cochées d'office (on
enregistre les décochées), réglage sens par sens.

Jeu de test : le type flux porte trois propriétés ajoutées, « Protocole », « Fréquence » et
« Format » (lié au référentiel `formats`, qui a un label). « Portail » envoie un flux REST
quotidien en JSON à « CRM » et un flux sans propriété à « Isolé » ; il reçoit un flux SFTP
de « Annuaire ». Les deux sens portent des protocoles différents, pour qu'un réglage
appliqué au mauvais sens se voie."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.fiche_check import check_fiches, regenerate
from ossie_studio.cartographie.fiches import (
    TreeProperty,
    render_fiche,
    save_gabarit_settings,
    type_tree,
)
from ossie_studio.cartographie.gabarits import Case, Gabarit, Seen, parse_gabarits
from ossie_studio.cartographie.model import CartoObject
from ossie_studio.cartographie.space import Cartographie, read_cartographie, save_gabarits
from ossie_studio.mcp_surface import write_guide
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_cartographie_production import Branch
from tests.test_cartographie_production import _link as branch_link

APP = "cartographie/types/application.schema.yaml"
APP_EXTEND = "cartographie/types/application.extend.yaml"
FLUX = "cartographie/types/flux.schema.yaml"
FLUX_EXTEND = "cartographie/types/flux.extend.yaml"
F1 = "cartographie/objets/flux/f1.yaml"
OUT, IN = Case("flux", "sortantes"), Case("flux", "entrantes")
FLUX_SCHEMA = (
    "title: Flux\nx-archimate: Flow\nproperties:\n"
    "  protocole:\n    type: string\n    title: Protocole\n"
    "  frequence:\n    type: string\n    title: Fréquence\n"
    "  format:\n    type: string\n    title: Format\n"
)
FORMATS_MODEL: dict[str, Any] = {
    "title": "Formats",
    "type": "object",
    "x-key": ["code"],
    "x-label": "nom",
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "nom": {"type": "string"}},
}


def _obj(key: str, name: str, type_slug: str = "application", extra: str = "") -> str:
    return f"cle: {key}\ntype: {type_slug}\nnom: {name}\n{extra}"


def _flux(key: str, source: str, target: str, props: str = "") -> str:
    extra = f"source: application/{source}\ncible: application/{target}\n"
    return _obj(key, key, "flux", extra + (f"proprietes:\n{props}" if props else ""))


FILES: dict[str, str] = {
    APP: (
        "title: Application\nx-archimate: ApplicationComponent\n"
        "properties:\n  criticite:\n    type: string\n    title: Criticité\n"
    ),
    FLUX: FLUX_SCHEMA,
    # « contrat » coché (ticket 0318d40d) : la fiche écrit les contrats liés d'un flux.
    FLUX_EXTEND: (
        "liens_permis:\n- contrat\n"
        "referentiels:\n- referentiel: formats\n  proprietes:\n    format: code\n"
    ),
    "referentiels/formats/modele.schema.yaml": json.dumps(FORMATS_MODEL),
    "referentiels/formats/valeurs.json": json.dumps(
        [{"code": "JSON", "nom": "JSON (texte)"}, {"code": "CSV", "nom": "Valeurs séparées"}]
    ),
    "cartographie/objets/application/portail.yaml": _obj(
        "PORTAIL", "Portail", extra="proprietes:\n  criticite: haute\n"
    ),
    "cartographie/objets/application/crm.yaml": _obj("CRM", "CRM"),
    "cartographie/objets/application/annuaire.yaml": _obj("ANNUAIRE", "Annuaire"),
    "cartographie/objets/application/isole.yaml": _obj("ISOLE", "Isolé"),
    F1: _flux(
        "F1",
        "PORTAIL",
        "CRM",
        "  protocole: REST\n  frequence: quotidienne\n  format: JSON\n",
    ),
    "cartographie/objets/flux/f2.yaml": _flux("F2", "ANNUAIRE", "PORTAIL", "  protocole: SFTP\n"),
    # Une relation sans propriété renseignée (critère 6).
    "cartographie/objets/flux/f3.yaml": _flux("F3", "PORTAIL", "ISOLE", "  protocole: ''\n"),
}
GABARIT = "gabarits:\n- nom: application-llm\n"
UNCHECKED_OUT = (
    "gabarits:\n- nom: application-llm\n  proprietes_relation_decochees:\n"
    "  - relation: flux\n    sens: sortantes\n    proprietes:\n    - protocole\n"
)

CRM_LINE = "- [CRM](/cartographie/objets/application/CRM)"
ISOLE_LINE = "- [Isolé](/cartographie/objets/application/ISOLE)"
ANNUAIRE_LINE = "- [Annuaire](/cartographie/objets/application/ANNUAIRE)"


def _write(root: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _write(tmp_path, FILES)
    return tmp_path


def _link(obj: CartoObject) -> str:
    return f"/cartographie/objets/{obj.type}/{obj.key}"


def _fiche(space: Cartographie, gabarit: Gabarit, key: str = "PORTAIL") -> str:
    obj = space.objects[f"application/{key}"][1]
    return render_fiche(space, obj, gabarit, type_tree(space, "application"), _link)


def _section(text: str, title: str) -> str:
    """Le corps d'une section de la fiche (sans son titre)."""
    return text.split(f"## {title}\n\n", 1)[1].split("\n\n## ", 1)[0]


def _gabarit(**kwargs: Any) -> Gabarit:
    return Gabarit("application-llm", **kwargs)


# --- Critère 1 : l'arbre propose les propriétés de la relation, sous chaque case ----------


def test_l_arbre_propose_sous_chaque_case_les_proprietes_du_type_de_relation(root: Path) -> None:
    """Dans l'ordre du schéma : la propriété de base d'un flux (`contrats`), puis les
    propriétés ajoutées."""
    tree = type_tree(read_cartographie(root), "application")
    expected = (
        TreeProperty("contrats", "Contrats"),
        TreeProperty("protocole", "Protocole"),
        TreeProperty("frequence", "Fréquence"),
        TreeProperty("format", "Format"),
    )
    assert [(c.case, c.properties) for c in tree.cases] == [(OUT, expected), (IN, expected)]
    assert tree.payload()["relations"][0]["proprietes"] == [
        {"nom": "contrats", "libelle": "Contrats"},
        {"nom": "protocole", "libelle": "Protocole"},
        {"nom": "frequence", "libelle": "Fréquence"},
        {"nom": "format", "libelle": "Format"},
    ]
    # Cochées d'office : un gabarit neuf n'en décoche aucune.
    assert all(
        _gabarit().is_checked_relation_property(c.case, p.name)
        for c in tree.cases
        for p in c.properties
    )


# --- La fiche : propriétés renseignées sur la ligne, label du référentiel -------------------


def test_chaque_ligne_porte_les_proprietes_renseignees_de_sa_relation(root: Path) -> None:
    """Critères 6 et 7 : la ligne de CRM porte les trois propriétés dans l'ordre du schéma,
    le format par le label de sa valeur dans le référentiel ; la ligne d'Isolé (relation
    sans propriété renseignée) reste le lien seul."""
    text = _fiche(read_cartographie(root), _gabarit())
    assert _section(text, "Flux : transmet à") == (
        f"{CRM_LINE} — Protocole : REST ; Fréquence : quotidienne ; Format : JSON (texte)\n"
        f"{ISOLE_LINE}"
    )
    assert _section(text, "Flux : reçoit de") == f"{ANNUAIRE_LINE} — Protocole : SFTP\n"


def test_valeur_absente_du_referentiel_ecrite_telle_quelle(root: Path) -> None:
    """Critère 7, contre-épreuve : sans label (valeur hors du référentiel), la valeur."""
    _write(root, {F1: _flux("F1", "PORTAIL", "CRM", "  format: XML\n")})
    text = _fiche(read_cartographie(root), _gabarit())
    assert f"{CRM_LINE} — Format : XML\n" in text


def test_meme_entree_meme_fiche_a_l_octet_pres(root: Path) -> None:
    space = read_cartographie(root)
    assert _fiche(space, _gabarit()) == _fiche(read_cartographie(root), _gabarit())


# --- Critère 2 : décocher « Protocole » côté source seulement --------------------------------


def test_decocher_le_protocole_cote_source_seulement(root: Path) -> None:
    gabarit = _gabarit(unchecked_relation_properties=((OUT, ("protocole",)),))
    text = _fiche(read_cartographie(root), gabarit)
    sent = _section(text, "Flux : transmet à")
    assert "Protocole" not in sent
    assert f"{CRM_LINE} — Fréquence : quotidienne ; Format : JSON (texte)\n" in sent
    # L'autre sens l'écrit encore.
    assert _section(text, "Flux : reçoit de") == f"{ANNUAIRE_LINE} — Protocole : SFTP\n"


def test_tout_decocher_redonne_le_lien_seul(root: Path) -> None:
    gabarit = _gabarit(unchecked_relation_properties=((OUT, ("protocole", "frequence", "format")),))
    text = _fiche(read_cartographie(root), gabarit)
    assert _section(text, "Flux : transmet à") == f"{CRM_LINE}\n{ISOLE_LINE}"


def test_un_objet_relie_deux_fois_une_ligne_par_texte_distinct(root: Path) -> None:
    """Deux flux identiques vers CRM : une ligne, comme avant le ticket ; un troisième au
    protocole différent : une ligne de plus, pour ne perdre aucune valeur."""
    same = "  protocole: REST\n  frequence: quotidienne\n  format: JSON\n"
    _write(root, {"cartographie/objets/flux/f4.yaml": _flux("F4", "PORTAIL", "CRM", same)})
    sent = _section(_fiche(read_cartographie(root), _gabarit()), "Flux : transmet à")
    assert sent.count(CRM_LINE) == 1
    _write(
        root,
        {"cartographie/objets/flux/f5.yaml": _flux("F5", "PORTAIL", "CRM", "  protocole: SOAP\n")},
    )
    sent = _section(_fiche(read_cartographie(root), _gabarit()), "Flux : transmet à")
    assert sent.split("\n") == [
        f"{CRM_LINE} — Protocole : REST ; Fréquence : quotidienne ; Format : JSON (texte)",
        f"{CRM_LINE} — Protocole : SOAP",
        ISOLE_LINE,
    ]


# --- Critère 3 : le fichier d'extension ne retient que la décochée --------------------------


def test_le_fichier_ne_retient_que_la_propriete_decochee_de_la_case_source(root: Path) -> None:
    save_gabarit_settings(
        root, "application", [_gabarit(unchecked_relation_properties=((OUT, ("protocole",)),))]
    )
    (entry,) = yaml.safe_load((root / APP_EXTEND).read_text(encoding="utf-8"))["gabarits"]
    assert entry["proprietes_relation_decochees"] == [
        {"relation": "flux", "sens": "sortantes", "proprietes": ["protocole"]}
    ]
    assert set(entry) == {"nom", "proprietes_relation_decochees", "vus"}
    # `vus` range les propriétés de la relation de chaque case, telles qu'elles sont.
    every = ["contrats", "protocole", "frequence", "format"]
    assert entry["vus"]["proprietes_relation"] == [
        {"relation": "flux", "sens": "sortantes", "proprietes": every},
        {"relation": "flux", "sens": "entrantes", "proprietes": every},
    ]
    (read,) = read_cartographie(root).gabarits["application"]
    assert not read.is_checked_relation_property(OUT, "protocole")
    assert read.is_checked_relation_property(IN, "protocole")
    assert read.is_checked_relation_property(OUT, "frequence")


def test_decocher_une_propriete_de_relation_compte_comme_un_reglage(root: Path) -> None:
    """`vus` est rafraîchi quand seul ce réglage change : ce qui était signalé nouveau ne
    l'est plus après le réglage."""
    old = Seen(("criticite",), (OUT, IN))
    _write(root, {APP_EXTEND: yaml.safe_dump({"gabarits": [_gabarit(seen=old).payload()]})})
    save_gabarit_settings(
        root, "application", [_gabarit(unchecked_relation_properties=((IN, ("frequence",)),))]
    )
    (read,) = read_cartographie(root).gabarits["application"]
    assert read.seen is not None
    assert not read.seen.is_new_relation_property(OUT, "protocole")


# --- Critère 4 : une propriété ajoutée au type de relation -----------------------------------


def test_propriete_ajoutee_au_flux_cochee_nouvelle_et_ecrite(root: Path) -> None:
    save_gabarit_settings(root, "application", [_gabarit()])
    _write(
        root,
        {
            FLUX: FLUX_SCHEMA + "  volume:\n    type: string\n    title: Volume\n",
            F1: _flux("F1", "PORTAIL", "CRM", "  protocole: REST\n  volume: 3 Go\n"),
        },
    )
    space = read_cartographie(root)
    (read,) = space.gabarits["application"]
    assert read.seen is not None
    assert read.seen.is_new_relation_property(OUT, "volume")
    assert read.seen.is_new_relation_property(IN, "volume")
    assert not read.seen.is_new_relation_property(OUT, "protocole")
    assert read.is_checked_relation_property(OUT, "volume")
    assert f"{CRM_LINE} — Protocole : REST ; Volume : 3 Go\n" in _fiche(space, read)


def test_un_vus_d_avant_le_ticket_signale_toutes_les_proprietes_de_relation() -> None:
    """Un `vus` écrit avant le ticket n'a pas la liste : le gabarit n'a jamais montré ces
    propriétés, elles sont nouvelles (sans quoi la première propriété ajoutée à un flux qui
    n'en avait aucune ne serait jamais signalée)."""
    (item,) = parse_gabarits(
        {"gabarits": [{"nom": "a", "vus": {"proprietes": [], "relations": [OUT.payload()]}}]}
    )
    assert item.seen is not None and item.seen.relation_properties == ()
    assert item.seen.is_new_relation_property(OUT, "protocole")


# --- Critère 5 : une propriété décochée supprimée du type de relation ------------------------


def test_propriete_decochee_supprimee_lue_sans_erreur_puis_retiree(root: Path) -> None:
    _write(root, {APP_EXTEND: UNCHECKED_OUT})
    _write(
        root,
        {FLUX: FLUX_SCHEMA.replace("  protocole:\n    type: string\n    title: Protocole\n", "")},
    )
    space = read_cartographie(root)
    assert [p for p in space.problems if p.path == APP_EXTEND] == []
    (read,) = space.gabarits["application"]
    assert "Fréquence : quotidienne" in _fiche(space, read)
    save_gabarits(root, "application", space.gabarits["application"])
    assert (root / APP_EXTEND).read_text(encoding="utf-8") == GABARIT


# --- Lecture d'un fichier écrit à la main --------------------------------------------------


def test_forme_illisible_et_sens_inconnu_signales(root: Path) -> None:
    _write(
        root,
        {
            APP_EXTEND: "gabarits:\n- nom: a\n  proprietes_relation_decochees:\n"
            "  - relation: flux\n    sens: sortantes\n    proprietes: protocole\n"
        },
    )
    codes = [p.code for p in read_cartographie(root).problems if p.path == APP_EXTEND]
    assert codes == ["type_extend_unreadable"]
    _write(
        root,
        {
            APP_EXTEND: "gabarits:\n- nom: a\n  proprietes_relation_decochees:\n"
            "  - relation: flux\n    sens: aller\n    proprietes: [protocole]\n"
        },
    )
    space = read_cartographie(root)
    found = [(p.code, p.detail) for p in space.problems if p.path == APP_EXTEND]
    assert found == [("gabarit_direction_unknown", "a : flux/aller")]
    (read,) = space.gabarits["application"]
    assert read.unchecked_relation_properties == ()


# --- Critère 8 : publication, contrôle des fiches et « Tout régénérer » ----------------------

PORTAIL_FICHE = "cartographie/generated/application/portail.application-llm.gab.md"


def test_la_publication_et_le_controle_suivent_le_reglage(tmp_path: Path) -> None:
    branch = Branch(tmp_path, FILES)
    branch.publish({APP_EXTEND: GABARIT})
    assert "— Protocole : REST" in (branch.read(PORTAIL_FICHE) or "")
    # Le réglage changé : la publication recalcule la fiche du portail.
    out = branch.publish({APP_EXTEND: UNCHECKED_OUT})
    assert PORTAIL_FICHE in out.written
    text = branch.read(PORTAIL_FICHE) or ""
    assert "Protocole : REST" not in text and "Protocole : SFTP" in text
    assert check_fiches(branch.root, branch_link).payload()["total"]["differentes"] == 0
    # Le réglage changé sans production (fusion à la main) : le contrôle le voit, sur les
    # deux applications qui envoient un flux avec un protocole (Portail vers CRM, Annuaire
    # vers Portail).
    _write(branch.root, {APP_EXTEND: GABARIT})
    assert check_fiches(branch.root, branch_link).payload()["total"]["differentes"] == 2
    regenerate(branch.root, check_fiches(branch.root, branch_link).expected)
    assert "— Protocole : REST" in (branch.read(PORTAIL_FICHE) or "")
    # « Tout régénérer » suit lui aussi le réglage : décoché, le protocole sortant disparaît.
    _write(branch.root, {APP_EXTEND: UNCHECKED_OUT})
    check = check_fiches(branch.root, branch_link)
    assert check.payload()["total"]["differentes"] == 2
    regenerate(branch.root, check.expected)
    text = branch.read(PORTAIL_FICHE) or ""
    assert "Protocole : REST" not in text and "Protocole : SFTP" in text
    assert check_fiches(branch.root, branch_link).payload()["total"]["differentes"] == 0


def test_les_contrats_d_un_flux_ecrits_sur_la_ligne(root: Path) -> None:
    """Les contrats d'un flux (ticket 38b57b11), liés hors du fichier de l'objet depuis le
    ticket 0318d40d, restent une ligne de l'arbre du type de relation quand il permet les
    contrats : cochée d'office, rendue comme une liste d'objets l'est pour une propriété de
    l'objet. Ligne figée pour la montrer à Gael."""
    contracts = (
        "version: 1\ncontrats:\n- contrat: API-CLIENTS\n  operation: lireClient\n"
        "- contrat: FICHIERS-CRM\n  fichier: export-quotidien\n"
    )
    _write(
        root,
        {
            F1: _flux("F1", "PORTAIL", "CRM", "  protocole: REST\n"),
            "cartographie/liens/flux/f1.yaml": contracts,
        },
    )
    sent = _section(_fiche(read_cartographie(root), _gabarit()), "Flux : transmet à")
    assert sent.split("\n")[0] == (
        f"{CRM_LINE} — Contrats : contrat: API-CLIENTS, operation: lireClient, "
        "contrat: FICHIERS-CRM, fichier: export-quotidien ; Protocole : REST"
    )


def test_publier_une_propriete_ajoutee_au_flux_recalcule_les_fiches_qui_citent_des_flux(
    tmp_path: Path,
) -> None:
    branch = Branch(tmp_path, FILES)
    branch.publish({APP_EXTEND: GABARIT})
    out = branch.publish(
        {
            FLUX: FLUX_SCHEMA + "  volume:\n    type: string\n    title: Volume\n",
            F1: _flux("F1", "PORTAIL", "CRM", "  volume: 3 Go\n"),
        }
    )
    assert PORTAIL_FICHE in out.written
    assert "CRM?espace=essai) — Volume : 3 Go\n" in (branch.read(PORTAIL_FICHE) or "")


def test_un_schema_de_relation_change_sans_toucher_l_arbre_recalcule(tmp_path: Path) -> None:
    """Un schéma de flux changé sans que noms ni libellés bougent (ici une longueur
    maximale) : les fiches des types qui ont une case de flux sont recalculées (elles
    rendent les valeurs selon ce schéma), même si leur texte ne change pas."""
    branch = Branch(tmp_path, FILES)
    branch.publish({APP_EXTEND: GABARIT})
    changed = FLUX_SCHEMA.replace("title: Protocole\n", "title: Protocole\n    maxLength: 40\n")
    out = branch.publish({FLUX: changed})
    # Les quatre applications, et non les seules fiches des relations (le flux n'a pas de
    # gabarit).
    assert out.computed == 4


# --- API : enregistrement et aperçu ------------------------------------------------------


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, dict(FILES))
    return space


async def test_api_enregistre_relit_et_previsualise_le_reglage(api_space: ApiSpace) -> None:
    base = f"{api_space.base}/cartographie/types/application/gabarits"
    setting = [{"relation": "flux", "sens": "sortantes", "proprietes": ["protocole"]}]
    saved = await api_space.client.put(
        base,
        json={"gabarits": [{"nom": "application-llm", "proprietes_relation_decochees": setting}]},
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["gabarits"][0]["proprietes_relation_decochees"] == setting
    assert [p["nom"] for p in body["arbre"]["relations"][0]["proprietes"]] == [
        "contrats",
        "protocole",
        "frequence",
        "format",
    ]
    listed = (await api_space.client.get(base)).json()
    assert listed["gabarits"] == body["gabarits"]
    preview = await api_space.client.post(
        f"{base}/apercu", json={"objet": "PORTAIL", "nom": "application-llm"}
    )
    assert preview.status_code == 200, preview.text
    fiche = preview.json()["fiche"]
    assert "Protocole : REST" not in fiche and "Protocole : SFTP" in fiche
    # L'aperçu suit le réglage en cours de saisie, sans rien enregistrer.
    draft = await api_space.client.post(
        f"{base}/apercu",
        json={
            "objet": "PORTAIL",
            "nom": "application-llm",
            "reglage": {
                "proprietes_relation_decochees": [
                    {"relation": "flux", "sens": "entrantes", "proprietes": ["protocole"]}
                ]
            },
        },
    )
    assert draft.status_code == 200, draft.text
    text = draft.json()["fiche"]
    assert "Protocole : REST" in text and "Protocole : SFTP" not in text
    refused = await api_space.client.post(
        f"{base}/apercu",
        json={
            "objet": "PORTAIL",
            "nom": "application-llm",
            "reglage": {
                "proprietes_relation_decochees": [
                    {"relation": "flux", "sens": "aller", "proprietes": ["protocole"]}
                ]
            },
        },
    )
    assert refused.json()["error"] == "carto_gabarit_direction_unknown", refused.text


# --- Agent : le standard décrit le réglage --------------------------------------------------


def test_le_standard_de_l_agent_decrit_le_reglage() -> None:
    markdown = write_guide.standards()["carto-fiche"]["markdown"]
    assert "proprietes_relation_decochees" in markdown
    assert "vus.proprietes_relation" in markdown
    assert "— Protocole : REST" in markdown
