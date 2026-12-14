"""Relation Flux → contrats (ticket docflow 38b57b11, epic « Contrats — espace Contrats
et formats GraphQL / WSDL »).

Une relation dont le type repose sur ArchiMate `Flow` a la propriété de base
`contrats` (liste de { contrat, operation facultative }) ; une référence cassée est
signalée sans bloquer, à la lecture (fiche), quand un contrat change et à la
publication ; la fiche d'un contrat liste les flux qui le citent.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.model import parse_type, properties_schema
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.contrats.raw import RawContracts, raw_scope
from ossie_studio.doc_index.rules import CartoRule
from tests.carto_helpers import link_contracts, object_contracts
from tests.raw_helpers import raw_copies, source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

_V1 = """openapi: 3.0.3
info: {title: Commandes, version: 1.0.0}
paths:
  /commandes:
    post: {responses: {'201': {description: ok}}}
"""
_V2 = """openapi: 3.0.3
info: {title: Commandes, version: 2.0.0}
paths:
  /commandes/{id}:
    get: {responses: {'200': {description: ok}}}
"""
_CONTRACT = (
    "cle: CTR-COMMANDES\nnom: API Commandes\nformat: openapi\nversions:\n"
    "- version: v1\n  fichier: versions/v1.yaml\n- version: v2\n  fichier: versions/v2.yaml\n"
)
_FILES = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    ),
    "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
    "cartographie/types/service.schema.yaml": (
        "title: Service\nx-archimate: Serving\ntype: object\n"
    ),
    "cartographie/objets/application/app-boutique.yaml": (
        "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique\n"
    ),
    "cartographie/objets/application/app-commandes.yaml": (
        "cle: APP-COMMANDES\ntype: application\nnom: Gestion des commandes\n"
    ),
    "contrats/ventes.ctr-commandes.contrat.yaml": _CONTRACT,
    "contrats/ventes.ctr-commandes.v1.version.yaml": _V1,
    "contrats/ventes.ctr-commandes.v2.version.yaml": _V2,
}
_REFS = [{"contrat": "CTR-COMMANDES", "operation": "POST /commandes"}, {"contrat": "CTR-COMMANDES"}]


def test_contrats_ne_sont_plus_une_propriete_du_flux() -> None:
    """Ticket 0318d40d : les contrats sont des liens rangés hors du fichier de l'objet ;
    la propriété `contrats` quitte le schéma du Flux (et la grille « Attributs »)."""
    cat = catalog()
    for slug, archimate in (("flux", "Flow"), ("service", "Serving")):
        ctype = parse_type(slug, f"title: X\nx-archimate: {archimate}\ntype: object\n")
        assert "contrats" not in properties_schema(ctype, cat.get(archimate))["properties"]


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")


def _flow(refs: list[dict[str, str]]) -> str:
    lines = ["cle: REL-ENVOIE", "type: flux", "nom: Envoie la commande"]
    lines += ["source: application/APP-BOUTIQUE", "cible: application/APP-COMMANDES"]
    lines += ["proprietes:", "  contrats:"]
    for r in refs:
        lines.append(f"  - contrat: {r['contrat']}")
        if "operation" in r:
            lines.append(f"    operation: {r['operation']}")
    return "\n".join(lines) + "\n"


def _flow_problems(root: Path) -> list[tuple[str, str]]:
    return [
        (p.code, p.detail) for p in read_cartographie(root).problems if p.code.startswith("flow_")
    ]


def test_reference_cassee_signalee_quand_le_contrat_change(tmp_path: Path) -> None:
    """Critère 3 : retirer la seule version qui portait POST /commandes signale le flux."""
    root = tmp_path / "espace"
    _write(root, {**_FILES, "cartographie/objets/flux/rel-envoie.yaml": _flow(_REFS)})
    assert _flow_problems(root) == []
    (root / "contrats/ventes.ctr-commandes.contrat.yaml").write_text(
        _CONTRACT.replace("- version: v1\n  fichier: versions/v1.yaml\n", ""), encoding="utf-8"
    )
    assert _flow_problems(root) == [("flow_operation_unknown", "CTR-COMMANDES · POST /commandes")]
    (root / "contrats/ventes.ctr-commandes.contrat.yaml").unlink()
    assert ("flow_contract_unknown", "CTR-COMMANDES") in _flow_problems(root)


# --- API -------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, _FILES)
    return space


_CREATE = {
    "key": "REL-ENVOIE",
    "type": "flux",
    "name": "Envoie la commande",
    "source": "application/APP-BOUTIQUE",
    "target": "application/APP-COMMANDES",
}


async def _save_flow(space: ApiSpace, refs: list[dict[str, str]]) -> Any:
    """Le flux créé, puis ses contrats posés par ses liens (ticket 0318d40d)."""
    return await link_contracts(space, refs, key="REL-ENVOIE", create=_CREATE)


async def test_ecrire_deux_contrats_relus_a_l_identique(space: ApiSpace) -> None:
    """Critère 1 : écrite en liste, relue à l'identique ; une référence cassée est
    acceptée (signalée, pas refusée)."""
    saved = await _save_flow(space, [*_REFS, {"contrat": "CTR-INCONNU"}])
    assert saved.status_code == 200, saved.text
    detail = (await space.client.get(f"{space.base}/cartographie/objets/flux/REL-ENVOIE")).json()
    assert await object_contracts(space, "REL-ENVOIE") == [*_REFS, {"contrat": "CTR-INCONNU"}]
    codes = [p["code"] for p in detail["problems"]]
    assert codes == ["flow_contract_unknown"]


async def test_fiche_du_contrat_liste_les_flux_et_les_operations(space: ApiSpace) -> None:
    """Critères 2 et 6 : les opérations proposées sont celles du contrat ; la fiche du
    contrat liste les flux qui le citent."""
    await _save_flow(space, _REFS)
    detail = (await space.client.get(f"{space.base}/contrats/CTR-COMMANDES")).json()
    assert detail["operations"] == ["GET /commandes/{id}", "POST /commandes"]
    assert [(f["ref"], f["operation"], f["broken"]) for f in detail["flows"]] == [
        ("flux/REL-ENVOIE", "POST /commandes", ""),
        ("flux/REL-ENVOIE", "", ""),
    ]
    listed = (await space.client.get(f"{space.base}/contrats")).json()
    assert listed["contracts"][0]["flow_count"] == 1


# --- Version marquée depuis raw (ticket fe9b62bd) ---------------------------------------

_MARKED = (
    "cle: CTR-COMMANDES\nnom: API Commandes\nformat: openapi\nversions:\n"
    "- version: v1\n  fichier: versions/v1.yaml\n"
    "- version: v2\n  source: depot\n  chemin: api/openapi.yaml\n"
)
_V3 = _V2.replace("get:", "put:")  # la recollecte a changé l'opération
_GET = [{"contrat": "CTR-COMMANDES", "operation": "GET /commandes/{id}"}]


def _marked_files() -> dict[str, str]:
    """La v2 marquée depuis raw : la vue ne porte que le manifeste de la source."""
    files = {k: v for k, v in _FILES.items() if not k.endswith("v2.yaml")}
    return {
        **files,
        **source_manifest("depot"),
        "contrats/ventes.ctr-commandes.contrat.yaml": _MARKED,
    }


def _raw(content: str) -> RawContracts:
    return RawContracts.from_files(
        {"depot": raw_copies({"api/openapi.yaml": ("openapi", content)})}
    )


def test_operation_d_une_version_marquee_verifiee_en_base(tmp_path: Path) -> None:
    """L'opération citée se vérifie sur le contenu en base de la version marquée ; sans
    raw connu (aucune portée), elle n'est pas vérifiable : rien n'est signalé."""
    root = tmp_path / "espace"
    _write(root, {**_marked_files(), "cartographie/objets/flux/rel-envoie.yaml": _flow(_GET)})
    assert not (root / "sources/depot/raw").exists()
    assert _flow_problems(root) == []
    with raw_scope(_raw(_V2)):
        assert _flow_problems(root) == []
    with raw_scope(_raw(_V3)):
        assert _flow_problems(root) == [
            ("flow_operation_unknown", "CTR-COMMANDES · GET /commandes/{id}")
        ]
        findings = [f for f in CartoRule().check(root) if f.message_code.startswith("flow_")]
        assert [(f.level, f.message_code) for f in findings] == [
            ("warning", "flow_operation_unknown")
        ]


async def test_flux_vers_une_version_marquee_suit_la_base(app: FastAPI, space: ApiSpace) -> None:
    """La fiche du contrat et celle du flux vérifient l'opération sur l'objet en base, et
    suivent la recollecte."""
    forge_edit(space, {**_marked_files(), "contrats/ventes.ctr-commandes.v2.version.yaml": None})
    await store_source_raw(
        app, space.space_id, "depot", raw_copies({"api/openapi.yaml": ("openapi", _V2)})
    )
    assert (await _save_flow(space, _GET)).status_code == 200
    detail = (await space.client.get(f"{space.base}/contrats/CTR-COMMANDES")).json()
    assert detail["operations"] == ["GET /commandes/{id}", "POST /commandes"]
    assert [(f["operation"], f["broken"]) for f in detail["flows"]] == [("GET /commandes/{id}", "")]
    fiche = (await space.client.get(f"{space.base}/cartographie/objets/flux/REL-ENVOIE")).json()
    assert [p["code"] for p in fiche["problems"]] == []

    await store_source_raw(
        app, space.space_id, "depot", raw_copies({"api/openapi.yaml": ("openapi", _V3)})
    )
    detail = (await space.client.get(f"{space.base}/contrats/CTR-COMMANDES")).json()
    assert detail["operations"] == ["POST /commandes", "PUT /commandes/{id}"]
    assert [f["broken"] for f in detail["flows"]] == ["flow_operation_unknown"]
    fiche = (await space.client.get(f"{space.base}/cartographie/objets/flux/REL-ENVOIE")).json()
    assert [p["code"] for p in fiche["problems"]] == ["flow_operation_unknown"]


def test_publication_avertit_sans_bloquer(tmp_path: Path) -> None:
    """Critère 4 : la règle de la cartographie avertit (niveau « warning »), en nommant
    le flux (son fichier) et la référence cassée."""
    root = tmp_path / "espace"
    refs = [{"contrat": "CTR-COMMANDES", "operation": "DELETE /commandes"}]
    _write(root, {**_FILES, "cartographie/objets/flux/rel-envoie.yaml": _flow(refs)})
    findings = [f for f in CartoRule().check(root) if f.message_code.startswith("flow_")]
    assert [(f.level, f.path, f.message_code, f.args) for f in findings] == [
        (
            "warning",
            "cartographie/objets/flux/rel-envoie.yaml",
            "flow_operation_unknown",
            {"detail": "CTR-COMMANDES · DELETE /commandes", "field": "contrats"},
        )
    ]
