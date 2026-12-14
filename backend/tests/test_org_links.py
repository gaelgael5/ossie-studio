"""Code Apex d'un dépôt relié aux objets d'une org collectée à part (ticket 590c6db9).

Les règles (choix de l'org, pose et retrait des liens) se jouent sans base. Les critères
de bout en bout passent par le collecteur : un dépôt Git local (classes Apex et un objet
SFDX) et des orgs simulées (`tests/salesforce_org.py`), comme pour l'extracteur d'org.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.databases import salesforce
from ossie_studio.databases.salesforce import SalesforceSession
from ossie_studio.drafts.impacts import refs_in
from ossie_studio.models import GitSpace
from ossie_studio.parsers.base import OutputAction
from ossie_studio.parsers.conventions import dump_schema, load_schema
from ossie_studio.sources.code_contracts import _Components
from ossie_studio.sources.collect import CollectReport, SourceCollector, SourceMeta
from ossie_studio.sources.explorer import schema_refs
from ossie_studio.sources.explorer_detail import SpaceObjects
from ossie_studio.sources.manifest import ManifestError, manifest_from_mapping
from ossie_studio.sources.org_links import (
    NOTE_SOURCE,
    ORG_AMBIGUOUS,
    ORG_DECLARED_MISSING,
    ORG_DECLARED_NOT_SALESFORCE,
    OrgChoice,
    choose_org,
    db_relink_space,
    link_org_refs,
    org_targets,
)
from ossie_studio.sources.raw_store import db_delete_raw
from ossie_studio.sources.schema_resolve import resolve_source_schemas
from ossie_studio.sources.service import check_declared_org
from ossie_studio.sources.source_error import SourceError
from tests.draft_helpers import DraftCollector
from tests.salesforce_org import FakeOrg, full_org
from tests.salesforce_samples import SFDX_REPO
from tests.test_collect_service import _base_branch, _make_bare_with, _push, _stored
from tests.test_collect_service import setup as setup  # fixture réutilisée
from tests.test_salesforce_extractor import access_for
from tests.test_sources import _git_body
from tests.test_sources import branch as branch  # fixture réutilisée

# --- Règles, sans base -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("declared", "collected", "expected"),
    [
        # Critère 2 : aucune org.
        ("", {"depot": "git"}, OrgChoice(None, "", ())),
        # Critère 1 : une org, sans déclaration.
        ("", {"depot": "git", "prod": "salesforce"}, OrgChoice("prod", "", ("prod",))),
        # Critère 4 : deux orgs, sans déclaration — on ne devine pas.
        (
            "",
            {"prod": "salesforce", "recette": "salesforce"},
            OrgChoice(None, ORG_AMBIGUOUS, ("prod", "recette")),
        ),
        # Critère 3 : deux orgs, avec déclaration.
        (
            "recette",
            {"prod": "salesforce", "recette": "salesforce"},
            OrgChoice("recette", "", ("prod", "recette"), "recette"),
        ),
        # Critère 5 : une org, déclaration vers une autre source non collectée.
        (
            "recette",
            {"prod": "salesforce"},
            OrgChoice(None, ORG_DECLARED_MISSING, ("prod",), "recette"),
        ),
        # Critère 7 : la source déclarée n'est pas une org.
        (
            "depot",
            {"depot": "git", "prod": "salesforce"},
            OrgChoice(None, ORG_DECLARED_NOT_SALESFORCE, ("prod",), "depot"),
        ),
    ],
)
def test_choix_de_l_org(declared: str, collected: dict[str, str], expected: OrgChoice) -> None:
    assert choose_org(declared, collected) == expected


def _apex(title: str, props: dict[str, Any], **extra: Any) -> str:
    return dump_schema(
        {
            "$id": f"{title.lower()}.schema.yaml",
            "title": title,
            "x-language": "apex",
            "type": "object",
            "properties": props,
            **extra,
        }
    )


CLASS = _apex(
    "Lien",
    {
        "client": {"x-unresolved-type": "ACCOUNT"},
        "contacts": {"type": "array", "items": {"x-unresolved-type": "contact"}},
        "interne": {"x-unresolved-type": "Externe.Interne"},
        "perdu": {"x-unresolved-type": "Inconnu__c"},
    },
)
FUNCTIONS = dump_schema(
    {
        "functions": [
            {
                "name": "traiter",
                "parameters": [{"name": "c", "type": {"x-unresolved-type": "Account"}}],
            }
        ]
    }
)
ORG = org_targets(
    "prod", ["Account.schema.yaml", "Contact.schema.yaml", "manifest-salesforce.yaml"]
)


def _props(content: str) -> dict[str, Any]:
    data = load_schema(content)
    assert isinstance(data, dict)
    props: dict[str, Any] = data["properties"]
    return props


def test_reference_reliee_a_l_org_garde_le_nom_ecrit() -> None:
    files = {"lien.schema.yaml": CLASS, "lien.extend.yaml": FUNCTIONS}
    rewritten, count = link_org_refs(files, ORG)
    props = _props(rewritten["lien.schema.yaml"])
    assert props["client"] == {
        "$ref": "Account.schema.yaml",
        "x-ref-source": "prod",
        "x-unresolved-type": "ACCOUNT",
    }
    assert props["contacts"]["items"]["$ref"] == "Contact.schema.yaml"
    # Un nom qualifié ne vise jamais un objet d'org ; un objet absent de l'org reste.
    assert props["interne"] == {"x-unresolved-type": "Externe.Interne"}
    assert props["perdu"] == {"x-unresolved-type": "Inconnu__c"}
    # Les paramètres des méthodes de la classe se relient aussi.
    functions = load_schema(rewritten["lien.extend.yaml"])
    assert functions["functions"][0]["parameters"][0]["type"]["x-ref-source"] == "prod"
    assert (count.linked, count.added, count.removed) == (3, 3, 0)


def test_liens_recalcules_sans_changement_rien_n_est_reecrit() -> None:
    files = {"lien.schema.yaml": CLASS, "lien.extend.yaml": FUNCTIONS}
    linked, _ = link_org_refs(files, ORG)
    again, count = link_org_refs({**files, **linked}, ORG)
    assert again == {}
    assert (count.linked, count.added, count.removed) == (3, 0, 0)


def test_sans_org_les_liens_se_defont_a_l_identique() -> None:
    """Critère 9 et déterminisme : l'org partie, le schéma redevient celui du parseur."""
    files = {"lien.schema.yaml": CLASS, "lien.extend.yaml": FUNCTIONS}
    linked, _ = link_org_refs(files, ORG)
    undone, count = link_org_refs(linked, None)
    assert undone == files
    assert (count.linked, count.added, count.removed) == (0, 0, 3)


def test_objet_disparu_de_l_org_ou_autre_org() -> None:
    linked, _ = link_org_refs({"lien.schema.yaml": CLASS}, ORG)
    # L'objet `Contact` a quitté l'org : son lien seul se défait.
    smaller = org_targets("prod", ["Account.schema.yaml"])
    rewritten, _ = link_org_refs(linked, smaller)
    props = _props(rewritten["lien.schema.yaml"])
    assert props["contacts"]["items"] == {"x-unresolved-type": "contact"}
    assert props["client"]["x-ref-source"] == "prod"
    # Autre org déclarée : plus aucun lien vers l'ancienne.
    other = org_targets("recette", ["Account.schema.yaml", "Contact.schema.yaml"])
    moved, count = link_org_refs(linked, other)
    assert "prod" not in moved["lien.schema.yaml"]
    assert (count.added, count.removed) == (2, 2)


def test_seul_le_code_apex_vise_une_org() -> None:
    csharp = dump_schema(
        {
            "title": "Client",
            "x-language": "csharp",
            "properties": {"compte": {"x-unresolved-type": "Account"}},
        }
    )
    assert link_org_refs({"client.schema.yaml": csharp}, ORG) == ({}, link_org_refs({}, ORG)[1])


def test_noms_d_org_ambigus_sans_la_casse_ne_visent_rien() -> None:
    targets = org_targets("prod", ["Account.schema.yaml", "ACCOUNT.schema.yaml"])
    assert targets.find("account") is None


def test_la_meme_source_passe_d_abord() -> None:
    """Un objet SFDX ajouté au dépôt prend le lien que l'org tenait."""
    linked, _ = link_org_refs({"lien.schema.yaml": CLASS}, ORG)
    sfdx = dump_schema({"$id": "Account.schema.yaml", "title": "Account", "type": "object"})
    resolved, _count = resolve_source_schemas(
        linked, [OutputAction(path="Account.schema.yaml", content=sfdx)], []
    )
    by_path = {a.path: a.content for a in resolved}
    client = _props(by_path["lien.schema.yaml"])["client"]
    assert client == {"$ref": "Account.schema.yaml"}


def test_lecteurs_suivent_la_source_du_lien() -> None:
    """Explorateur : la cible est cherchée dans la source que nomme le lien, jamais dans
    une source homonyme ; validation des assets : l'asset de cette source-là."""
    linked, _ = link_org_refs({"lien.schema.yaml": CLASS}, ORG)
    data = load_schema(linked["lien.schema.yaml"])
    refs = {r.field: r for r in schema_refs(data)}
    assert (refs["client"].target, refs["client"].source) == ("Account.schema.yaml", "prod")
    assert refs["perdu"].external and refs["perdu"].source == ""
    assert "../../prod/assets/Account.schema.yaml" in set(refs_in(data))
    # Contrat OpenAPI reconstruit du code : l'objet de l'org n'y est pas ; il reste le type
    # nommé, comme avant le lien, sans compter parmi les schémas manquants.
    components = _Components(final=linked)
    client = components.convert(data["properties"]["client"])
    assert client == {"x-unresolved-type": "ACCOUNT"}
    assert components.missing == set()


def test_manifeste_git_declaration_de_l_org() -> None:
    base = {
        "version": 2,
        "slug": "depot",
        "label": "Dépôt",
        "type": "git",
        "connection": "gh",
        "parameters": {"repository": "o/r", "branch": "main", "parsers": ["apex"]},
    }
    declared = {**base, "parameters": {**base["parameters"], "salesforce_org": "prod"}}  # type: ignore[dict-item]
    assert manifest_from_mapping(declared).parameters["salesforce_org"] == "prod"
    wrong = {**base, "parameters": {**base["parameters"], "salesforce_org": "Pas un slug"}}  # type: ignore[dict-item]
    with pytest.raises(ManifestError) as exc:
        manifest_from_mapping(wrong)
    assert exc.value.fields == ["salesforce_org_invalid"]


def test_declaration_controlee_a_l_enregistrement(tmp_path: Path) -> None:
    """Critère 7 : la source nommée doit exister dans la vue et être une org."""

    def write(slug: str, kind: str, **parameters: object) -> None:
        folder = tmp_path / "sources" / slug
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "manifest.yaml").write_text(
            dump_schema(
                {
                    "version": 2,
                    "slug": slug,
                    "label": slug,
                    "type": kind,
                    "connection": "c",
                    "parameters": parameters,
                }
            ),
            encoding="utf-8",
        )

    write("prod", "salesforce")
    write("autre", "git", repository="o/r", branch="main", parsers=["apex"])

    def manifest(org: str) -> Any:
        return manifest_from_mapping(
            {
                "version": 2,
                "slug": "depot",
                "label": "Dépôt",
                "type": "git",
                "connection": "gh",
                "parameters": {
                    "repository": "o/r",
                    "branch": "main",
                    "parsers": ["apex"],
                    "salesforce_org": org,
                },
            }
        )

    check_declared_org(tmp_path, manifest("prod"))
    for org, field in (
        ("absente", "salesforce_org_unknown"),
        ("autre", "salesforce_org_not_salesforce"),
    ):
        with pytest.raises(SourceError) as exc:
            check_declared_org(tmp_path, manifest(org))
        assert (exc.value.code, exc.value.args_dict) == (
            "invalid_request",
            {"fields": [field], "org": org},
        )


# --- Par le collecteur : dépôt Git, orgs simulées, base ------------------------------------

FOLDER = "force-app/main/default"
# Le dépôt décrit `Facture__c` (SFDX) mais pas `Account` ni `Contact` : ceux-là sont à l'org.
LIEN = """public class Lien {
    public ACCOUNT client;
    public Facture__c facture;
    public List<Contact> contacts;
    public Inconnu__c perdu;
    public void traiter(Account compte) {}
}
"""
REPO = {
    **{
        path: data.decode("utf-8")
        for path, data in SFDX_REPO.items()
        if path.startswith(f"{FOLDER}/objects/Facture__c/")
        or path.startswith(f"{FOLDER}/globalValueSets/")
        or path == "sfdx-project.json"
    },
    f"{FOLDER}/classes/Lien.cls": LIEN,
}
GIT = "depot"


@pytest.fixture
def plug(monkeypatch: pytest.MonkeyPatch) -> Callable[[FakeOrg], FakeOrg]:
    def _plug(org: FakeOrg) -> FakeOrg:
        monkeypatch.setattr(salesforce, "transport", org.transport())
        return org

    return _plug


async def _collect_git(
    collector: SourceCollector, space: GitSpace, url: str, **parameters: object
) -> CollectReport:
    return await collector.collect(
        workdir=None,
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug=GIT,
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
        author_email="a@a",
        force=False,
        source_meta=SourceMeta(
            "Dépôt", "git", "gh", {"repository": "o/r", "branch": "main", **parameters}
        ),
    )


async def _collect_org(
    collector: SourceCollector, space: GitSpace, slug: str, org: FakeOrg
) -> CollectReport:
    return await collector.collect_salesforce(
        workdir=None,
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug=slug,
        session=SalesforceSession(access_for(org)),
        reserve_percent=10,
        record_type_values=True,
        author_email="a@a",
        force=False,
        source_meta=SourceMeta(slug, "salesforce", slug, {}),
    )


async def _lien(collector: SourceCollector, space: GitSpace) -> dict[str, Any]:
    return _props((await _stored(collector, space, GIT))["lien.schema.yaml"])


def _link(prop: dict[str, Any]) -> tuple[Any, Any, Any]:
    """($ref, x-ref-source, x-unresolved-type) d'une propriété lue dans raw."""
    return (prop.get("$ref"), prop.get("x-ref-source"), prop.get("x-unresolved-type"))


def _notes(report: CollectReport) -> list[tuple[str, str, str]]:
    return [(n.source, n.cause, n.detail) for n in report.notes]


async def test_une_org_sans_declaration_puis_collecte_repetee(
    setup: tuple[DraftCollector, GitSpace, Path, Path], plug: Callable[[FakeOrg], FakeOrg]
) -> None:
    """Critères 1 et 10."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    await _collect_org(collector, space, "prod", plug(full_org()))
    url, _ = _make_bare_with(tmp_path, "depot", REPO)
    report = await _collect_git(collector, space, url)
    assert _notes(report) == []
    props = await _lien(collector, space)
    assert _link(props["client"]) == ("Account.schema.yaml", "prod", "ACCOUNT")
    assert _link(props["contacts"]["items"]) == ("Contact.schema.yaml", "prod", "Contact")
    # L'objet décrit par le dépôt reste relié au dépôt.
    assert _link(props["facture"]) == ("Facture__c.schema.yaml", None, None)
    assert _link(props["perdu"]) == (None, None, "Inconnu__c")
    stored = await _stored(collector, space, GIT)
    functions = load_schema(stored["lien.extend.yaml"])
    assert "prod" in str(functions)
    # Collecte répétée sans changement : rien n'est réécrit, dans aucune des sources.
    org_before = await _stored(collector, space, "prod")
    again = await _collect_git(collector, space, url)
    assert (again.added, again.modified, again.deleted) == (0, 0, 0)
    assert await _stored(collector, space, GIT) == stored
    await _collect_org(collector, space, "prod", plug(full_org()))
    assert await _stored(collector, space, GIT) == stored
    assert await _stored(collector, space, "prod") == org_before


async def test_aucune_org_comportement_inchange(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    """Critère 2."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "depot", REPO)
    report = await _collect_git(collector, space, url)
    assert _notes(report) == []
    props = await _lien(collector, space)
    assert _link(props["client"]) == (None, None, "ACCOUNT")
    assert "x-ref-source" not in str(await _stored(collector, space, GIT))


async def test_ordre_des_collectes_et_passage_a_deux_orgs(
    setup: tuple[DraftCollector, GitSpace, Path, Path], plug: Callable[[FakeOrg], FakeOrg]
) -> None:
    """Critères 8, 6, 3 et 9 : l'org collectée après le dépôt pose le lien ; une deuxième
    org le retire en le disant ; la déclaration choisit ; l'org déclarée retirée de l'espace
    ne laisse aucun lien, et le compte rendu le dit."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(tmp_path, "depot", REPO)
    await _collect_git(collector, space, url)
    assert _link((await _lien(collector, space))["client"]) == (None, None, "ACCOUNT")

    # Critère 8 : c'est la collecte de l'org qui pose le lien, sans recollecter le dépôt.
    first = await _collect_org(collector, space, "prod", plug(full_org()))
    assert _notes(first) == []
    assert (await _lien(collector, space))["client"]["x-ref-source"] == "prod"

    # Critère 6 : une deuxième org sans déclaration retire les liens, et le dit.
    second = await _collect_org(collector, space, "recette", plug(full_org()))
    assert _notes(second) == [(GIT, ORG_AMBIGUOUS, "prod, recette")]
    assert _link((await _lien(collector, space))["client"]) == (None, None, "ACCOUNT")
    report = await _collect_git(collector, space, url)
    assert _notes(report) == [(NOTE_SOURCE, ORG_AMBIGUOUS, "prod, recette")]

    # Critère 3 : avec la déclaration, l'org déclarée, jamais l'autre.
    report = await _collect_git(collector, space, url, salesforce_org="recette")
    assert _notes(report) == []
    assert (await _lien(collector, space))["client"]["x-ref-source"] == "recette"
    assert "prod" not in (await _stored(collector, space, GIT))["lien.schema.yaml"]
    # Une collecte de l'autre org ne change rien : la déclaration en vigueur est inscrite.
    await _collect_org(collector, space, "prod", plug(full_org()))
    assert (await _lien(collector, space))["client"]["x-ref-source"] == "recette"

    # Critère 9 : l'org déclarée retirée de l'espace, plus de lien ; puis l'avertissement.
    async with collector._pool.acquire() as conn:
        await db_delete_raw(conn, space.id, "recette")
        relinked = await db_relink_space(conn, space.id)
    # Le champ, la liste et le paramètre de la méthode.
    assert [(r.source, r.count.removed) for r in relinked] == [(GIT, 3)]
    assert _link((await _lien(collector, space))["client"]) == (None, None, "ACCOUNT")
    report = await _collect_git(collector, space, url, salesforce_org="recette")
    assert _notes(report) == [(NOTE_SOURCE, ORG_DECLARED_MISSING, "recette")]

    # Le dépôt décrit maintenant `Account` : la même source passe d'abord.
    (work / f"{FOLDER}/objects/Account/fields").mkdir(parents=True)
    (work / f"{FOLDER}/objects/Account/fields/Code_client__c.field-meta.xml").write_text(
        SFDX_REPO[f"{FOLDER}/objects/Account/fields/Code_client__c.field-meta.xml"].decode(),
        encoding="utf-8",
    )
    _push(work)
    await _collect_git(collector, space, url)
    client = (await _lien(collector, space))["client"]
    assert _link(client) == ("Account.schema.yaml", None, None)


async def test_declaration_refusee_a_l_enregistrement(
    branch: tuple[AsyncClient, str, str, str], app: FastAPI
) -> None:
    """Critères 7 et 12 : par l'écran (droit de modifier la source), refus nommé."""
    del app
    client, space_id, branch_id, connection_id = branch
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    params = {"repository": "octocat/r0", "branch": "main"}
    unknown = await client.post(
        base, json=_git_body(connection_id, parameters={**params, "salesforce_org": "absente"})
    )
    assert unknown.status_code == 400, unknown.text
    assert unknown.json()["error_args"] == {"fields": ["salesforce_org_unknown"], "org": "absente"}
    created = await client.post(base, json=_git_body(connection_id, slug="autre"))
    assert created.status_code == 201, created.text
    declared = await client.post(
        base, json=_git_body(connection_id, parameters={**params, "salesforce_org": "autre"})
    )
    assert declared.status_code == 400
    assert declared.json()["error_args"]["fields"] == ["salesforce_org_not_salesforce"]
    # Rien n'a été écrit : la source refusée n'est pas déclarée.
    listed = (await client.get(base)).json()["sources"]
    assert [s["slug"] for s in listed] == ["autre"]
    # Modifier une source pour lui donner une org inexistante : refusé de même.
    update = await client.put(
        f"{base}/autre",
        json={
            "label": "Autre",
            "connection": connection_id,
            "parameters": {**params, "parsers": ["jsonschema-demo"], "salesforce_org": "absente"},
        },
    )
    assert update.status_code == 400
    assert update.json()["error_args"]["fields"] == ["salesforce_org_unknown"]


def test_explorateur_la_cible_dans_la_source_nommee() -> None:
    """Deux orgs portent `Account` : le lien ouvre celui de l'org nommée ; sans elle dans
    l'espace vu, aucune cible (rien que la personne ne verrait autrement)."""
    from ossie_studio.sources.explorer import ExplorerObject, SourceEntries

    def entries(slug: str) -> SourceEntries:
        obj = ExplorerObject(
            file="Account.schema.yaml",
            title="Account",
            kind="sobject",
            fields=0,
            origin="",
            parser="salesforce",
            badges=(),
            excluded_by="",
            schema_id="Account.schema.yaml",
        )
        return SourceEntries(slug, slug, "salesforce", "", True, [obj], [])

    space = SpaceObjects([entries("prod"), entries("recette")], "kind")
    found = space.by_ref("Account.schema.yaml", GIT, "recette")
    assert found is not None and found.slug == "recette"
    assert space.by_ref("Account.schema.yaml", GIT, "absente") is None
    # Sans source nommée : deux candidates, pas de flèche (règle d'avant).
    assert space.by_ref("Account.schema.yaml", GIT) is None
