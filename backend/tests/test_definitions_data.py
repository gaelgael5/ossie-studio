"""Rattacher une définition à des datasets de domaine et à des champs d'assets (ticket
docflow 68678a0d, epic « Définitions d'entreprise » b4ec4298).

La définition cite des datasets (`datasets` : domaine + dataset) et des champs d'assets
(`champs` : source + fichier de l'asset + nom de la propriété) ; rien n'est écrit dans les
domaines ni dans les assets. Le domaine et la curation retrouvent les définitions qui les
citent (filtres de la liste). Une cible disparue reste citée, montrée introuvable, et
avertie (sans bloquer) à la validation.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.definitions.format import (
    Definition,
    DefinitionError,
    dump_definition,
    parse_definition,
    read_definitions,
    save_definition,
)
from ossie_studio.definitions.links import DataReader, DatasetRef, FieldRef
from ossie_studio.definitions.rules import DefinitionRule
from ossie_studio.domains.documents import Dataset, Domain, DomainField, render_domain
from tests.linked_assets import (
    LEAK_MARK,
    LEAK_NAME,
    LEAK_SOURCE,
    LINK_FORMS,
    PLAIN_NAME,
    PLAIN_SOURCE,
    has_plain,
    linked_assets,
)
from tests.space_fixture import (
    ApiSpace,
    draft_write,
    forge_edit,
    forge_read,
    make_api_space,
    set_credential,
)
from tests.test_definitions import _as

CLIENTS = DatasetRef("ventes", "clients")
STATUT = FieldRef("crm", "clients.schema.yaml", "statut_client")
ASSET = "sources/crm/assets/clients.schema.yaml"


def _files() -> dict[str, str | None]:
    """Un domaine `ventes` (dataset `clients`) et un asset `crm/clients.schema.yaml`."""
    domain = Domain(
        name="ventes",
        label="Ventes",
        datasets=[
            Dataset(
                name="clients",
                source="clients",
                consultable=True,
                derived=False,
                description="Les clients.",
                fields=[DomainField(name="id", expression="id")],
            )
        ],
    )
    files: dict[str, str | None] = {
        f"domaines/{name}": text for name, text in render_domain(domain).items() if text
    }
    files[ASSET] = (
        "title: Clients\ntype: object\nproperties:\n  id:\n    type: string\n"
        "  statut_client:\n    type: string\n"
    )
    files["sources/crm/assets/clients.extend.yaml"] = (
        "fields:\n  statut_client:\n    businessName: Statut du client\n"
    )
    return files


def _seed(root: Path) -> None:
    for path, text in _files().items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text or "", encoding="utf-8")


# --- Format et résolution --------------------------------------------------------------------


def test_datasets_et_champs_ecrits_dans_le_fichier(tmp_path: Path) -> None:
    _seed(tmp_path)
    definition = Definition(
        "client-actif", "Client actif", "x", datasets=(CLIENTS,), fields=(STATUT,)
    )
    text = dump_definition(definition)
    assert text.endswith(
        "datasets:\n- domaine: ventes\n  dataset: clients\n"
        "champs:\n- source: crm\n  asset: clients.schema.yaml\n  champ: statut_client\n"
    )
    assert parse_definition(text) == (definition, ())
    before = {p: (tmp_path / p).read_text() for p in _files()}
    save_definition(tmp_path, definition, create=True)
    # Rien n'est écrit dans les domaines ni dans les assets.
    assert {p: (tmp_path / p).read_text() for p in _files()} == before


def test_refus_a_l_ecriture(tmp_path: Path) -> None:
    _seed(tmp_path)
    datasets = [
        (DatasetRef("ventes", "inconnu"), "definition_dataset_unknown"),
        (DatasetRef("Ventes!", "clients"), "definition_dataset_invalid"),
    ]
    for dataset, code in datasets:
        with pytest.raises(DefinitionError) as refused:
            save_definition(tmp_path, Definition("a", "A", "x", datasets=(dataset,)), create=True)
        assert refused.value.code == code
    fields = [
        (FieldRef("crm", "clients.schema.yaml", "nope"), "definition_field_unknown"),
        (FieldRef("crm", "../x.schema.yaml", "id"), "definition_field_invalid"),
    ]
    for ref, code in fields:
        with pytest.raises(DefinitionError) as refused:
            save_definition(tmp_path, Definition("a", "A", "x", fields=(ref,)), create=True)
        assert refused.value.code == code
    saved = save_definition(
        tmp_path,
        Definition("a", "A", "x", datasets=(CLIENTS, CLIENTS), fields=(STATUT, STATUT)),
        create=True,
    )
    assert (saved.datasets, saved.fields) == ((CLIENTS,), (STATUT,))


def test_cibles_disparues_restent_et_sont_averties(tmp_path: Path) -> None:
    _seed(tmp_path)
    save_definition(
        tmp_path, Definition("a", "A", "x", datasets=(CLIENTS,), fields=(STATUT,)), create=True
    )
    (tmp_path / ASSET).unlink()
    for file in sorted((tmp_path / "domaines").glob("ventes.*")):
        file.unlink()
    saved = save_definition(
        tmp_path, Definition("a", "A", "y", datasets=(CLIENTS,), fields=(STATUT,)), create=False
    )
    assert (saved.datasets, saved.fields) == ((CLIENTS,), (STATUT,))
    found = [(f.level, f.message_code, f.args) for f in DefinitionRule().check(tmp_path)]
    assert found == [
        (
            "warning",
            "definition_dataset_missing",
            {"key": "a", "domain": "ventes", "dataset": "clients"},
        ),
        (
            "warning",
            "definition_field_missing",
            {"key": "a", "source": "crm", "asset": "clients.schema.yaml", "field": "statut_client"},
        ),
    ]


def test_rubriques_mal_formees_a_la_main(tmp_path: Path) -> None:
    (tmp_path / "definitions").mkdir()
    (tmp_path / "definitions/a.yaml").write_text(
        "cle: a\nterme: A\ndefinition: x\ndatasets:\n- ventes/clients\n"
    )
    (tmp_path / "definitions/b.yaml").write_text(
        "cle: b\nterme: B\ndefinition: x\nchamps:\n- source: crm\n  asset: clients.schema.yaml\n"
    )
    problems = [(p.path, p.code) for p in read_definitions(tmp_path).problems]
    assert problems == [
        ("definitions/a.yaml", "definition_datasets_invalid"),
        ("definitions/b.yaml", "definition_fields_invalid"),
    ]


# --- API -------------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, _files())
    return space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/definitions{rest}"


CLIENT_ACTIF: dict[str, Any] = {
    "key": "client-actif",
    "term": "Client actif",
    "text": "Client ayant commandé dans les 12 derniers mois.",
}
DATASET_BODY = {"domain": "ventes", "dataset": "clients"}
FIELD_BODY = {"source": "crm", "asset": "clients.schema.yaml", "field": "statut_client"}


async def test_rattacher_un_champ_d_asset(space: ApiSpace) -> None:
    """Critère 1 : la fiche de la définition montre le champ ; la curation (filtre par
    asset) montre « Client actif » sur ce champ."""
    created = await space.client.post(_url(space), json=CLIENT_ACTIF | {"fields": [FIELD_BODY]})
    assert created.status_code == 201, created.text
    assert created.json()["fields"] == [
        FIELD_BODY | {"asset_title": "Clients", "field_label": "Statut du client", "found": True}
    ]
    listed = await space.client.get(
        _url(space), params={"asset_source": "crm", "asset_path": "clients.schema.yaml"}
    )
    assert [(d["term"], d["cited_fields"]) for d in listed.json()["definitions"]] == [
        ("Client actif", ["statut_client"])
    ]
    other = await space.client.get(
        _url(space), params={"asset_source": "crm", "asset_path": "autre.schema.yaml"}
    )
    assert other.json()["definitions"] == []


async def test_rattacher_un_dataset_de_domaine(space: ApiSpace) -> None:
    """Critère 2 : la fiche du dataset de domaine (filtre par domaine) montre la définition."""
    created = await space.client.post(_url(space), json=CLIENT_ACTIF | {"datasets": [DATASET_BODY]})
    assert created.status_code == 201, created.text
    assert created.json()["datasets"] == [DATASET_BODY | {"domain_label": "Ventes", "found": True}]
    listed = await space.client.get(_url(space), params={"dataset_domain": "ventes"})
    assert [(d["term"], d["cited_datasets"]) for d in listed.json()["definitions"]] == [
        ("Client actif", ["clients"])
    ]
    assert (await space.client.get(_url(space), params={"dataset_domain": "rh"})).json()[
        "definitions"
    ] == []
    # Retiré : il disparaît.
    fields = {k: v for k, v in CLIENT_ACTIF.items() if k != "key"}
    removed = await space.client.put(_url(space, "/client-actif"), json=fields | {"datasets": []})
    assert removed.json()["datasets"] == []
    listed = await space.client.get(_url(space), params={"dataset_domain": "ventes"})
    assert listed.json()["definitions"] == []


async def test_cible_inconnue_refusee(space: ApiSpace) -> None:
    unknown = await space.client.post(
        _url(space), json=CLIENT_ACTIF | {"fields": [FIELD_BODY | {"field": "nope"}]}
    )
    assert unknown.status_code == 422
    assert unknown.json() == {
        "error": "definition_field_unknown",
        "error_args": {
            "key": "client-actif",
            "source": "crm",
            "asset": "clients.schema.yaml",
            "field": "nope",
        },
    }
    dataset = await space.client.post(
        _url(space), json=CLIENT_ACTIF | {"datasets": [{"domain": "ventes", "dataset": "x"}]}
    )
    assert (dataset.status_code, dataset.json()["error"]) == (422, "definition_dataset_unknown")


async def test_asset_supprime_avertissement_sans_blocage(app: FastAPI, space: ApiSpace) -> None:
    """Critère 3 : l'asset supprimé dans le brouillon : le champ est introuvable sur la
    fiche, avertissement à la validation, publication non bloquée."""
    created = await space.client.post(_url(space), json=CLIENT_ACTIF | {"fields": [FIELD_BODY]})
    assert created.status_code == 201, created.text
    await draft_write(app, space, ASSET, None)
    detail = (await space.client.get(_url(space, "/client-actif"))).json()
    assert [(f["field"], f["found"]) for f in detail["fields"]] == [("statut_client", False)]
    log = (await space.client.get(f"{space.base}/draft/validation")).json()
    entries = [
        (e["path"], e["message_code"], e["blocking"])
        for e in log["entries"]
        if e["rule"] == "definitions"
    ]
    assert entries == [("definitions/client-actif.yaml", "definition_field_missing", False)]
    await set_credential(app, space)
    published = await space.client.post(f"{space.base}/draft/publish", json={"comment": "x"})
    assert published.status_code == 200, published.text
    assert "champ: statut_client" in (forge_read(space, "definitions/client-actif.yaml") or "")


async def test_sans_lire_les_donnees_la_reference_seule(app: FastAPI, space: ApiSpace) -> None:
    """Sans `curation:read`, ni libellé ni existence des datasets et des champs."""
    forge_edit(
        space,
        {
            "definitions/client-actif.yaml": (
                "cle: client-actif\nterme: Client actif\ndefinition: x\n"
                "datasets:\n- domaine: ventes\n  dataset: clients\n"
                "champs:\n- source: crm\n  asset: clients.schema.yaml\n  champ: statut_client\n"
            )
        },
    )
    reader = await _as(app, "ana@example.org", ["spaces:read", "definitions:read"])
    try:
        detail = (await reader.get(_url(space, "/client-actif"))).json()
        assert detail["datasets"] == [DATASET_BODY | {"domain_label": "", "found": None}]
        assert detail["fields"] == [
            FIELD_BODY | {"asset_title": "", "field_label": "", "found": None}
        ]
    finally:
        await reader.aclose()


# --- On n'ajoute que ce qu'on peut lire (ticket 518727da) ------------------------------------

ABSENT_DATASET = DatasetRef("ventes", "inconnu")
ABSENT_FIELD = FieldRef("crm", "clients.schema.yaml", "iban")


def test_sans_lire_les_donnees_aucun_dataset_ni_champ_ne_s_ajoute(tmp_path: Path) -> None:
    """Le refus est le même que la cible existe ou non ; un lien déjà présent, renvoyé tel
    quel, n'est pas un ajout ; un lien se retire."""
    _seed(tmp_path)
    for dataset in (CLIENTS, ABSENT_DATASET):
        with pytest.raises(DefinitionError) as refused:
            save_definition(
                tmp_path, Definition("a", "A", "x", datasets=(dataset,)), create=True,
                reads_data=False,
            )  # fmt: skip
        assert refused.value.code == "forbidden", dataset
    for ref in (STATUT, ABSENT_FIELD):
        with pytest.raises(DefinitionError) as refused:
            save_definition(
                tmp_path, Definition("a", "A", "x", fields=(ref,)), create=True, reads_data=False
            )
        assert refused.value.code == "forbidden", ref
    assert not (tmp_path / "definitions/a.yaml").exists()

    cited = Definition("a", "A", "x", datasets=(CLIENTS,), fields=(STATUT,))
    save_definition(tmp_path, cited, create=True)
    # Les cibles déjà citées ont même disparu : gardées sans regarder si elles existent.
    (tmp_path / ASSET).unlink()
    kept = save_definition(
        tmp_path,
        Definition("a", "A", "y", datasets=(CLIENTS,), fields=(STATUT,)),
        create=False,
        reads_data=False,
    )
    assert (kept.text, kept.datasets, kept.fields) == ("y", (CLIENTS,), (STATUT,))
    with pytest.raises(DefinitionError) as added:
        save_definition(
            tmp_path,
            Definition("a", "A", "y", datasets=(CLIENTS,), fields=(STATUT, ABSENT_FIELD)),
            create=False,
            reads_data=False,
        )
    assert added.value.code == "forbidden"
    removed = save_definition(tmp_path, Definition("a", "A", "y"), create=False, reads_data=False)
    assert (removed.datasets, removed.fields) == ((), ())


async def test_sans_lire_les_donnees_ajouter_un_dataset_ou_un_champ_repond_403(
    app: FastAPI, space: ApiSpace
) -> None:
    forge_edit(
        space,
        {
            "definitions/publiee.yaml": (
                "cle: publiee\nterme: Publiée\ndefinition: x\n"
                "datasets:\n- domaine: ventes\n  dataset: clients\n"
                "champs:\n- source: crm\n  asset: clients.schema.yaml\n  champ: statut_client\n"
            )
        },
    )
    # Elle lit la cartographie, pas les données : chaque périmètre a son droit.
    writer = await _as(
        app,
        "ana@example.org",
        ["spaces:read", "definitions:read", "definitions:write", "cartographie:read"],
    )
    forbidden = (403, {"error": "forbidden", "error_args": {}})
    try:
        for links in (
            {"datasets": [DATASET_BODY]},
            {"datasets": [{"domain": "ventes", "dataset": "inconnu"}]},
            {"fields": [FIELD_BODY]},
            {"fields": [FIELD_BODY | {"field": "iban"}]},
        ):
            refused = await writer.post(_url(space), json=CLIENT_ACTIF | links)
            assert (refused.status_code, refused.json()) == forbidden, links
        fields = {"term": "Publiée", "text": "Nouveau texte."}
        cited = {"datasets": [DATASET_BODY], "fields": [FIELD_BODY]}
        kept = await writer.put(_url(space, "/publiee"), json=fields | cited)
        assert kept.status_code == 200, kept.text
        assert [f["found"] for f in kept.json()["fields"]] == [None]
        more = cited | {"fields": [FIELD_BODY, FIELD_BODY | {"field": "id"}]}
        added = await writer.put(_url(space, "/publiee"), json=fields | more)
        assert (added.status_code, added.json()) == forbidden
        removed = await writer.put(_url(space, "/publiee"), json=fields)
        assert removed.status_code == 200, removed.text
        assert (removed.json()["datasets"], removed.json()["fields"]) == ([], [])
    finally:
        await writer.aclose()


@pytest.mark.parametrize("form", LINK_FORMS)
def test_champ_d_asset_en_lien_symbolique_introuvable(tmp_path: Path, form: str) -> None:
    # Ticket e0083d39 : la fiche d'une définition lisait l'asset à travers le lien.
    tree = linked_assets(tmp_path, form)
    reader = DataReader(tree.root)
    assert reader.asset(LEAK_SOURCE, LEAK_NAME) is None
    entry = reader.field_entry(FieldRef(LEAK_SOURCE, LEAK_NAME, "mot_de_passe_serveur"))
    assert entry["found"] is False and LEAK_MARK not in str(entry)
    if has_plain(form):
        plain = reader.field_entry(FieldRef(PLAIN_SOURCE, PLAIN_NAME, "montant"))
        assert (plain["found"], plain["asset_title"]) == (True, "Commande")
    assert tree.intact()
