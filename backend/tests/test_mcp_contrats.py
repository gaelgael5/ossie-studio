"""L'espace Contrats dans les primitives MCP (tickets docflow e3ea0336 et 118300dc, epic
« Contrats — espace Contrats et formats GraphQL / WSDL »).

Gael : « les MCP restent, juste ça bouge l'endroit où ça les stocke ». Les actions
`deposit_contract` et `remove_contract` écrivent dans l'espace Contrats ; les types
`contrat`, `contrat_version` et `contrat_document` s'écrivent par les primitives communes,
avec le même validateur que l'écran. Ce qui est marqué depuis raw se lit en base
(ticket fe9b62bd) : la vue ne porte que le manifeste de la source.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface import write_guide
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.catalog import CATALOG
from ossie_studio.sources.collect_core import checksum
from tests.mcp_helpers import call_tool, person_agent
from tests.raw_helpers import source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, draft_write, forge_edit, make_api_space
from tests.test_contracts_graphql_wsdl import _SDL, _WSDL11
from tests.test_contrats_expose import _OPENAPI, _raw_files
from tests.test_mcp_document_writes import _draft

AGENT = "agent-contrats"
PRIMITIVES = [
    "list_documents",
    "read_document",
    "write_documents",
    "patch_document",
    "deposit_contract",
    "remove_contract",
]
STANDARD = {"primitive": "describe_standard", "standard": "contrat"}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, dict(source_manifest("depot")))
    await store_source_raw(app, api_space.space_id, "depot", _raw_files())
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('ctr', $1, true) "
            "RETURNING id",
            PRIMITIVES,
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)
    return api_space


async def _call(app: FastAPI, tool: str, space: ApiSpace, **args: Any) -> tuple[bool, Any]:
    ids = {"space": space.space_id}
    result = await call_tool(app, AGENT, tool, {**ids, **args})
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


async def _write(app: FastAPI, space: ApiSpace, documents: list[dict[str, Any]]) -> Any:
    return await _call(app, "write_documents", space, message="Contrats", documents=documents)


def _contrat(key: str, fmt: str = "openapi", **extra: Any) -> dict[str, Any]:
    content = {"domaine": "ventes", "cle": key, "nom": f"API {key}", "format": fmt, **extra}
    return {"document_type": "contrat", "identity": {"key": key}, "content": content}


async def test_creer_deposer_rediger(app: FastAPI, space: ApiSpace) -> None:
    """Critère 1 : un agent crée CTR-COMMANDES, dépose une v1, rédige le document
    « fonctionnel » : rangé comme à l'écran."""
    error, body = await _write(app, space, [_contrat("CTR-COMMANDES")])
    assert not error, body
    error, deposited = await _call(
        app, "deposit_contract", space, contrat="CTR-COMMANDES", version="v1", content=_OPENAPI
    )
    assert not error, deposited
    assert deposited["contract"]["file"] == "contrats/ventes.ctr-commandes.v1.version.yaml"
    assert "contrats/ventes.ctr-commandes.v1.version.yaml" in deposited["changed_paths"]
    with_doc = _contrat(
        "CTR-COMMANDES",
        versions=[{"version": "v1", "fichier": "versions/v1.yaml"}],
        documents=[{"cle": "fonctionnel", "sujet": "Ce que fait l'API"}],
    )
    error, current = await _call(
        app, "read_document", space, document_type="contrat",
        identity={"key": "CTR-COMMANDES"}, view="draft",
    )  # fmt: skip
    assert not error, current
    error, body = await _write(app, space, [{**with_doc, "version": current["version"]}])
    assert not error, body
    # Ajouté au manifeste, le document a son fichier (vide) : on le rédige.
    doc_id = {"key": "CTR-COMMANDES", "document": "fonctionnel"}
    error, empty = await _call(
        app, "read_document", space, document_type="contrat_document", identity=doc_id,
        view="draft",
    )  # fmt: skip
    assert not error and empty["content"] == ""
    text = "# Fonctionnel\n\nL'API prend les commandes.\n"
    error, body = await _write(
        app,
        space,
        [
            {
                "document_type": "contrat_document",
                "identity": doc_id,
                "content": text,
                "version": empty["version"],
            }
        ],
    )
    assert not error, body
    path = "contrats/ventes.ctr-commandes.fonctionnel.document.md"
    assert (await _draft(app, space, path)) == text.encode()
    # Relu par les primitives communes.
    error, read = await _call(
        app, "read_document", space, document_type="contrat_version",
        identity={"key": "CTR-COMMANDES", "version": "v1"}, view="draft",
    )  # fmt: skip
    assert not error and read["content"] == _OPENAPI
    error, listed = await _call(app, "list_documents", space, document_type="contrat", view="draft")
    assert not error, listed
    [found] = listed["documents"]
    assert found["identity"] == {"key": "CTR-COMMANDES"}
    assert (found["versions"], found["documents"]) == (["v1"], ["fonctionnel"])
    # L'agent ne remplace jamais une version : il la retire d'abord.
    error, taken = await _call(
        app, "deposit_contract", space, contrat="CTR-COMMANDES", version="v1", content=_OPENAPI
    )
    assert error and taken["error"] == "contract_version_taken"
    error, removed = await _call(
        app, "remove_contract", space, contrat="CTR-COMMANDES", version="v1"
    )
    assert not error, removed
    assert (await _draft(app, space, "contrats/ventes.ctr-commandes.v1.version.yaml")) is None


async def test_version_marquee_depuis_raw(app: FastAPI, space: ApiSpace) -> None:
    """Critère 2 : rien n'est copié ; une référence vers un fichier inexistant est
    refusée, un autre format aussi."""
    exposed = _contrat(
        "CTR-COMMANDES",
        versions=[{"version": "v2", "source": "depot", "chemin": "api/v2/openapi.yaml"}],
    )
    error, body = await _write(app, space, [exposed])
    assert not error, body
    assert (await _draft(app, space, "contrats/ventes.ctr-commandes.v2.version.yaml")) is None
    error, read = await _call(
        app, "read_document", space, document_type="contrat_version",
        identity={"key": "CTR-COMMANDES", "version": "v2"}, view="draft",
    )  # fmt: skip
    # Le contenu de l'objet en base ; sa version, son empreinte en base.
    assert not error and read["content"] == _OPENAPI
    assert read["version"] == checksum(_OPENAPI.encode("utf-8"))
    for chemin, code in (
        ("absent.yaml", "contract_version_raw_missing"),
        ("soap/c.wsdl", "contract_version_format_mismatch"),
    ):
        refused = _contrat(
            "CTR-AUTRE", versions=[{"version": "v1", "source": "depot", "chemin": chemin}]
        )
        error, body = await _write(app, space, [refused])
        assert error, body
        assert body["errors"][0]["code"] == code
        assert body["errors"][0]["aide"] == STANDARD
    assert (await _draft(app, space, "contrats/ventes.ctr-autre.contrat.yaml")) is None
    # Retirer la version marquée (à sa version en base) : elle quitte le contrat, sans
    # qu'aucun contenu raw ait à être lu pendant l'écriture.
    error, body = await _write(
        app,
        space,
        [
            {
                "document_type": "contrat_version",
                "identity": {"key": "CTR-COMMANDES", "version": "v2"},
                "delete": True,
                "version": read["version"],
            }
        ],
    )
    assert not error, body
    manifest = await _draft(app, space, "contrats/ventes.ctr-commandes.contrat.yaml")
    assert manifest is not None and b"depot" not in manifest


async def test_document_marque_depuis_raw_ne_s_ecrit_pas(app: FastAPI, space: ApiSpace) -> None:
    """Critère 3 : refusé, avec renvoi vers le standard."""
    marked = _contrat(
        "CTR-A",
        documents=[
            {"cle": "readme", "sujet": "README", "source": "depot", "chemin": "docs/README.md"}
        ],
    )
    error, body = await _write(app, space, [marked])
    assert not error, body
    doc_id = {"key": "CTR-A", "document": "readme"}
    error, read = await _call(
        app, "read_document", space, document_type="contrat_document", identity=doc_id,
        view="draft",
    )  # fmt: skip
    assert not error and read["content"] == "# Dépôt\n"
    error, body = await _write(
        app,
        space,
        [
            {
                "document_type": "contrat_document",
                "identity": doc_id,
                "content": "réécrit",
                "version": read["version"],
            }
        ],
    )
    assert error, body
    assert body["errors"][0]["code"] == "contract_document_not_written"
    assert body["errors"][0]["aide"] == STANDARD


async def test_document_marque_depuis_raw_liste_comme_il_se_lit(
    app: FastAPI, space: ApiSpace
) -> None:
    """La copie d'un document marqué depuis raw est prise en base (ticket fe9b62bd) : la
    liste la rend avec sa version en base et, comme read_document, jamais `unpublished`,
    même si la collecte la recopie encore dans le brouillon (jusqu'au ticket 6)."""
    marked = _contrat(
        "CTR-A",
        documents=[
            {"cle": "readme", "sujet": "README", "source": "depot", "chemin": "docs/README.md"}
        ],
    )
    error, body = await _write(app, space, [marked])
    assert not error, body
    doc_id = {"key": "CTR-A", "document": "readme"}
    args = {"document_type": "contrat_document", "identity": doc_id, "view": "draft"}
    error, read = await _call(app, "read_document", space, **args)
    assert not error, read
    await draft_write(app, space, read["path"], "# Recopié par la collecte\n")
    error, listed = await _call(app, "list_documents", space, **args)
    assert not error, listed
    [item] = listed["documents"]
    assert (item["path"], item["version"], item["origin"]) == (read["path"], read["version"], "raw")
    assert "unpublished" not in item
    error, again = await _call(app, "read_document", space, **args)
    assert not error and again["unpublished"] is False and again["content"] == "# Dépôt\n"


@pytest.mark.parametrize(
    ("fmt", "content"),
    [("openapi", _WSDL11), ("graphql", _OPENAPI), ("wsdl", _SDL)],
)
async def test_un_autre_format_refuse(
    app: FastAPI, space: ApiSpace, fmt: str, content: str
) -> None:
    """Critère 4 : refusé, rien n'est écrit (action et primitive commune)."""
    error, body = await _write(app, space, [_contrat("CTR-A", fmt)])
    assert not error, body
    error, refused = await _call(
        app, "deposit_contract", space, contrat="CTR-A", version="v1", content=content
    )
    assert error and refused["error"] == "contract_version_format_mismatch"
    error, body = await _write(
        app,
        space,
        [
            {
                "document_type": "contrat_version",
                "identity": {"key": "CTR-A", "version": "v1"},
                "content": content,
            }
        ],
    )
    assert error and body["errors"][0]["code"] == "contract_version_format_mismatch"
    error, versions = await _call(
        app, "list_documents", space, document_type="contrat_version", view="draft"
    )
    assert not error and versions["documents"] == []


async def test_l_ancienne_identite_n_existe_plus(app: FastAPI, space: ApiSpace) -> None:
    """Critère 5 : plus d'identité `{source, version}` ; les actions gardent leur nom
    (Gael : « les MCP restent ») mais rangent dans l'espace Contrats."""
    error, body = await _call(
        app, "read_document", space, document_type="contrat",
        identity={"source": "depot", "version": "v1"},
    )  # fmt: skip
    assert error, body
    deposit = next(p for p in CATALOG if p.id == "deposit_contract")
    assert (deposit.domain, deposit.capability) == ("contrats", "contrats:write")
    result = await call_tool(app, AGENT, "list_document_types", {})
    kinds = {k["document_type"]: k for k in result.structured_content["document_types"]}
    assert {"contrat", "contrat_version", "contrat_document"} <= set(kinds)
    assert [f["name"] for f in kinds["contrat"]["identity"]] == ["key"]


async def test_l_exemple_du_standard_passe_en_un_appel(app: FastAPI, space: ApiSpace) -> None:
    """L'exemple du standard `contrat` (créer, déposer) passe tel quel par
    write_documents, en un seul appel ; le document listé existe, vide."""
    [(_nature, text)] = write_guide.examples("contrat")
    error, body = await _write(app, space, yaml.safe_load(text))
    assert not error, body
    assert (await _draft(app, space, "contrats/ventes.ctr-commandes.v1.version.yaml")) is not None
    assert (
        await _draft(app, space, "contrats/ventes.ctr-commandes.fonctionnel.document.md")
    ) == b""


async def test_domaine_obligatoire_relu_et_change(app: FastAPI, space: ApiSpace) -> None:
    """Domaines (Gael, 07/12/2026) : `domaine` est obligatoire à la création, rendu à la
    lecture (il vient du nom du fichier) ; un autre domaine range le contrat ailleurs."""
    sans = _contrat("CTR-A")
    del sans["content"]["domaine"]
    error, body = await _write(app, space, [sans])
    assert error and body["errors"][0]["code"] == "contract_domain_invalid", body
    error, body = await _write(app, space, [_contrat("CTR-A")])
    assert not error, body
    error, read = await _call(
        app, "read_document", space, document_type="contrat", identity={"key": "CTR-A"},
        view="draft",
    )  # fmt: skip
    assert not error, read
    assert read["content"]["domaine"] == "ventes"
    moved = {**read["content"], "domaine": "Catalogue"}
    doc = {"document_type": "contrat", "identity": {"key": "CTR-A"}, "content": moved}
    error, body = await _write(app, space, [{**doc, "version": read["version"]}])
    assert not error, body
    assert (await _draft(app, space, "contrats/catalogue.ctr-a.contrat.yaml")) is not None
    assert (await _draft(app, space, "contrats/ventes.ctr-a.contrat.yaml")) is None


async def test_contrat_par_l_agent_ne_fige_pas_le_serveur(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 04b5a07f : déposer une version, écrire le manifeste et relire une version par
    l'agent se calculent dans un fil, comme à l'écran depuis cec00d29 ; une tâche voisine
    (une autre requête) tourne pendant le calcul."""
    from ossie_studio.contrats.format import deposit_version
    from ossie_studio.mcp_surface import contrat_writes
    from ossie_studio.mcp_surface.contrat_documents import ContratStore, ContratVersionStore
    from tests.test_contrats_api import _SLOW, _longest_pause, _slowed

    error, body = await _write(app, space, [_contrat("CTR-LENT")])
    assert not error, body
    monkeypatch.setattr(contrat_writes, "deposit_version", _slowed(deposit_version))
    (error, deposited), pause = await _longest_pause(
        _call(app, "deposit_contract", space, contrat="CTR-LENT", version="v1", content=_OPENAPI)
    )
    assert not error, deposited
    assert pause < _SLOW / 2, f"boucle prise {pause:.2f} s pendant le dépôt"

    monkeypatch.setattr(ContratVersionStore, "read", _slowed(ContratVersionStore.read))
    identity = {"key": "CTR-LENT", "version": "v1"}
    reading = _call(
        app, "read_document", space, document_type="contrat_version", identity=identity,
        view="draft",
    )  # fmt: skip
    (error, read), pause = await _longest_pause(reading)
    assert not error and read["content"] == _OPENAPI
    assert pause < _SLOW / 2, f"boucle prise {pause:.2f} s pendant la lecture"

    monkeypatch.setattr(ContratStore, "write", _slowed(ContratStore.write))
    error, current = await _call(
        app, "read_document", space, document_type="contrat", identity={"key": "CTR-LENT"},
        view="draft",
    )  # fmt: skip
    assert not error, current
    renamed = _contrat("CTR-LENT", versions=[{"version": "v1", "fichier": "versions/v1.yaml"}])
    renamed["content"]["nom"] = "API renommée"
    (error, body), pause = await _longest_pause(
        _write(app, space, [{**renamed, "version": current["version"]}])
    )
    assert not error, body
    assert pause < _SLOW / 2, f"boucle prise {pause:.2f} s pendant l'écriture du manifeste"


async def test_proprietaire_pose_par_l_agent_suit_la_regle_de_l_ecran(
    app: FastAPI, space: ApiSpace
) -> None:
    """Ticket de0043eb, critère 5 : un propriétaire nouveau doit être un objet d'un type
    associable aux sources (mêmes codes qu'à l'écran) ; celui déjà en place, d'un type décoché
    depuis, est gardé quand l'agent réécrit le manifeste pour autre chose."""
    app_type = "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    forge_edit(
        space,
        {
            "cartographie/types/application.schema.yaml": app_type + "x-source-owner: true\n",
            "cartographie/objets/application/app-01.yaml": (
                "cle: APP-01\ntype: application\nnom: Librairie en ligne\n"
            ),
            "cartographie/types/donnee.schema.yaml": (
                "title: Donnée\nx-archimate: DataObject\ntype: object\n"
            ),
            "cartographie/objets/donnee/liv-01.yaml": "cle: LIV-01\ntype: donnee\nnom: Livre\n",
        },
    )
    for owner, code in (
        ("donnee/LIV-01", "contract_owner_type_not_allowed"),
        ("application/APP-99", "contract_owner_unknown"),
        ("APP-01", "contract_owner_invalid"),
    ):
        error, body = await _write(app, space, [_contrat("CTR-LIV", proprietaire=owner)])
        assert error and body["errors"][0]["code"] == code, body
    error, body = await _write(app, space, [_contrat("CTR-LIV", proprietaire="application/APP-01")])
    assert not error, body

    forge_edit(space, {"cartographie/types/application.schema.yaml": app_type})
    error, current = await _call(
        app, "read_document", space, document_type="contrat", identity={"key": "CTR-LIV"},
        view="draft",
    )  # fmt: skip
    assert not error, current
    renamed = _contrat("CTR-LIV", proprietaire="application/APP-01", nom="API des livres")
    error, body = await _write(app, space, [{**renamed, "version": current["version"]}])
    assert not error, body
    error, read = await _call(
        app, "read_document", space, document_type="contrat", identity={"key": "CTR-LIV"},
        view="draft",
    )  # fmt: skip
    assert not error and read["content"]["proprietaire"] == "application/APP-01"


async def test_sans_lire_la_cartographie_l_agent_ne_choisit_pas_le_proprietaire(
    app: FastAPI, space: ApiSpace
) -> None:
    """Ticket 518727da porté au MCP (Gael, 17/12/2026) : pour une personne sans
    `cartographie:read`, write_documents et patch_document refusent tout nouveau propriétaire
    par `forbidden`, que l'objet existe ou non, mal formé compris ; retirer ou garder celui en
    place restent permis. Qui lit la cartographie garde les réponses d'avant."""
    forge_edit(
        space,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
                "x-source-owner: true\n"
            ),
            "cartographie/objets/application/app-01.yaml": (
                "cle: APP-01\ntype: application\nnom: Librairie en ligne\n"
            ),
            # Publié avec un propriétaire dont l'objet a disparu depuis.
            "contrats/ventes.ctr-liv.contrat.yaml": (
                "cle: CTR-LIV\nnom: API CTR-LIV\nformat: openapi\n"
                "proprietaire: application/APP-77\n"
            ),
        },
    )
    blind = "agent-sans-cartographie"
    await person_agent(
        app, blind, "ana@example.org",
        ["spaces:read", "contrats:read", "contrats:write"],
        ["read_document", "write_documents", "patch_document"],
    )  # fmt: skip

    async def as_blind(tool: str, **args: Any) -> tuple[bool, Any]:
        result = await call_tool(app, blind, tool, {"space": space.space_id, **args})
        if result.is_error:
            return True, json.loads(result.content[0].text)
        return False, result.structured_content

    async def current() -> str:
        error, read = await as_blind(
            "read_document", document_type="contrat", identity={"key": "CTR-LIV"}, view="draft"
        )
        assert not error, read
        return str(read["version"])

    def codes(body: Any) -> list[str]:
        assert "errors" in body, body
        return [e["code"] for e in body["errors"]]

    for owner in ("application/APP-01", "application/APP-99", "APP-01"):
        # Création : rien n'est en place.
        error, body = await as_blind(
            "write_documents",
            message="Contrats",
            documents=[_contrat("CTR-NEUF", proprietaire=owner)],
        )
        assert error and codes(body) == ["forbidden"], (owner, body)
        # Remplacement et modification d'un contrat existant.
        replaced = {**_contrat("CTR-LIV", proprietaire=owner), "version": await current()}
        error, body = await as_blind("write_documents", message="Contrats", documents=[replaced])
        assert error and codes(body) == ["forbidden"], (owner, body)
        error, body = await as_blind(
            "patch_document", document_type="contrat", identity={"key": "CTR-LIV"},
            version=await current(),
            operations=[{"op": "set", "path": "$.proprietaire", "value": owner}],
        )  # fmt: skip
        assert error and codes(body) == ["forbidden"], (owner, body)
        # Même message, sans citer l'objet demandé.
        assert owner not in json.dumps(body), body

    # Garder celui en place (objet disparu compris) en changeant autre chose, puis le retirer.
    error, body = await as_blind(
        "patch_document", document_type="contrat", identity={"key": "CTR-LIV"},
        version=await current(),
        operations=[{"op": "set", "path": "$.nom", "value": "API des livres"}],
    )  # fmt: skip
    assert not error, body
    error, body = await as_blind(
        "patch_document", document_type="contrat", identity={"key": "CTR-LIV"},
        version=await current(), operations=[{"op": "remove", "path": "$.proprietaire"}],
    )  # fmt: skip
    assert not error, body

    # Avec la lecture de la cartographie (agent de l'administrateur) : réponses d'avant.
    error, body = await _write(
        app, space, [_contrat("CTR-NEUF", proprietaire="application/APP-99")]
    )
    assert error and body["errors"][0]["code"] == "contract_owner_unknown", body
    error, body = await _write(
        app, space, [_contrat("CTR-NEUF", proprietaire="application/APP-01")]
    )
    assert not error, body


async def test_un_fichier_joint_n_est_jamais_rendu_comme_du_texte(
    app: FastAPI, space: ApiSpace
) -> None:
    """Un fichier joint (Gael, 24/12/2026) : l'agent lit ce qu'il est, pas ses octets."""
    forge_edit(
        space,
        {
            "contrats/ventes.ctr-j.contrat.yaml": (
                "cle: CTR-J\nnom: J\nformat: openapi\ndomaine: ventes\ndocuments:\n"
                "- cle: tarifs\n  sujet: Tarifs\n  fichier: tarifs.csv\n"
            ),
            "contrats/ventes.ctr-j.tarifs.piece-jointe.csv": "Roman;12\n",
        },
    )
    error, read = await _call(
        app, "read_document", space, document_type="contrat_document",
        identity={"key": "CTR-J", "document": "tarifs"},
    )  # fmt: skip
    assert not error, read
    assert "Fichier joint « tarifs.csv » (9 octets)" in read["content"]
    assert "Roman" not in read["content"]


async def test_l_agent_retire_un_fichier_joint_et_son_fichier(
    app: FastAPI, space: ApiSpace
) -> None:
    """Comme « Retirer » à l'écran ; l'agent ne peut pas citer un fichier qui n'existe pas."""
    joined = "contrats/ventes.ctr-j.tarifs.piece-jointe.csv"
    forge_edit(
        space,
        {
            "contrats/ventes.ctr-j.contrat.yaml": (
                "cle: CTR-J\nnom: J\nformat: openapi\ndocuments:\n"
                "- cle: tarifs\n  sujet: Tarifs\n  fichier: tarifs.csv\n"
            ),
            joined: "Roman;12\n",
        },
    )

    async def version() -> str:
        error, read = await _call(
            app, "read_document", space, document_type="contrat", identity={"key": "CTR-J"},
            view="draft",
        )  # fmt: skip
        assert not error, read
        return str(read["version"])

    invented = _contrat(
        "CTR-J", documents=[{"cle": "tarifs", "sujet": "Tarifs", "fichier": "autre.pdf"}]
    )
    error, body = await _write(app, space, [{**invented, "version": await version()}])
    assert error and body["errors"][0]["code"] == "contract_document_file_missing", body
    emptied = {**_contrat("CTR-J", documents=[]), "version": await version()}
    error, body = await _write(app, space, [emptied])
    assert not error, body
    objects = (await space.client.get(f"{space.base}/draft")).json()["objects"]
    assert {o["path"]: o["state"] for o in objects}[joined] == "deleted"


def _padded(size: int) -> str:
    """Le contrat OpenAPI, allongé d'un commentaire YAML jusqu'à `size` octets UTF-8 ; le
    commentaire porte des caractères de deux octets (la borne compte des octets)."""
    head = _OPENAPI.rstrip("\n") + "\n# "
    room = size - len(head.encode("utf-8")) - 1
    text = head + "é" * (room // 2) + "x" * (room % 2) + "\n"
    assert len(text.encode("utf-8")) == size and len(text) < size
    return text


def test_une_seule_borne_pour_toute_version_deposee() -> None:
    """Ticket B8 : l'écran, le dépôt par URL et le dépôt par le MCP lisent la même borne."""
    from ossie_studio.api import contrats_url, import_contracts
    from ossie_studio.api.contrats import MAX_VERSION_BYTES as SCREEN
    from ossie_studio.contrats.format import MAX_VERSION_BYTES
    from ossie_studio.mcp_surface import contrat_writes

    assert MAX_VERSION_BYTES == 5_000_000
    assert SCREEN == contrat_writes.MAX_VERSION_BYTES == MAX_VERSION_BYTES
    assert contrats_url.MAX_VERSION_BYTES == import_contracts.MAX_FILE_BYTES == MAX_VERSION_BYTES


async def test_la_borne_de_l_ecran_vaut_pour_l_agent(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket B8 : au-delà de la borne d'une version, refus `contract_file_too_large` et rien
    n'est écrit ; à la borne exacte, accepté. La borne est réduite pour le test : le transport
    MCP refuse de lui-même un corps de plus de 4 Mio."""
    from ossie_studio.mcp_surface import contrat_writes

    limit = len(_OPENAPI.encode("utf-8")) + 1000
    monkeypatch.setattr(contrat_writes, "MAX_VERSION_BYTES", limit)
    error, body = await _write(app, space, [_contrat("CTR-GROS")])
    assert not error, body
    error, refused = await _call(
        app, "deposit_contract", space, contrat="CTR-GROS", version="v1",
        content=_padded(limit + 1),
    )  # fmt: skip
    assert error and refused["error"] == "contract_file_too_large"
    assert refused["detail"] == str(limit)
    assert "plus petit" in refused["message"]
    error, versions = await _call(
        app, "list_documents", space, document_type="contrat_version", view="draft"
    )
    assert not error and versions["documents"] == []
    # Un contenu vide n'est pas refusé pour sa taille.
    error, empty = await _call(
        app, "deposit_contract", space, contrat="CTR-GROS", version="v1", content=""
    )
    assert not error or empty["error"] != "contract_file_too_large"
    error, deposited = await _call(
        app, "deposit_contract", space, contrat="CTR-GROS", version="v2",
        content=_padded(limit),
    )  # fmt: skip
    assert not error, deposited
