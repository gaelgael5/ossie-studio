"""Tags gouvernés d'un modèle ArchiMate et d'une séquence (epic 6f1f8d13, ticket ee5256c9) :
posés depuis le vocabulaire de la Gouvernance, rangés dans le fichier (clé `tags` du modèle,
de l'annexe), signalés s'ils quittent le vocabulaire, gardés par toute écriture qui ne les
donne pas (dessin enregistré, agent), écrits par l'agent qui les donne, jamais transmis au
composant urban-archimate. Sans base : les fichiers d'une vue temporaire.

Une boutique en ligne : une vue applicative, un passage de commande."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from ossie_studio.api.cartographie import api_error
from ossie_studio.cartographie.diagram import (
    contract_schema,
    diagram_path,
    hydrate,
    parse_diagram,
    read_diagram,
    save_drawing,
)
from ossie_studio.cartographie.diagram_tags import (
    file_model_tags,
    file_save_model_tags,
    file_save_sequence_tags,
    file_sequence_tags,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.sequence import annex_path, save_sequence, sequence_path
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.mcp_surface.document_type_base import Location
from ossie_studio.mcp_surface.document_type_stores import CartoModelStore, SequenceStore
from tests.test_cartographie_diagram import SLUG
from tests.test_cartographie_diagram import root as diagram_root  # noqa: F401
from tests.test_cartographie_sequence import ANNEX, CONTRACT
from tests.test_cartographie_sequence import root as sequence_root  # noqa: F401

KEY = "SEQ-COMMANDE"
_VOCABULARY = {
    "governance/tags/finance.yaml": "id: finance\n",
    "governance/tags/catalogue.yaml": "id: catalogue\n",
}


def _vocabulary(root: Path, files: dict[str, str] = _VOCABULARY) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def _model(root: Path) -> dict[str, Any]:
    return yaml.safe_load((root / diagram_path(SLUG)).read_text(encoding="utf-8"))


def _rendered(root: Path) -> dict[str, Any]:
    """Ce que rend `save()` du composant après l'ouverture : le modèle sans les `data`."""
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    skipped = ("types", "regles", "graphique", "documents")
    modele = {k: v for k, v in hydrated.items() if k not in skipped}
    modele["regles"] = hydrated["regles"]["chemin"]
    modele["graphique"] = hydrated["graphique"]["chemin"]
    modele["documents"] = [d["chemin"] for d in hydrated["documents"]]
    return modele


# --- Modèle ArchiMate ---------------------------------------------------------------------


def test_poser_un_tag_sur_le_modele(diagram_root: Path) -> None:  # noqa: F811
    root = diagram_root
    _vocabulary(root)
    before = parse_diagram((root / diagram_path(SLUG)).read_text(encoding="utf-8"))
    assert file_model_tags(root, SLUG) == {"tags": [], "vocabulary": ["catalogue", "finance"]}
    saved = file_save_model_tags(root, SLUG, [" Finance ", "finance"])
    assert saved["tags"] == [{"tag": "finance", "known": True}]
    text = (root / diagram_path(SLUG)).read_text(encoding="utf-8")
    # Un fichier existant : la clé s'ajoute à sa fin, le reste du modèle est le même.
    assert text.endswith("\ntags:\n  - finance\n")
    assert _model(root)["tags"] == ["finance"]
    assert parse_diagram(text) == replace(before, tags=("finance",))


def test_tag_inconnu_refuse_rien_n_est_ecrit(diagram_root: Path) -> None:  # noqa: F811
    root = diagram_root
    _vocabulary(root)
    before = (root / diagram_path(SLUG)).read_bytes()
    with pytest.raises(CartographieError) as refused:
        file_save_model_tags(root, SLUG, ["inconnu"])
    assert (refused.value.code, refused.value.detail) == ("diagram_tag_unknown", {"tag": "inconnu"})
    error = api_error(refused.value)
    assert (error.code, error.status_code) == ("carto_diagram_tag_unknown", 400)
    with pytest.raises(CartographieError) as invalid:
        file_save_model_tags(root, SLUG, ["pas un tag"])
    assert invalid.value.code == "diagram_tag_invalid"
    assert (root / diagram_path(SLUG)).read_bytes() == before


def test_tag_sorti_du_vocabulaire_signale_et_garde(diagram_root: Path) -> None:  # noqa: F811
    root = diagram_root
    _vocabulary(root)
    file_save_model_tags(root, SLUG, ["finance", "catalogue"])
    (root / "governance/tags/catalogue.yaml").unlink()
    assert file_model_tags(root, SLUG)["tags"] == [
        {"tag": "finance", "known": True},
        {"tag": "catalogue", "known": False},
    ]
    # Retirer un autre tag reste possible : la liste renvoyée contient le tag sorti.
    kept = file_save_model_tags(root, SLUG, ["catalogue"])
    assert kept["tags"] == [{"tag": "catalogue", "known": False}]
    # Mais un tag sorti du vocabulaire ne se pose pas de nouveau une fois retiré.
    file_save_model_tags(root, SLUG, [])
    with pytest.raises(CartographieError):
        file_save_model_tags(root, SLUG, ["catalogue"])


def test_enregistrer_le_dessin_garde_les_tags(diagram_root: Path) -> None:  # noqa: F811
    root = diagram_root
    _vocabulary(root)
    file_save_model_tags(root, SLUG, ["finance"])
    modele = _rendered(root)
    # Le composant ne reçoit jamais la clé, et son contrat reste respecté.
    assert "tags" not in modele
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    assert [e.message for e in Draft202012Validator(contract_schema()).iter_errors(hydrated)] == []
    save_drawing(root, SLUG, {**modele, "nom": "Boutique renommée"}, {"vues": {}}, [])
    assert (_model(root)["nom"], _model(root)["tags"]) == ("Boutique renommée", ["finance"])


def test_retirer_tous_les_tags_retire_la_cle(diagram_root: Path) -> None:  # noqa: F811
    root = diagram_root
    _vocabulary(root)
    file_save_model_tags(root, SLUG, ["finance"])
    assert file_save_model_tags(root, SLUG, [])["tags"] == []
    assert "tags" not in _model(root)


def test_modele_sans_tags_s_enregistre_sans_changement(diagram_root: Path) -> None:  # noqa: F811
    root = diagram_root
    before = (root / diagram_path(SLUG)).read_bytes()
    graphic = read_diagram(root, SLUG).graphic.document()
    save_drawing(root, SLUG, _rendered(root), graphic, [])
    assert (root / diagram_path(SLUG)).read_bytes() == before


def _mcp_model(root: Path, data: dict[str, Any]) -> None:
    location = Location("carto_modele", {"slug": SLUG}, diagram_path(SLUG))
    CartoModelStore().write(root, location, data, create=False)


def test_agent_qui_ne_donne_pas_les_tags_les_garde(diagram_root: Path) -> None:  # noqa: F811
    root = diagram_root
    _vocabulary(root)
    file_save_model_tags(root, SLUG, ["finance"])
    data = {k: v for k, v in _model(root).items() if k != "tags"}
    _mcp_model(root, {**data, "nom": "Par l'agent"})
    assert (_model(root)["nom"], _model(root)["tags"]) == ("Par l'agent", ["finance"])


def test_agent_ecrit_les_tags_avec_les_regles_de_l_ecran(diagram_root: Path) -> None:  # noqa: F811
    root = diagram_root
    _vocabulary(root)
    _mcp_model(root, {**_model(root), "tags": ["Catalogue"]})
    assert _model(root)["tags"] == ["catalogue"]
    before = (root / diagram_path(SLUG)).read_bytes()
    with pytest.raises(CartographieError) as refused:
        _mcp_model(root, {**_model(root), "tags": ["catalogue", "inconnu"]})
    assert refused.value.code == "diagram_tag_unknown"
    assert (root / diagram_path(SLUG)).read_bytes() == before
    _mcp_model(root, {**_model(root), "tags": []})
    assert "tags" not in _model(root)


def test_modele_introuvable(diagram_root: Path) -> None:  # noqa: F811
    for slug in ("absent", "../x"):
        with pytest.raises(CartographieError) as missing:
            file_model_tags(diagram_root, slug)
        assert (missing.value.code, missing.value.status) == ("model_not_found", 404)


# --- Séquence -----------------------------------------------------------------------------


def _put_sequence(root: Path, annex: str | None = ANNEX) -> None:
    (root / sequence_path(KEY)).parent.mkdir(parents=True, exist_ok=True)
    (root / sequence_path(KEY)).write_text(CONTRACT, encoding="utf-8")
    if annex is not None:
        (root / annex_path(KEY)).write_text(annex, encoding="utf-8")


def _annex(root: Path) -> dict[str, Any]:
    return yaml.safe_load((root / annex_path(KEY)).read_text(encoding="utf-8"))


def test_poser_un_tag_sur_la_sequence(sequence_root: Path) -> None:  # noqa: F811
    root = sequence_root
    _vocabulary(root)
    _put_sequence(root)
    mermaid = (root / sequence_path(KEY)).read_bytes()
    saved = file_save_sequence_tags(root, KEY, ["finance"])
    assert saved["tags"] == [{"tag": "finance", "known": True}]
    text = (root / annex_path(KEY)).read_text(encoding="utf-8")
    # La clé s'ajoute à la fin d'une annexe existante, son commentaire gardé.
    assert text.endswith("\ntags:\n- finance\n")
    assert "# Le site, côté client" in text
    assert (root / sequence_path(KEY)).read_bytes() == mermaid
    assert file_sequence_tags(root, KEY)["tags"] == [{"tag": "finance", "known": True}]
    with pytest.raises(CartographieError) as refused:
        file_save_sequence_tags(root, KEY, ["inconnu"])
    assert refused.value.code == "diagram_tag_unknown"
    assert file_save_sequence_tags(root, KEY, [])["tags"] == []
    assert "tags" not in _annex(root)


def test_enregistrer_la_sequence_garde_les_tags(sequence_root: Path) -> None:  # noqa: F811
    root = sequence_root
    _vocabulary(root)
    _put_sequence(root)
    file_save_sequence_tags(root, KEY, ["finance"])
    # Ce que rend l'éditeur : une annexe sans la clé `tags`.
    rendered = {k: v for k, v in _annex(root).items() if k != "tags"}
    save_sequence(root, KEY, CONTRACT, {**rendered, "nom": "Commande"}, create=False)
    assert (_annex(root)["nom"], _annex(root)["tags"]) == ("Commande", ["finance"])


def test_sequence_sans_tags_s_enregistre_sans_changement(sequence_root: Path) -> None:  # noqa: F811
    root = sequence_root
    _put_sequence(root)
    before = (root / annex_path(KEY)).read_bytes()
    save_sequence(root, KEY, CONTRACT, yaml.safe_load(ANNEX), create=False)
    assert (root / annex_path(KEY)).read_bytes() == before


def test_sequence_sans_annexe(sequence_root: Path) -> None:  # noqa: F811
    root = sequence_root
    _vocabulary(root)
    _put_sequence(root, annex=None)
    assert file_sequence_tags(root, KEY)["tags"] == []
    file_save_sequence_tags(root, KEY, ["catalogue"])
    assert _annex(root) == {"tags": ["catalogue"]}


def _mcp_sequence(root: Path, extend: dict[str, Any] | None) -> None:
    location = Location("sequence", {"key": KEY}, sequence_path(KEY))
    SequenceStore().write(root, location, {"mermaid": CONTRACT, "extend": extend}, create=False)


def test_agent_et_tags_de_la_sequence(sequence_root: Path) -> None:  # noqa: F811
    root = sequence_root
    _vocabulary(root)
    _put_sequence(root)
    file_save_sequence_tags(root, KEY, ["finance"])
    without = {k: v for k, v in _annex(root).items() if k != "tags"}
    _mcp_sequence(root, without)
    assert _annex(root)["tags"] == ["finance"]
    _mcp_sequence(root, {**without, "tags": ["Catalogue"]})
    assert _annex(root)["tags"] == ["catalogue"]
    with pytest.raises(CartographieError) as refused:
        _mcp_sequence(root, {**without, "tags": ["inconnu"]})
    assert refused.value.code == "diagram_tag_unknown"
    assert _annex(root)["tags"] == ["catalogue"]


def test_sequence_introuvable(sequence_root: Path) -> None:  # noqa: F811
    with pytest.raises(CartographieError) as missing:
        file_save_sequence_tags(sequence_root, "SEQ-ABSENTE", [])
    assert (missing.value.code, missing.value.status) == ("sequence_not_found", 404)


# --- Ticket D1 (epic 0dcc66bc) : un modèle illisible, refus nommé et jamais 500 ---------------

_UNREADABLE_MODELS = {
    "yaml faux": b"nom: [oups\n",
    "liste": b"- a\n- b\n",
    "non utf-8": b"nom: caf\xe9\n",
    "vide": b"",
    "caractere nul": b"\x00",
}


@pytest.mark.parametrize("content", _UNREADABLE_MODELS.values(), ids=_UNREADABLE_MODELS.keys())
def test_tags_d_un_modele_illisible_refus_nomme(diagram_root: Path, content: bytes) -> None:  # noqa: F811
    root = diagram_root
    _vocabulary(root)
    (root / diagram_path(SLUG)).write_bytes(content)
    for read in (
        lambda: file_model_tags(root, SLUG),
        lambda: file_save_model_tags(root, SLUG, ["finance"]),
    ):
        with pytest.raises(CartographieError) as refused:
            read()
        assert refused.value.code == "model_unreadable"
        error = api_error(refused.value)  # un code déclaré : `ApiError` ne lève pas
        assert (error.code, error.status_code) == ("carto_model_unreadable", 400)
    # Rien n'est écrit sur un modèle qu'on ne sait pas lire.
    assert (root / diagram_path(SLUG)).read_bytes() == content


def test_tags_d_un_modele_de_forme_invalide_refus_nomme(diagram_root: Path) -> None:  # noqa: F811
    root = diagram_root
    _vocabulary(root)
    (root / diagram_path(SLUG)).write_bytes(b"nom: 3\nvues: oups\n")
    with pytest.raises(CartographieError) as refused:
        file_save_model_tags(root, SLUG, ["finance"])
    assert api_error(refused.value).code == "carto_model_invalid"
    assert (root / diagram_path(SLUG)).read_bytes() == b"nom: 3\nvues: oups\n"
