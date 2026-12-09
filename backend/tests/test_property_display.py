"""Affichage personnalisé par valeur, pour toute propriété à valeurs connues (ticket
docflow 1341837e, epic « Property grid - Badges colorés par valeur ») : réglage dans
`proprietes.<propriété>.affichage` du fichier d'extension du schéma, mêmes règles pour
un type de la cartographie et pour le modèle d'un référentiel ; l'ancienne section
`affichage` d'un type de carto (ticket 65cacaec) reste lue et y est reprise sans perte."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.display import ensure_icons
from ossie_studio.cartographie.model import parse_type, type_path
from ossie_studio.cartographie.space import read_cartographie, save_type
from ossie_studio.errors import ApiError
from ossie_studio.property_display import (
    check_one,
    used_icons,
    with_legacy,
    without_stale_display,
)
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import (
    model_path,
    model_settings_after,
    read_icons,
    read_model_settings,
    values_path,
    write_model_settings,
)
from ossie_studio.referentiels.values import dump_values
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

ICONS = {
    "alerte": {"label": "Alerte", "svg": "M1 1h2v2H1z"},
    "valide": {"label": "OK", "svg": "M2 2"},
}
STATUT = {"type": "string", "enum": ["actif", "obsolete", "en_projet"]}
RED = {"obsolete": {"icone": "alerte", "couleur": "#c62828"}}


def _code(schema: dict[str, Any], display: Any, linked: bool = False) -> str:
    with pytest.raises(ApiError) as exc:
        check_one("statut", schema, linked, display, ICONS)
    return exc.value.code


def test_regles() -> None:
    """Valeurs de l'énumération, couleurs, icônes connues, rendu ; refus nommés."""
    check_one("statut", STATUT, False, {"valeurs": RED}, ICONS)
    assert _code(STATUT, {"valeurs": {"perime": RED["obsolete"]}}) == "property_display_value"
    bad_color = {"obsolete": {"icone": "alerte", "couleur": "rouge"}}
    assert _code(STATUT, {"valeurs": bad_color}) == "property_display_color"
    # Ticket 3535728a : `$` admettait un saut de ligne final.
    newline = {"obsolete": {"icone": "alerte", "couleur": "#c62828\n"}}
    assert _code(STATUT, {"valeurs": newline}) == "property_display_color"
    assert _code(STATUT, {"valeurs": {"obsolete": {"icone": "?", "couleur": "#c62828"}}}) == (
        "property_display_icon"
    )
    # Sans icône : refusé en « icône + texte », permis en badge.
    plain = {"obsolete": {"couleur": "#c62828"}}
    assert _code(STATUT, {"valeurs": plain}) == "property_display_icon"
    check_one("statut", STATUT, False, {"rendu": "badge", "valeurs": plain}, ICONS)
    check_one("statut", STATUT, False, {"rendu": "icone_badge", "valeurs": RED}, ICONS)
    check_one("statut", STATUT, False, {"rendu": "icone_badge", "valeurs": plain}, ICONS)
    assert _code(STATUT, {"rendu": "arc", "valeurs": {}}) == "property_display_rendering"
    # Texte sans énumération ni référentiel : pas d'affichage ; lié : toute valeur.
    assert _code({"type": "string"}, {"valeurs": RED}) == "property_display_unsupported"
    check_one("statut", {"type": "string"}, True, {"valeurs": {"FR": RED["obsolete"]}}, ICONS)
    # Liste à valeurs énumérées, booléen.
    tags = {"type": "array", "items": {"type": "string", "enum": ["obsolete", "neuf"]}}
    check_one("statut", tags, False, {"valeurs": RED}, ICONS)
    flag = {"type": "boolean"}
    exposed = {"true": {"libelle": "Exposé", "couleur": "#2e7d32"}, "false": {"masquer": True}}
    check_one("statut", flag, False, {"rendu": "badge", "valeurs": exposed}, ICONS)
    assert _code(flag, {"rendu": "badge", "valeurs": {"oui": exposed["true"]}}) == (
        "property_display_value"
    )
    empty_label = {"true": {"libelle": " ", "couleur": "#2e7d32"}}
    assert _code(flag, {"rendu": "badge", "valeurs": empty_label}) == "property_display_label"


def test_booleen_en_badge() -> None:
    """Ticket 586cb202 : `true` / `false`, un libellé par valeur, « Ne rien afficher »
    (`masquer`, sans couleur)."""
    flag = {"type": "boolean"}
    rules = {"true": {"libelle": "Exposé", "couleur": "#2e7d32"}, "false": {"masquer": True}}
    check_one("expose", flag, False, {"rendu": "badge", "valeurs": rules}, ICONS)
    no_color = {"true": {"libelle": "Exposé"}}
    assert _code(flag, {"rendu": "badge", "valeurs": no_color}) == "property_display_color"
    bad_hide = {"false": {"masquer": "oui"}}
    assert _code(flag, {"rendu": "badge", "valeurs": bad_hide}) == "property_display_invalid"


def test_masque_de_bits() -> None:
    integer = {"type": "integer"}
    bits = [{"bit": 0, "libelle": "Lecture", "couleur": "#1565c0"}]
    check_one("droits", integer, False, {"mode": "bits", "rendu": "badge", "bits": bits}, ICONS)
    bit32 = [{"bit": 32, "libelle": "x", "couleur": "#1565c0"}]
    assert _code(integer, {"mode": "bits", "rendu": "badge", "bits": bit32}) == (
        "property_display_bit"
    )
    assert _code(integer, {"mode": "bits", "rendu": "badge", "bits": bits * 2}) == (
        "property_display_bit_duplicate"
    )
    assert _code(STATUT, {"mode": "bits", "bits": bits}) == "property_display_unsupported"


def test_suivi_du_schema() -> None:
    """Critère 4 : une valeur retirée de l'énumération perd sa règle ; l'énumération
    retirée emporte l'affichage ; une règle déjà refusable reste (pour être refusée)."""
    settings = {"statut": {"affichage": {"valeurs": {**RED, "en_projet": RED["obsolete"]}}}}
    fewer = {"statut": {"type": "string", "enum": ["actif", "obsolete"]}}
    kept = without_stale_display(settings, {"statut": STATUT}, fewer)
    assert kept == {"statut": {"affichage": {"valeurs": RED}}}
    assert without_stale_display(settings, {"statut": STATUT}, {"statut": {"type": "string"}}) == {}
    plain = {"statut": {"type": "string"}}
    assert without_stale_display(settings, plain, plain) == settings


def test_ancienne_section_et_icones_employees() -> None:
    class Rule:
        def __init__(self, prop: str, value: str, icon: str, color: str) -> None:
            self.property, self.value, self.icon, self.color = prop, value, icon, color

    merged = with_legacy({"pays": {"categorie": "x"}}, [Rule("pays", "FR", "valide", "#00aa00")])
    assert merged == {
        "pays": {
            "categorie": "x",
            "affichage": {"valeurs": {"FR": {"icone": "valide", "couleur": "#00aa00"}}},
        }
    }
    assert used_icons(merged, ICONS) == {"valide": ICONS["valide"]}


# --- Type de la cartographie ---------------------------------------------------------------

APP = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    "properties:\n  statut:\n    type: string\n    enum: [actif, obsolete, en_projet]\n"
    "  pays:\n    type: string\n"
)
LEGACY = (
    "referentiels:\n- referentiel: pays\n  proprietes:\n    pays: code\n"
    "affichage:\n  pays:\n    FR:\n      icone: valide\n      couleur: '#00aa00'\n"
)
PAYS: dict[str, Any] = {
    "title": "Pays",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {"code": {"type": "string"}},
}
FILES = {
    type_path("app"): APP,
    "cartographie/types/app.extend.yaml": LEGACY,
    model_path("pays"): dump_model(PAYS),
    values_path("pays"): dump_values(PAYS, [{"code": "FR"}]),
}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for path, text in FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    ensure_icons(tmp_path)
    return tmp_path


def test_type_enum_et_reprise_de_l_ancienne_section(root: Path) -> None:
    """Critères 1, 4 et 6 : règle d'une valeur de l'énumération enregistrée avec le type ;
    l'ancienne section reste lue, puis reprise sans perte."""
    space = read_cartographie(root)
    effective = space.effective_settings("app")
    assert effective["pays"]["affichage"] == {
        "valeurs": {"FR": {"icone": "valide", "couleur": "#00aa00"}}
    }
    assert set(space.display_icons("app")) == {"valide"}
    settings = {**effective, "statut": {"affichage": {"valeurs": RED}}}
    save_type(root, parse_type("app", APP), create=False, settings=settings)
    space = read_cartographie(root)
    assert space.display.get("app", []) == []
    assert space.settings["app"] == {
        "pays": {"affichage": {"valeurs": {"FR": {"icone": "valide", "couleur": "#00aa00"}}}},
        "statut": {"affichage": {"valeurs": RED}},
    }
    # Valeur retirée de l'énumération : sa règle part avec elle.
    fewer = APP.replace("[actif, obsolete, en_projet]", "[actif, en_projet]")
    save_type(root, parse_type("app", fewer), create=False)
    assert "statut" not in read_cartographie(root).settings["app"]


def test_type_refus(root: Path) -> None:
    """Critère 5 : une règle pour une valeur hors de l'énumération est refusée."""
    with pytest.raises(ApiError) as exc:
        save_type(
            root,
            parse_type("app", APP),
            create=False,
            settings={"statut": {"affichage": {"valeurs": {"perime": RED["obsolete"]}}}},
        )
    assert exc.value.code == "property_display_value"


# --- Modèle d'un référentiel ---------------------------------------------------------------

APPS: dict[str, Any] = {
    "title": "Applications",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "statut": STATUT},
}


def test_referentiel_meme_regle(root: Path) -> None:
    """Critère 2 : même réglage sur une propriété `enum` d'un modèle de référentiel."""
    for path, text in {
        model_path("apps"): dump_model(APPS),
        values_path("apps"): dump_values(APPS, [{"code": "a", "statut": "obsolete"}]),
    }.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    sent = {"statut": {"affichage": {"valeurs": RED}}}
    write_model_settings(root, "apps", model_settings_after(root, "apps", APPS, APPS, sent))
    assert read_model_settings(root, "apps") == sent
    assert read_icons(root) is not None
    with pytest.raises(ApiError) as exc:
        bad = {"statut": {"affichage": {"valeurs": {"perime": RED["obsolete"]}}}}
        model_settings_after(root, "apps", APPS, APPS, bad)
    assert exc.value.code == "property_display_value"


# --- Par l'API ----------------------------------------------------------------------------


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            **FILES,
            "cartographie/objets/app/a1.yaml": (
                "cle: A1\ntype: app\nnom: Boutique\nproprietes:\n  statut: obsolete\n"
            ),
            model_path("apps"): dump_model(APPS),
            values_path("apps"): dump_values(APPS, [{"code": "a", "statut": "obsolete"}]),
        },
    )
    return space


async def test_par_l_api(api_space: ApiSpace) -> None:
    client, base = api_space.client, api_space.base
    assert (await client.post(f"{base}/cartographie/icones")).status_code == 200
    detail = (await client.get(f"{base}/cartographie/types/app")).json()
    assert "affichage" in detail["proprietes"]["pays"]
    saved = await client.put(
        f"{base}/cartographie/types/app",
        json={
            "schema": detail["document"],
            "proprietes": {**detail["proprietes"], "statut": {"affichage": {"valeurs": RED}}},
        },
    )
    assert saved.status_code == 200, saved.text
    obj = (await client.get(f"{base}/cartographie/objets/app/A1")).json()
    assert obj["proprietes"]["statut"] == {"affichage": {"valeurs": RED}}
    assert set(obj["icones"]) == {"alerte", "valide"}
    refused = await client.put(
        f"{base}/cartographie/types/app",
        json={
            "schema": detail["document"],
            "proprietes": {"statut": {"affichage": {"valeurs": {"perime": RED["obsolete"]}}}},
        },
    )
    assert refused.status_code == 400
    assert refused.json()["error"] == "property_display_value"

    model = await client.put(
        f"{base}/referentiels/apps/modele",
        json={"model": APPS, "proprietes": {"statut": {"affichage": {"valeurs": RED}}}},
    )
    assert model.status_code == 200, model.text
    ref = (await client.get(f"{base}/referentiels/apps")).json()
    assert ref["proprietes"] == {"statut": {"affichage": {"valeurs": RED}}}
    assert set(ref["icones"]) == {"alerte"}
    icons = (await client.get(f"{base}/referentiels/apps/affichage")).json()["icons"]
    assert {"alerte", "valide"} <= {i["code"] for i in icons}
