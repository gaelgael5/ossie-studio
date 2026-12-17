"""Explorateur raw : marquer « exposé » un contrat ou un document (ticket docflow
072448de, epic « Contrats — espace Contrats et formats GraphQL / WSDL »).

Exposer écrit, dans l'espace Contrats, une version ou un document qui pointe vers
raw : rien n'est copié dans `contrats/`. « Ne plus exposer » retire l'entrée, raw
reste tel quel. Raw est en base (ticket fe9b62bd) : aucun fichier sous
`sources/<source>/raw/` dans le dépôt, seul le manifeste de la source y est.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.format import (
    Contract,
    ContractDocument,
    ContractError,
    ContractVersion,
    add_document,
    expose_version,
    exposures,
    read_contract,
    remove_version,
    save_contract,
    suggest_exposed_name,
)
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.contrats.views import add_view
from tests.raw_helpers import raw_copies, source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space
from tests.test_contracts_graphql_wsdl import _WSDL11

_OPENAPI = "openapi: 3.0.3\ninfo:\n  title: API Commandes\n  version: 2.4.0\npaths: {}\n"


def _raw_files() -> dict[str, str]:
    """Ce que la collecte tient en base pour la source `depot` : copies intégrales (par
    format), leurs index et un markdown (chemins relatifs à raw/)."""
    files = raw_copies(
        {"api/v2/openapi.yaml": ("openapi", _OPENAPI), "soap/c.wsdl": ("wsdl", _WSDL11)},
        versions={"api/v2/openapi.yaml": "2.4.0"},
    )
    files["docs/docs/README.md"] = "# Dépôt\n"
    return files


def _root(tmp_path: Path) -> tuple[Path, RawContracts]:
    """La vue (le seul manifeste de la source) et le raw de l'espace, en base."""
    root = tmp_path / "espace"
    for rel, content in source_manifest("depot").items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")
    return root, RawContracts.from_files({"depot": _raw_files()})


def test_exposer_une_version_rien_n_est_copie(tmp_path: Path) -> None:
    """Critère 1 (format) : la version pointe vers raw ; rien sous `contrats/` hors du
    manifeste."""
    root, raw = _root(tmp_path)
    contract = Contract("CTR-COMMANDES", "API Commandes", "openapi", domain="ventes")
    assert save_contract(root, contract, create=True) == []
    # La version déclarée (2.4.0), comme au dépôt d'un fichier (Gael, 04/12/2026).
    assert suggest_exposed_name(root, raw, contract, "depot", "api/v2/openapi.yaml") == "2.4.0"
    expose_version(root, raw, contract, "v2", "depot", "api/v2/openapi.yaml")
    written = read_contract(root, "CTR-COMMANDES")
    assert written is not None and written.versions[0].source == "depot"
    assert [p.name for p in (root / "contrats").iterdir()] == ["ventes.ctr-commandes.contrat.yaml"]
    [found] = exposures(root, "depot")
    assert (found.path, found.kind, found.contract_key, found.item) == (
        "api/v2/openapi.yaml",
        "version",
        "CTR-COMMANDES",
        "v2",
    )


def test_une_version_exposee_avec_une_vue_se_designe_par_sa_reference(tmp_path: Path) -> None:
    """Bug du 17/12/2026 : « Ne plus exposer » renvoie l'élément de l'exposition au retrait
    de la version ; le libellé « v1 (interne) » n'y était pas trouvé."""
    root, raw = _root(tmp_path)
    add_view(root, "openapi", "Interne")
    contract = Contract("CTR-COMMANDES", "API Commandes", "openapi", domain="ventes")
    assert save_contract(root, contract, create=True) == []
    expose_version(root, raw, contract, "v1", "depot", "api/v2/openapi.yaml", "interne")
    [found] = exposures(root, "depot")
    assert found.item == "v1@interne"
    assert remove_version(root, "CTR-COMMANDES", found.item).versions == ()


def test_version_proposee_deja_prise_la_suivante(tmp_path: Path) -> None:
    root, raw = _root(tmp_path)
    taken = Contract(
        "CTR-COMMANDES",
        "API Commandes",
        "openapi",
        versions=(ContractVersion("2.4.0", file="versions/2.4.0.yaml"),),
        domain="ventes",
    )
    assert suggest_exposed_name(root, raw, taken, "depot", "api/v2/openapi.yaml") == "2.5.0"
    # Rien de déclaré (contrat absent de raw) : la suivante de la dernière.
    empty = Contract("CTR-X", "X", "openapi", domain="ventes")
    assert suggest_exposed_name(root, raw, empty, "depot", "absent.yaml") == "v1"


def test_exposer_un_wsdl_dans_un_contrat_openapi_refuse(tmp_path: Path) -> None:
    """Critère 3 (côté serveur) : un autre format est refusé."""
    root, raw = _root(tmp_path)
    contract = Contract("CTR-COMMANDES", "API Commandes", "openapi", domain="ventes")
    save_contract(root, contract, create=True)
    with pytest.raises(ContractError) as exc:
        expose_version(root, raw, contract, "v1", "depot", "soap/c.wsdl")
    assert (exc.value.code, exc.value.detail) == ("contract_version_format_mismatch", "wsdl")
    with pytest.raises(ContractError) as exc:
        expose_version(root, raw, contract, "v1", "depot", "absent.yaml")
    assert exc.value.code == "contract_version_raw_missing"
    # Une source absente de la vue est refusée, même si du raw lui reste en base.
    other = RawContracts.from_files({"autre": _raw_files()})
    with pytest.raises(ContractError) as exc:
        expose_version(root, other, contract, "v1", "autre", "api/v2/openapi.yaml")
    assert exc.value.code == "contract_version_source_missing"


def test_exposer_un_document(tmp_path: Path) -> None:
    """Critère 4 (format) : le document pointe vers raw ; un markdown absent est refusé."""
    root, raw = _root(tmp_path)
    save_contract(root, Contract("CTR-A", "A", "openapi", domain="ventes"), create=True)
    add_document(
        root,
        raw,
        "CTR-A",
        ContractDocument("readme", "README", source="depot", path="docs/README.md"),
    )
    assert [p.name for p in (root / "contrats").iterdir()] == ["ventes.ctr-a.contrat.yaml"]
    with pytest.raises(ContractError) as exc:
        add_document(
            root, raw, "CTR-A", ContractDocument("absent", "X", source="depot", path="nope.md")
        )
    assert exc.value.code == "contract_document_raw_missing"
    assert [(e.kind, e.item) for e in exposures(root)] == [("document", "readme")]


# --- API -------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, dict(source_manifest("depot")))
    await store_source_raw(app, space.space_id, "depot", _raw_files())
    return space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/contrats{rest}"


async def test_exposer_creer_ne_plus_exposer(space: ApiSpace) -> None:
    """Critères 1, 4 et 5 : exposer en créant le contrat ; le document à côté ; « Ne
    plus exposer » retire l'entrée, raw reste."""
    proposed = await space.client.get(
        _url(space, "/exposer/nom-propose"),
        params={"source": "depot", "path": "api/v2/openapi.yaml"},
    )
    # Les vues du format (ticket 9cfc2116) : aucune déclarée ici.
    assert proposed.json() == {"name": "2.4.0", "format": "openapi", "views": []}
    exposed = await space.client.post(
        _url(space, "/exposer"),
        json={
            "key": "CTR-COMMANDES",
            "name": "API Commandes",
            "create": True,
            "domain": "ventes",
            "version": "v2",
            "source": "depot",
            "path": "api/v2/openapi.yaml",
        },
    )
    assert exposed.status_code == 201, exposed.text
    [version] = exposed.json()["versions"]
    assert (version["origin"], version["available"]) == ("raw", True)
    # Affichée et téléchargée telle qu'en base : aucun fichier raw dans le dépôt.
    shown = (await space.client.get(_url(space, "/CTR-COMMANDES/versions/v2"))).json()
    assert shown["text"] == _OPENAPI
    downloaded = await space.client.get(_url(space, "/CTR-COMMANDES/versions/v2/telecharger"))
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.content == _OPENAPI.encode("utf-8")
    # Déjà exposé : une seconde exposition, en créant un autre contrat ou dans le même,
    # est refusée (Gael, 04/12/2026 : les contrats en double) ; aucun contrat créé.
    for again in (
        {
            "key": "CTR-COMMANDES-2",
            "name": "Bis",
            "create": True,
            "version": "v1",
            "domain": "ventes",
        },
        {"key": "CTR-COMMANDES", "name": "", "create": False, "version": "v9"},
    ):
        refused = await space.client.post(
            _url(space, "/exposer"),
            json={**again, "source": "depot", "path": "api/v2/openapi.yaml"},
        )
        assert refused.status_code == 409, refused.text
        assert refused.json()["error"] == "contract_version_already_exposed"
        assert refused.json()["error_args"]["detail"] == "CTR-COMMANDES"
    keys = [c["key"] for c in (await space.client.get(_url(space))).json()["contracts"]]
    assert keys == ["CTR-COMMANDES"]
    assert forge_read(space, "sources/depot/raw/contracts/api/v2/contrat.full.openapi.yaml") is None

    doc = await space.client.post(
        _url(space, "/CTR-COMMANDES/documents"),
        json={"key": "readme", "subject": "README", "source": "depot", "path": "docs/README.md"},
    )
    assert doc.status_code == 201, doc.text
    listed = (
        await space.client.get(_url(space, "/expositions"), params={"source": "depot"})
    ).json()
    assert [(e["path"], e["kind"], e["contract_key"]) for e in listed["exposures"]] == [
        ("api/v2/openapi.yaml", "version", "CTR-COMMANDES"),
        ("docs/README.md", "document", "CTR-COMMANDES"),
    ]

    removed = await space.client.delete(_url(space, "/CTR-COMMANDES/versions/v2"))
    assert removed.status_code == 200
    draft = (await space.client.get(f"{space.base}/draft")).json()
    assert not any(o["path"].startswith("sources/") for o in draft["objects"])


async def test_exposer_dans_un_contrat_d_un_autre_format_refuse(space: ApiSpace) -> None:
    await space.client.post(
        _url(space), json={"key": "CTR-A", "name": "A", "format": "openapi", "domain": "ventes"}
    )
    refused = await space.client.post(
        _url(space, "/exposer"),
        json={"key": "CTR-A", "version": "v1", "source": "depot", "path": "soap/c.wsdl"},
    )
    assert (refused.status_code, refused.json()["error"]) == (
        422,
        "contract_version_format_mismatch",
    )
