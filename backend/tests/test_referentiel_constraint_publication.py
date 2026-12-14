"""Cohérence des contraintes entre référentiels à la publication (ticket 6ee89aff, epic
80ce1589), sur la contrainte `x-referentiel` du ticket f3363062.

Gael (11/12/2026) : « ca necessite d'avoir les controles qui vont bien pour la publication
et valider que tout est cohérent. » Ses décisions : une valeur absente du référentiel visé
bloque la publication ; supprimer une valeur encore utilisée passe et ce qui l'utilise est
signalé, « par contre la publication ne passe pas à cause des incohérences » ; supprimer un
référentiel visé par un autre est refusé tant que la contrainte existe.

Jeux d'essai discriminants : la valeur absente n'est pas au premier rang (C01 >
Subscriptions[1]), le client qui utilise « Premium » n'est pas celui qui porte l'autre
contrat, et un référentiel qui se vise lui-même (Équipes > parent) est cohérent."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.doc_index import rules as rules_module
from ossie_studio.doc_index.rules import ReferentielRule
from ossie_studio.referentiels import constraints as constraints_module
from ossie_studio.referentiels.constraint_publication import referentiels_targeting
from ossie_studio.referentiels.model import SEPARATOR
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space, set_credential

S = SEPARATOR
ABSENT = "value_referentiel_absent"

PRESTATIONS: dict[str, Any] = {
    "title": "Prestations",
    "type": "object",
    "x-key": ["code"],
    "x-label": "label",
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "label": {"type": "string"}},
}
PRESTATIONS_VALUES = [
    {"code": "Base", "label": "Illimité"},
    {"code": "Club", "label": "Essai"},
    {"code": "Mini", "label": "Standard"},
    {"code": "Premium", "label": "Premium"},
]
WITHOUT_PREMIUM = [v for v in PRESTATIONS_VALUES if v["code"] != "Premium"]


def _clients(target: str = "prestations") -> dict[str, Any]:
    return {
        "title": "Clients",
        "type": "object",
        "x-key": ["code"],
        "required": ["code"],
        "properties": {
            "code": {"type": "string"},
            "Subscriptions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "Numero": {"type": "string"},
                        "Plan": {"type": "string", "x-referentiel": target},
                    },
                },
            },
        },
    }


CLIENTS = _clients()
# Cohérent : chaque Plan est une prestation ; « Premium » n'est utilisé que par C02.
CLIENTS_VALUES = [
    {
        "code": "C01",
        "Subscriptions": [{"Numero": "A", "Plan": "Base"}, {"Numero": "B", "Plan": "Club"}],
    },
    {"code": "C02", "Subscriptions": [{"Numero": "X", "Plan": "Premium"}]},
]
# Modifié à la main (critère 1) : « Flex » au rang 1 de C01.
WITH_FLEX = copy.deepcopy(CLIENTS_VALUES)
WITH_FLEX[0]["Subscriptions"][1]["Plan"] = "Flex"
EQUIPES: dict[str, Any] = {
    "title": "Équipes",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {
        "code": {"type": "string"},
        "parent": {"type": "string", "x-referentiel": "equipes"},
    },
}
EQUIPES_VALUES = [{"code": "DIR"}, {"code": "DEV", "parent": "DIR"}]
SUCCURSALES: dict[str, Any] = {
    "title": "Succursales",
    "type": "object",
    "x-key": ["pays", "succursale"],
    "required": ["pays", "succursale"],
    "properties": {"pays": {"type": "string"}, "succursale": {"type": "string"}},
}

PRESTATIONS_VALUES_PATH = "referentiels/prestations/valeurs.json"
CLIENTS_MODEL_PATH = "referentiels/clients/modele.schema.yaml"
CLIENTS_VALUES_PATH = "referentiels/clients/valeurs.json"


def _files(
    clients: list[Any] = CLIENTS_VALUES,
    prestations: list[Any] = PRESTATIONS_VALUES,
    clients_model: dict[str, Any] = CLIENTS,
) -> dict[str, str | None]:
    """Les fichiers de l'espace, tels qu'un dépôt Git les porte (modèles en JSON, du YAML
    valide)."""
    return {
        "referentiels/prestations/modele.schema.yaml": json.dumps(PRESTATIONS),
        PRESTATIONS_VALUES_PATH: json.dumps(prestations),
        CLIENTS_MODEL_PATH: json.dumps(clients_model),
        CLIENTS_VALUES_PATH: json.dumps(clients),
        "referentiels/equipes/modele.schema.yaml": json.dumps(EQUIPES),
        "referentiels/equipes/valeurs.json": json.dumps(EQUIPES_VALUES),
        "referentiels/succursales/modele.schema.yaml": json.dumps(SUCCURSALES),
        "referentiels/succursales/valeurs.json": json.dumps(
            [{"pays": "FR", "succursale": "LILLE"}]
        ),
    }


def _view(root: Path, files: dict[str, str | None]) -> Path:
    for rel, text in files.items():
        assert text is not None
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def _found(root: Path) -> list[tuple[str, str, str, dict[str, Any]]]:
    return [(f.path, f.level, f.message_code, f.args) for f in ReferentielRule().check(root)]


# --- La règle de publication ----------------------------------------------------------------


def test_valeurs_coherentes_aucun_probleme(tmp_path: Path) -> None:
    """Critère 6, auto-référence comprise (Équipes > parent)."""
    assert _found(_view(tmp_path, _files())) == []


def test_valeur_absente_bloque_et_nomme_valeur_chemin_referentiel(tmp_path: Path) -> None:
    """Critère 1 : un fichier de Clients modifié à la main avec un Plan `Flex`."""
    assert _found(_view(tmp_path, _files(clients=WITH_FLEX))) == [
        (
            CLIENTS_VALUES_PATH,
            "error",
            "value_referentiel_absent",
            {
                "where": f"Clients{S}C01{S}Subscriptions[1]{S}Plan",
                "value": "Flex",
                "target": "Prestations",
            },
        )
    ]


def test_valeur_supprimee_du_vise_bloque_sur_ce_qui_l_utilise(tmp_path: Path) -> None:
    """Critère 2 : « Premium » retiré de Prestations ; le problème tombe sur Clients (C02),
    pas sur Prestations."""
    assert _found(_view(tmp_path, _files(prestations=WITHOUT_PREMIUM))) == [
        (
            CLIENTS_VALUES_PATH,
            "error",
            "value_referentiel_absent",
            {
                "where": f"Clients{S}C02{S}Subscriptions[0]{S}Plan",
                "value": "Premium",
                "target": "Prestations",
            },
        )
    ]


def test_auto_reference_valeur_absente_bloque(tmp_path: Path) -> None:
    files = _files()
    files["referentiels/equipes/valeurs.json"] = json.dumps([{"code": "DEV", "parent": "DIR"}])
    [(path, level, code, args)] = _found(_view(tmp_path, files))
    assert (path, level, code) == ("referentiels/equipes/valeurs.json", "error", ABSENT)
    assert args == {"where": f"Équipes{S}DEV{S}parent", "value": "DIR", "target": "Équipes"}


@pytest.mark.parametrize(
    ("target", "code"),
    [("fantome", "constraint_target_unknown"), ("succursales", "constraint_target_composite")],
)
def test_modele_qui_vise_un_absent_ou_un_compose_bloque_sur_le_modele(
    tmp_path: Path, target: str, code: str
) -> None:
    """Critère 5 : bloquant sur le modèle ; les valeurs, elles, ne sont pas vérifiées
    contre un référentiel qui ne peut pas être visé (un seul problème)."""
    files = _files(clients=WITH_FLEX, clients_model=_clients(target))
    assert _found(_view(tmp_path, files)) == [
        (
            CLIENTS_MODEL_PATH,
            "error",
            code,
            {"referentiel": "Clients", "where": f"Subscriptions[]{S}Plan", "target": target},
        )
    ]


NUMEROS: dict[str, Any] = {
    "title": "Numéros",
    "type": "object",
    "x-key": ["n"],
    "required": ["n"],
    "properties": {"n": {"type": "integer"}},
}


@pytest.mark.parametrize(
    ("target", "extra", "code", "kind"),
    [
        # Une clé entière pour un champ texte : refusé à l'enregistrement, bloquant ici.
        ("numeros", json.dumps(NUMEROS), "constraint_type_mismatch", {"kind": "integer"}),
        # Un modèle visé illisible : vu comme absent, il ne peut pas être visé.
        ("casse", "title: [ouvert\n", "constraint_target_unknown", {}),
    ],
)
def test_modele_qui_vise_un_autre_type_ou_un_illisible_bloque_sur_le_modele(
    tmp_path: Path, target: str, extra: str, code: str, kind: dict[str, str]
) -> None:
    files = _files(clients_model=_clients(target))
    files[f"referentiels/{target}/modele.schema.yaml"] = extra
    found = [
        (p, lv, c, a) for p, lv, c, a in _found(_view(tmp_path, files)) if p == CLIENTS_MODEL_PATH
    ]
    expected = {
        "referentiel": "Clients",
        "where": f"Subscriptions[]{S}Plan",
        "target": target,
        **kind,
    }
    assert found == [(CLIENTS_MODEL_PATH, "error", code, expected)]


def test_cle_du_vise_lue_sans_relire_son_fichier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Condition d'arrêt du ticket : chaque référentiel est lu une fois par la règle, et
    les contraintes se vérifient contre ces lectures, jamais en relisant le fichier visé."""
    root = _view(tmp_path, _files(prestations=WITHOUT_PREMIUM))
    reads: list[str] = []
    real = rules_module.read_referentiel

    def counted(view: Path, name: str) -> Any:
        reads.append(name)
        return real(view, name)

    def forbidden(*_args: Any) -> Any:
        raise AssertionError("référentiel visé relu")

    monkeypatch.setattr(rules_module, "read_referentiel", counted)
    monkeypatch.setattr(constraints_module, "read_referentiel", forbidden)
    assert [code for _p, _l, code, _a in _found(root)] == ["value_referentiel_absent"]
    assert sorted(reads) == ["clients", "equipes", "prestations", "succursales"]


def test_referentiels_qui_visent(tmp_path: Path) -> None:
    """Décision 3 : le référentiel lui-même n'en est pas ; un modèle illisible est passé."""
    files = _files()
    files["referentiels/casse/modele.schema.yaml"] = "title: [ouvert\n"
    root = _view(tmp_path, files)
    assert referentiels_targeting(root, "prestations") == ["Clients"]
    assert referentiels_targeting(root, "equipes") == []
    assert referentiels_targeting(root, "succursales") == []


# --- Sur un espace : journal, publication, suppression ----------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, _files())
    await set_credential(app, api_space)
    return api_space


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/referentiels{rest}"


async def _entries(space: ApiSpace) -> list[dict[str, Any]]:
    """Les entrées « referentiel » du journal, après une passe à jour sur la vue."""
    answer = await space.client.get(f"{space.base}/draft/validation")
    assert answer.status_code == 200, answer.text
    return [e for e in answer.json()["entries"] if e["rule"] == "referentiel"]


async def _reasons(space: ApiSpace) -> list[str]:
    answer = await space.client.get(f"{space.base}/draft/readiness")
    assert answer.status_code == 200, answer.text
    reasons: list[str] = answer.json()["reasons"]
    return reasons


async def _publish(space: ApiSpace) -> Any:
    return await space.client.post(f"{space.base}/draft/publish", json={"comment": "Référentiels"})


async def _save(space: ApiSpace, name: str, values: list[Any]) -> None:
    saved = await space.client.put(_url(space, f"/{name}/valeurs"), json={"values": values})
    assert saved.status_code == 200, saved.text


async def test_fichier_modifie_a_la_main_publication_refusee(space: ApiSpace) -> None:
    """Critère 1, de bout en bout : le fichier de Clients vient de Git avec `Flex` ; la
    personne modifie autre chose, la publication est refusée."""
    forge_edit(space, {CLIENTS_VALUES_PATH: json.dumps(WITH_FLEX)})
    await _save(space, "prestations", [*PRESTATIONS_VALUES, {"code": "Gold"}])
    [entry] = await _entries(space)
    assert (entry["path"], entry["level"], entry["blocking"]) == (
        CLIENTS_VALUES_PATH,
        "error",
        True,
    )
    assert (entry["message_code"], entry["args"]) == (
        "value_referentiel_absent",
        {
            "where": f"Clients{S}C01{S}Subscriptions[1]{S}Plan",
            "value": "Flex",
            "target": "Prestations",
        },
    )
    assert "validation_errors" in await _reasons(space)
    refused = await _publish(space)
    assert refused.status_code == 409, refused.text
    assert "validation_errors" in refused.json()["error_args"]["reasons"]


async def test_supprimer_une_valeur_utilisee_puis_corriger_dans_le_meme_brouillon(
    space: ApiSpace,
) -> None:
    """Critères 2, 3 et 6 : la suppression de « Premium » passe, C02 est signalé à l'écran et
    bloque la publication ; corrigé dans le même brouillon, la publication passe."""
    assert await _entries(space) == []  # critère 6 : cohérent au départ
    await _save(space, "prestations", WITHOUT_PREMIUM)
    checked = await space.client.post(
        _url(space, "/clients/valeurs/verification"), json={"values": CLIENTS_VALUES}
    )
    assert checked.json()["warnings"] == [
        {
            "path": f"C02{S}Subscriptions[0]{S}Plan",
            "code": "value_referentiel_absent",
            "detail": "Prestations : Premium",
            "index": 1,
            "field": f"Subscriptions[0]{S}Plan",
        }
    ]
    [entry] = await _entries(space)
    assert (entry["path"], entry["blocking"], entry["args"]["value"]) == (
        CLIENTS_VALUES_PATH,
        True,
        "Premium",
    )
    refused = await _publish(space)
    assert refused.status_code == 409, refused.text
    fixed = copy.deepcopy(CLIENTS_VALUES)
    fixed[1]["Subscriptions"][0]["Plan"] = "Mini"
    await _save(space, "clients", fixed)
    assert await _entries(space) == []
    assert "validation_errors" not in await _reasons(space)
    published = await _publish(space)
    assert published.status_code == 200, published.text
    assert "Premium" not in (forge_read(space, PRESTATIONS_VALUES_PATH) or "")
    assert "Mini" in (forge_read(space, CLIENTS_VALUES_PATH) or "")


async def test_modele_venu_de_git_qui_vise_un_absent_bloque(space: ApiSpace) -> None:
    """Critère 5, de bout en bout : bloquant sur le modèle."""
    forge_edit(space, {CLIENTS_MODEL_PATH: json.dumps(_clients("fantome"))})
    [entry] = await _entries(space)
    assert (entry["path"], entry["blocking"], entry["message_code"]) == (
        CLIENTS_MODEL_PATH,
        True,
        "constraint_target_unknown",
    )
    assert entry["args"] == {
        "referentiel": "Clients",
        "where": f"Subscriptions[]{S}Plan",
        "target": "fantome",
    }


async def test_supprimer_le_referentiel_vise_refuse(space: ApiSpace) -> None:
    """Critère 4 : refusé tant que Clients le vise, message qui nomme Clients ; un
    référentiel qui se vise lui-même se supprime ; la contrainte partie, Prestations aussi."""
    refused = await space.client.delete(_url(space, "/prestations"))
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == "referentiel_targeted"
    assert refused.json()["error_args"]["referentiels"] == "Clients"
    assert (await space.client.get(_url(space, "/prestations"))).status_code == 200
    assert (await space.client.delete(_url(space, "/equipes"))).status_code == 200
    assert (await space.client.delete(_url(space, "/clients"))).status_code == 200
    deleted = await space.client.delete(_url(space, "/prestations"))
    assert deleted.status_code == 200, deleted.text
