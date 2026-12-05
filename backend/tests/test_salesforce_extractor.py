"""Extracteur d'org Salesforce (ticket 8ee7db0e).

Aucune org réelle : les réponses de Salesforce sont simulées (`tests/salesforce_org.py`,
jeu d'essai `tests/salesforce_samples.py`). Schémas attendus (tests d'or) :
`tests/fixtures/salesforce/org/`. Ce que ces tests ne prouvent pas — le comportement
d'une vraie org — est listé dans le ticket, sous « non vérifié ».

Les tests de lecture et de transformation n'ont besoin ni de base ni d'application :
ils jouent la lecture de l'org puis l'extracteur sur un `raw` en mémoire, comme le
fait `SourceCollector.collect_salesforce`. Les tests de bout en bout (collecteur, API)
sont plus bas.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.databases import salesforce
from ossie_studio.databases.base import DbEngineError
from ossie_studio.databases.salesforce import (
    MODE_CLIENT,
    MODE_USER,
    QUOTA_EXHAUSTED,
    TOKEN_REVOKED,
    SalesforceSession,
    SfAccess,
)
from ossie_studio.models import GitSpace
from ossie_studio.parsers.base import (
    STATUT_EN_ATTENTE,
    STATUT_ERREUR,
    STATUT_INCHANGE,
    STATUT_TRAITE,
    FileRow,
    PluginContext,
    PluginResult,
)
from ossie_studio.parsers.conventions import dump_schema, load_schema, validate_schema
from ossie_studio.parsers.salesforce_format import common_part, object_to_source
from ossie_studio.sources.collect import CollectionError, CollectReport, SourceCollector
from ossie_studio.sources.collect_core import checksum, parse_tech_manifest, schema_index_name
from ossie_studio.sources.explorer import ExplorerObject, SourceEntries, object_folder
from ossie_studio.sources.manifest import ManifestError, manifest_from_mapping
from ossie_studio.sources.salesforce_extract import (
    EXTRACTOR_ID,
    SalesforceExtractor,
    extractor_version,
)
from ossie_studio.sources.salesforce_org import (
    COMPOSITE_UNAVAILABLE,
    DESCRIBE_REFUSED,
    DESCRIPTIONS_UNREAD,
    ORG,
    QUOTA_RESERVED,
    QUOTA_UNKNOWN,
    RECORD_TYPE_VALUES_UNREAD,
    OrgNote,
    OrgRead,
    OrgReader,
)
from tests.conftest import db_fetchval
from tests.draft_helpers import DraftCollector
from tests.salesforce_org import CLIENT_ID, CLIENT_SECRET, DOMAIN, FakeOrg, big_org, full_org
from tests.salesforce_samples import api_field
from tests.test_collect_service import _base_branch, _stored
from tests.test_collect_service import setup as setup  # fixture réutilisée
from tests.test_salesforce_connections import (
    _connect_user,
    _create_technical,
    _listed,
    _secret,
)
from tests.test_sources import branch as branch  # fixture réutilisée

GOLDEN = Path(__file__).parent / "fixtures" / "salesforce" / "org"
SFDX_GOLDEN = Path(__file__).parent / "fixtures" / "salesforce" / "sfdx"
INDEX = schema_index_name(EXTRACTOR_ID)
OBJECTS = [
    "Account",
    "AccountHistory",
    "Contact",
    "Facture__Share",
    "Facture__c",
    "Task",
    "User",
]
REFRESH_TOKEN = "5Aep861-REFRESH-0-b7c4e1"


class Raw:
    """`raw/` d'une source, en mémoire : ce que la collecte y a laissé."""

    def __init__(self) -> None:
        self.files: dict[str, str] = {}

    def read_index(self, name: str) -> str | None:
        return self.files.get(name)

    def read_output(self, path: str) -> str | None:
        return self.files.get(path)

    def list_outputs(self) -> dict[str, str]:
        return dict(self.files)

    def find_schema(self, name: str) -> str | None:
        return None


@contextmanager
def plugged(org: FakeOrg) -> Iterator[None]:
    """Branche l'org simulée à la place du réseau, le temps d'une lecture."""
    previous = salesforce.transport
    salesforce.transport = org.transport()
    try:
        yield
    finally:
        salesforce.transport = previous


def access_for(org: FakeOrg, *, mode: str = MODE_CLIENT, version: str = "68.0") -> SfAccess:
    refresh = ""
    if mode == MODE_USER:
        # Une connexion utilisateur déjà faite : Salesforce connaît son jeton.
        org.refresh_tokens.add(REFRESH_TOKEN)
        refresh = REFRESH_TOKEN
    return SfAccess(
        domain=DOMAIN,
        client_id=CLIENT_ID,
        mode=mode,
        client_secret=CLIENT_SECRET,
        refresh_token=refresh,
        api_version=version,
    )


def read_org(
    org: FakeOrg,
    *,
    known: set[str] | None = None,
    reserve: int = 10,
    values: bool = True,
    mode: str = MODE_CLIENT,
    version: str = "68.0",
) -> OrgRead:
    """Une lecture de l'org par une session neuve."""
    access = access_for(org, mode=mode, version=version)

    async def run() -> OrgRead:
        async with SalesforceSession(access) as session:
            return await OrgReader(
                session, known=known or set(), reserve_percent=reserve, record_type_values=values
            ).read()

    with plugged(org):
        return asyncio.run(run())


def collect(
    raw: Raw, org: FakeOrg, *, force: bool = False, **options: Any
) -> tuple[OrgRead, PluginResult]:
    """Une collecte, comme `SourceCollector.collect_salesforce` : les objets déjà au
    manifeste technique sont lus les derniers, ceux qui n'ont pas pu être lus gardent
    leur schéma, les actions de l'extracteur sont appliquées à `raw`."""
    index = raw.read_index(INDEX)
    known = set(parse_tech_manifest(index).entries) if index else set()
    read = read_org(org, known=known, **options)
    contents = {name: object_to_source(obj) for name, obj in read.objects.items()}
    plugin = SalesforceExtractor(read.api_version, keep={*read.pending, *read.failed})
    context = PluginContext(
        files=[FileRow(path=p, crc=checksum(d)) for p, d in sorted(contents.items())],
        contents=contents,
        raw=raw,
        params={},
        force=force,
        branch="main",
    )
    result = plugin.run(context)
    for action in result.writes:
        raw.files[action.path] = action.content
    for path in result.deletes:
        raw.files.pop(path, None)
    return read, result


def schemas(raw: Raw) -> dict[str, str]:
    return {p: c for p, c in raw.files.items() if p.endswith(".schema.yaml")}


def written(result: PluginResult) -> list[str]:
    return sorted(a.path for a in result.writes if a.path != INDEX)


def api_paths(org: FakeOrg) -> list[tuple[str, str]]:
    """Les appels reçus par l'org, hors demande de jeton : (méthode, chemin)."""
    return [
        (request.method, request.url.path)
        for request in org.requests
        if request.url.path != "/services/oauth2/token"
    ]


# --- Critère 1 : tests d'or, validateur ---------------------------------------------------


def test_schemas_attendus_de_l_org_d_exemple() -> None:
    raw = Raw()
    read, result = collect(raw, full_org())
    assert result.errors == []
    assert read.notes == []
    assert (result.added, result.modified, result.deleted) == (7, 0, 0)
    expected = {p.name: p.read_text(encoding="utf-8") for p in sorted(GOLDEN.glob("*.yaml"))}
    assert sorted(expected) == [f"{name}.schema.yaml" for name in OBJECTS]
    assert schemas(raw) == expected
    for text in expected.values():
        validate_schema(load_schema(text))


def test_ce_que_l_org_d_exemple_couvre() -> None:
    raw = Raw()
    collect(raw, full_org())
    read = {name.removesuffix(".schema.yaml"): load_schema(t) for name, t in schemas(raw).items()}
    # Les trois familles : personnalisé, standard, technique.
    assert {name: s["x-sf-family"] for name, s in read.items()} == {
        "Account": "standard",
        "AccountHistory": "technical",
        "Contact": "standard",
        "Facture__Share": "technical",
        "Facture__c": "custom",
        "Task": "standard",
        "User": "standard",
    }
    # La voie org décrit les objets en entier : jamais « partiel ».
    assert all("x-sf-partial" not in s for s in read.values())
    facture = read["Facture__c"]["properties"]
    # Master-detail : obligatoire, suppression en cascade ; relation enfant nommée
    # par le parent (lue dans la description d'`Account`).
    assert facture["Compte__c"]["x-sf-type"] == "master-detail"
    assert facture["Compte__c"]["x-references"] == {"table": "Account", "column": "Id"}
    assert facture["Compte__c"]["x-sf-on-delete"] == "cascade"
    assert facture["Compte__c"]["x-sf-relationship-name"] == "Factures__r"
    assert "Compte__c" in read["Facture__c"]["required"]
    # Lookup.
    assert facture["Contact__c"]["x-sf-type"] == "lookup"
    assert facture["Contact__c"]["x-references"] == {"table": "Contact", "column": "Id"}
    assert facture["Contact__c"]["x-sf-on-delete"] == "set-null"
    # Polymorphe : plusieurs objets visés ; relation enfant nommée par un objet lu.
    what = read["Task"]["properties"]["WhatId"]
    assert what["x-references"] == [
        {"table": "Account", "column": "Id"},
        {"table": "Facture__c", "column": "Id"},
    ]
    assert what["x-sf-relationship-name"] == "Tasks"
    share = read["Facture__Share"]["properties"]["UserOrGroupId"]
    assert [target["table"] for target in share["x-references"]] == ["Group", "User"]
    # Picklist dépendante : champ de contrôle, et valeurs de contrôle par valeur.
    assert facture["Motif__c"]["x-sf-controlling-field"] == "Statut__c"
    assert facture["Motif__c"]["x-sf-values"][1] == {
        "controllingValues": ["Annulee"],
        "label": "Doublon",
        "value": "Doublon",
    }
    # Champ formule.
    assert facture["Total_TTC__c"]["x-sf-formula"] == "Montant__c * 1.2"
    assert facture["Total_TTC__c"]["readOnly"] is True
    # Record types, avec leurs valeurs de picklist autorisées (Tooling API).
    record_types = {r["name"]: r for r in read["Facture__c"]["x-sf-record-types"]}
    assert sorted(record_types) == ["Avoir", "Standard"]
    assert record_types["Avoir"]["picklists"]["Statut__c"] == {
        "default": "Brouillon",
        "values": ["Brouillon", "Emise"],
    }
    # Descriptions : `describe` ne les porte pas, la Tooling API les donne.
    assert read["Facture__c"]["description"] == "Facture émise à un client."
    assert facture["Montant__c"]["description"] == "Montant de la facture avant taxes."
    account = read["Account"]["properties"]
    assert account["Code_client__c"]["description"] == "Code du client dans la comptabilité."
    # Objet technique : un type sans équivalent JSON garde son nom, sans `type` inventé.
    old_value = read["AccountHistory"]["properties"]["OldValue"]
    assert old_value["x-sf-type"] == "anytype" and "type" not in old_value


def test_manifeste_technique_source_et_version_d_api() -> None:
    raw = Raw()
    collect(raw, full_org())
    manifest = parse_tech_manifest(raw.files[INDEX])
    # Version de l'extracteur, du format et de l'API de la connexion.
    assert extractor_version("68.0") == "1.0-format1-api68.0"
    assert manifest.parsers == {EXTRACTOR_ID: "1.0-format1-api68.0"}
    # `source` vaut le nom d'API de l'objet ; une destination par objet.
    assert sorted(manifest.entries) == OBJECTS
    assert manifest.entries["Facture__c"].destinations == ["Facture__c.schema.yaml"]
    assert all(entry.parser == EXTRACTOR_ID for entry in manifest.entries.values())


def test_checksum_sur_la_description_normalisee() -> None:
    """Le checksum ne dépend ni de l'ordre des champs dans la réponse, ni des adresses,
    ni de ce que le format ne porte pas."""
    raw = Raw()
    collect(raw, full_org())
    before = dict(raw.files)
    org = full_org()
    facture = org.describes["Facture__c"]
    facture["fields"].reverse()
    facture["urls"] = {"sobject": "/services/data/v99.0/sobjects/Facture__c"}
    facture["searchable"] = not facture.get("searchable", False)
    facture["recordTypeInfos"].reverse()
    _, result = collect(raw, org)
    assert written(result) == []
    assert (result.read, result.unchanged) == (0, 7)
    assert raw.files == before


# --- Critère 2 : collecte incrémentale ---------------------------------------------------------


def test_collecte_repetee_sans_changement() -> None:
    raw = Raw()
    collect(raw, full_org())
    before = dict(raw.files)
    _, result = collect(raw, full_org())
    assert written(result) == []
    assert (result.read, result.added, result.modified, result.deleted) == (0, 0, 0, 0)
    assert result.unchanged == 7
    assert set(result.statuses.values()) == {STATUT_INCHANGE}
    assert raw.files == before


def test_un_champ_ajoute_retransforme_son_objet_seul() -> None:
    raw = Raw()
    collect(raw, full_org())
    before = dict(raw.files)
    org = full_org()
    org.describes["Contact"]["fields"].append(
        api_field("Fonction__c", "string", "Fonction", length=80)
    )
    _, result = collect(raw, org)
    assert written(result) == ["Contact.schema.yaml"]
    assert (result.read, result.added, result.modified, result.deleted) == (1, 0, 1, 0)
    assert result.unchanged == 6
    assert result.statuses["Contact"] == STATUT_TRAITE
    assert "Fonction__c" in load_schema(raw.files["Contact.schema.yaml"])["properties"]
    changed = {p for p in raw.files if raw.files[p] != before.get(p)}
    assert changed == {"Contact.schema.yaml", INDEX}


def test_un_objet_supprime_perd_son_schema() -> None:
    raw = Raw()
    collect(raw, full_org())
    org = full_org()
    del org.describes["Task"]
    org.sobjects = [entry for entry in org.sobjects if entry["name"] != "Task"]
    read, result = collect(raw, org)
    assert "Task" not in read.listed
    assert result.deletes == ["Task.schema.yaml"]
    assert result.deleted == 1
    assert "Task.schema.yaml" not in raw.files
    assert "Task" not in parse_tech_manifest(raw.files[INDEX]).entries
    # Les parents ne nomment plus de relation vers l'objet disparu : rien d'autre ne bouge
    # que ce qui le citait.
    assert sorted(schemas(raw)) == [f"{n}.schema.yaml" for n in OBJECTS if n != "Task"]


def test_changement_de_version_d_api_retransforme_tout() -> None:
    raw = Raw()
    collect(raw, full_org())
    _, result = collect(raw, full_org(), version="67.0")
    assert result.read == 7
    assert parse_tech_manifest(raw.files[INDEX]).parsers == {EXTRACTOR_ID: "1.0-format1-api67.0"}
    # Même contenu : les schémas sont relus, pas réécrits différemment.
    assert (result.added, result.deleted) == (0, 0)
    _, again = collect(raw, full_org(), version="67.0")
    assert again.read == 0


def test_collecte_forcee_retransforme_tout() -> None:
    raw = Raw()
    collect(raw, full_org())
    _, result = collect(raw, full_org(), force=True)
    assert result.read == 7


def test_changement_de_version_pendant_un_arret_sur_quota() -> None:
    """La version d'API change et le quota ne laisse relire qu'une partie de l'org : les
    objets non relus gardent leur schéma, et sont retransformés quand ils sont relus."""
    raw = Raw()
    collect(raw, big_org(60))
    # Un seul groupe de 25 passe, à la nouvelle version.
    read, result = collect(raw, big_org(60, used=896, limit=1000), version="67.0")
    assert len(read.objects) == 25 and result.read == 25
    assert len(schemas(raw)) == 60
    assert parse_tech_manifest(raw.files[INDEX]).parsers == {EXTRACTOR_ID: "1.0-format1-api67.0"}
    # Le quota revenu : les 35 autres sont retransformés, les 25 déjà faits ne le sont pas.
    _, result = collect(raw, big_org(60), version="67.0")
    assert (result.read, result.unchanged) == (35, 25)
    _, result = collect(raw, big_org(60), version="67.0")
    assert (result.read, result.unchanged) == (0, 60)


# --- Critère 3 : même fichier que le parseur SFDX pour la partie commune -----------------------


@pytest.mark.parametrize("name", ["Facture__c", "Account"])
def test_partie_commune_identique_a_celle_du_parseur_sfdx(name: str) -> None:
    """L'objet collecté dans l'org et le même objet lu dans le dépôt SFDX d'essai
    (schémas d'or du parseur `sfdx`) : partie commune identique, octet pour octet."""
    raw = Raw()
    collect(raw, full_org())
    from_org = load_schema(raw.files[f"{name}.schema.yaml"])
    from_repo = load_schema((SFDX_GOLDEN / f"{name}.schema.yaml").read_text(encoding="utf-8"))
    assert dump_schema(common_part(from_org)) == dump_schema(common_part(from_repo))
    assert common_part(from_org)["properties"], "la partie commune ne doit pas être vide"


# --- Regroupement des appels, usage du quota ---------------------------------------------------


def test_nombre_d_appels_de_l_org_d_exemple() -> None:
    org = full_org()
    read = read_org(org)
    # Liste des objets, deux requêtes de descriptions, un groupe de descriptions, un
    # groupe de record types : cinq appels pour huit objets.
    assert read.calls == org.api_calls == 5
    assert (read.used, read.limit) == (125, 15000)
    assert read.usage() == {
        "calls": 5,
        "used": 125,
        "limit": 15000,
        "remaining": 14875,
        "reserve_percent": 10,
        "stopped": False,
        "refused": False,
        "pending": 0,
    }


def test_les_descriptions_sont_groupees_par_25() -> None:
    org = big_org(60)
    read = read_org(org)
    assert len(read.objects) == 60
    composite = [path for method, path in api_paths(org) if path.endswith("/composite")]
    assert len(composite) == 3
    # 1 liste + 2 requêtes de descriptions + 3 groupes : 6 appels pour 60 objets.
    assert read.calls == 6
    assert len(org.subrequests) == 60


# --- Critère 4 : quota proche de l'épuisement --------------------------------------------------


def test_arret_sous_le_seuil_puis_reprise() -> None:
    raw = Raw()
    # 1 000 appels par jour, 895 déjà pris : il en reste 105, la réserve est de 100.
    org = big_org(60, used=895, limit=1000)
    read, result = collect(raw, org)
    assert read.stopped is True and read.refused is False
    # Arrêt après deux groupes : 50 objets lus et écrits, 10 en attente.
    assert len(read.objects) == 50
    assert read.pending == [f"Lot{index:03d}__c" for index in range(51, 61)]
    assert read.failed == {}
    assert (read.used, read.limit) == (900, 1000)
    assert read.usage()["remaining"] == 100
    assert read.usage()["pending"] == 10
    assert len(schemas(raw)) == 50
    assert result.added == 50
    # Ce qui est écrit est cohérent : le manifeste technique dit exactement ce qui est là.
    assert sorted(parse_tech_manifest(raw.files[INDEX]).entries) == sorted(read.objects)

    # Le lendemain, le quota est revenu : les objets jamais collectés passent d'abord.
    org = big_org(60, used=0, limit=1000)
    read, result = collect(raw, org)
    assert read.stopped is False
    first = [url.rsplit("/", 2)[1] for _, url in org.subrequests[:10]]
    assert first == [f"Lot{index:03d}__c" for index in range(51, 61)]
    # Rien n'est refait : seuls les dix objets restants sont transformés.
    assert (result.added, result.modified, result.read, result.unchanged) == (10, 0, 10, 50)
    assert len(schemas(raw)) == 60


def test_reprise_avec_un_quota_toujours_court() -> None:
    """Le quota reste court d'une collecte à l'autre : chaque collecte avance, ce qui
    est déjà collecté n'est ni relu d'abord ni perdu."""
    raw = Raw()
    collect(raw, big_org(60, used=895, limit=1000))
    # Il reste de quoi lire un seul groupe après la liste et les descriptions.
    org = big_org(60, used=896, limit=1000)
    read, result = collect(raw, org)
    assert read.stopped is True
    # Un groupe de 25 : les dix jamais collectés, puis quinze des anciens.
    expected = [f"Lot{index:03d}__c" for index in (*range(1, 16), *range(51, 61))]
    assert sorted(read.objects) == expected
    assert (read.usage()["pending"], len(read.pending)) == (35, 35)
    assert result.added == 10
    assert result.deleted == 0
    # Les 35 objets non relus gardent leur schéma et leur ligne au manifeste technique.
    assert len(schemas(raw)) == 60
    assert len(parse_tech_manifest(raw.files[INDEX]).entries) == 60


def test_seuil_reglable() -> None:
    # Même org, réserve de 5 % : tout passe.
    org = big_org(60, used=895, limit=1000)
    read = read_org(org, reserve=5)
    assert read.stopped is False
    assert len(read.objects) == 60
    assert read.usage()["reserve_percent"] == 5
    # Réserve de 50 % : rien n'est décrit, tout est en attente, rien n'est en erreur.
    org = big_org(60, used=895, limit=1000)
    read = read_org(org, reserve=50)
    assert read.stopped is True
    assert read.objects == {} and len(read.pending) == 60
    # Un seul appel a été émis (la liste des objets) avant de s'arrêter.
    assert read.calls == 1


def test_arret_sur_quota_ne_supprime_aucun_schema() -> None:
    raw = Raw()
    collect(raw, big_org(60))
    before = dict(raw.files)
    read, result = collect(raw, big_org(60, used=950, limit=1000))
    assert read.stopped is True and read.objects == {}
    assert result.deletes == [] and result.deleted == 0
    assert raw.files == before


def test_objet_dont_les_record_types_attendent_reste_en_attente() -> None:
    """Le quota s'arrête entre la description d'un objet et la lecture des valeurs de
    ses record types : l'objet n'est pas écrit à moitié."""
    # Liste, deux requêtes, un groupe de descriptions : la réserve est atteinte avant
    # le groupe des record types.
    org = full_org(used=896, limit=1000)
    read = read_org(org)
    assert read.stopped is True
    assert read.pending == ["Facture__c"]
    assert sorted(read.objects) == [name for name in OBJECTS if name != "Facture__c"]
    assert not any(path.endswith("/tooling/composite") for _, path in api_paths(org))


def test_quota_epuise_en_cours_de_collecte() -> None:
    """Salesforce refuse un appel (quota épuisé) : arrêt propre, comme sous le seuil."""
    raw = Raw()
    org = big_org(60, exhaust_after=4)
    read, result = collect(raw, org)
    assert read.stopped is True and read.refused is True
    # Un groupe est passé avant le refus.
    assert len(read.objects) == 25 and len(read.pending) == 35
    assert result.added == 25


def test_quota_epuise_d_emblee() -> None:
    org = full_org(exhausted=True)
    with pytest.raises(DbEngineError) as refused:
        read_org(org)
    assert refused.value.code == QUOTA_EXHAUSTED


def test_usage_du_quota_inconnu() -> None:
    """L'org ne rend pas l'en-tête d'usage : tout est lu, le compte rendu le dit."""
    org = full_org(limit_info=False)
    read = read_org(org)
    assert len(read.objects) == 7 and read.stopped is False
    assert (read.used, read.limit) == (None, None)
    assert read.usage()["remaining"] is None
    assert OrgNote(ORG, QUOTA_UNKNOWN) in read.notes


# --- Critère 5 : jeton expiré en cours de collecte ---------------------------------------------


def test_jeton_echu_en_cours_redemande_une_fois() -> None:
    org = full_org(expire_after=2)
    read = read_org(org, mode=MODE_USER)
    assert len(read.objects) == 7 and read.stopped is False
    # Un jeton au début, un second quand le premier est refusé : pas davantage.
    assert org.grants == ["refresh_token", "refresh_token"]


def test_jeton_revoque_en_cours() -> None:
    org = full_org(revoke_after=2)
    with pytest.raises(DbEngineError) as refused:
        read_org(org, mode=MODE_USER)
    assert refused.value.code == TOKEN_REVOKED
    # Le jeton refusé est redemandé une fois, pas en boucle.
    assert org.grants == ["refresh_token", "refresh_token"]


# --- Critère 6 : rien d'autre que la lecture des métadonnées -----------------------------------

_VERSION = r"/services/data/v68\.0"
_ALLOWED_CALLS = [
    ("GET", re.compile(rf"^{_VERSION}/sobjects$")),
    ("GET", re.compile(rf"^{_VERSION}/sobjects/[A-Za-z0-9_]+/describe$")),
    ("GET", re.compile(rf"^{_VERSION}/tooling/query(/[A-Za-z0-9-]+)?$")),
    ("POST", re.compile(rf"^{_VERSION}/composite$")),
    ("POST", re.compile(rf"^{_VERSION}/tooling/composite$")),
]
_ALLOWED_SUBREQUESTS = [
    re.compile(rf"^{_VERSION}/sobjects/[A-Za-z0-9_]+/describe$"),
    re.compile(rf"^{_VERSION}/tooling/sobjects/RecordType/[A-Za-z0-9]{{15,18}}$"),
]
_METADATA_QUERY = re.compile(r"^SELECT [A-Za-z, ]+ FROM (CustomObject|CustomField)$")


def _assert_metadata_only(org: FakeOrg) -> None:
    for request in org.requests:
        path = request.url.path
        if path == "/services/oauth2/token":
            continue
        assert any(
            request.method == method and pattern.fullmatch(path)
            for method, pattern in _ALLOWED_CALLS
        ), f"appel inattendu : {request.method} {path}"
        query = request.url.params.get("q")
        if query is not None:
            # Les seules requêtes : des métadonnées, par la Tooling API.
            assert "/tooling/query" in path
            assert _METADATA_QUERY.fullmatch(query), query
        if request.method == "POST":
            body = json.loads(request.content)
            assert set(body) == {"allOrNone", "compositeRequest"}
            assert all(
                set(sub) == {"method", "url", "referenceId"} for sub in body["compositeRequest"]
            )
    for method, url in org.subrequests:
        assert method == "GET"
        assert any(pattern.fullmatch(url) for pattern in _ALLOWED_SUBREQUESTS), url


@pytest.mark.parametrize(
    "settings",
    [
        {},
        {"composite": False},
        {"tooling": False},
        {"page_size": 1},
        {"limit_info": False},
        {"expire_after": 3},
        {"used": 896, "limit": 1000},
    ],
)
def test_seules_des_lectures_de_metadonnees_sont_emises(settings: dict[str, Any]) -> None:
    org = full_org(**settings)
    read_org(org)
    assert org.api_calls > 0
    _assert_metadata_only(org)
    # Aucune lecture d'enregistrements : ni requête de données, ni ligne d'objet.
    paths = [path for _, path in api_paths(org)] + [url for _, url in org.subrequests]
    assert not any(re.search(r"/v68\.0/query", path) for path in paths)
    assert not any(re.search(r"/v68\.0/sobjects/[^/]+/[a-zA-Z0-9]{15,18}$", path) for path in paths)


def test_seules_des_lectures_sur_une_grande_org() -> None:
    org = big_org(60)
    read_org(org)
    _assert_metadata_only(org)


# --- Objets non descriptibles, replis ----------------------------------------------------------


def test_objet_non_descriptible_signale_les_autres_continuent() -> None:
    raw = Raw()
    read, result = collect(raw, full_org())
    assert read.listed == sorted([*OBJECTS, "Secret__c"])
    # Du refus de Salesforce, seul le code est gardé.
    assert read.failed == {"Secret__c": "404 NOT_FOUND"}
    assert read.pending == []
    assert sorted(read.objects) == OBJECTS
    assert "Secret__c.schema.yaml" not in raw.files
    assert result.errors == []


def test_objet_devenu_non_descriptible_garde_son_schema() -> None:
    raw = Raw()
    collect(raw, full_org())
    kept = raw.files["Task.schema.yaml"]
    org = full_org()
    del org.describes["Task"]  # toujours listé par l'org, mais plus descriptible
    read, result = collect(raw, org)
    assert read.failed == {"Secret__c": "404 NOT_FOUND", "Task": "404 NOT_FOUND"}
    assert result.deletes == [] and result.deleted == 0
    assert raw.files["Task.schema.yaml"] == kept
    assert "Task" in parse_tech_manifest(raw.files[INDEX]).entries


def test_composite_refuse_une_description_par_appel() -> None:
    org = full_org(composite=False)
    read = read_org(org)
    assert sorted(read.objects) == OBJECTS
    assert read.failed == {"Secret__c": "404 NOT_FOUND"}
    assert OrgNote(ORG, COMPOSITE_UNAVAILABLE, "404 NOT_FOUND") in read.notes
    describes = [path for method, path in api_paths(org) if path.endswith("/describe")]
    assert len(describes) == 8
    # Sans la ressource composite de la Tooling API, les valeurs par record type ne
    # sont pas lues : l'objet est écrit sans elles, et c'est dit.
    unread = [note for note in read.notes if note.cause == RECORD_TYPE_VALUES_UNREAD]
    assert sorted(note.detail for note in unread) == [
        "Avoir : 404 NOT_FOUND",
        "Standard : 404 NOT_FOUND",
    ]
    assert {note.source for note in unread} == {"Facture__c"}
    record_types = build_record_types(read, "Facture__c")
    assert sorted(record_types) == ["Avoir", "Standard"]
    assert all("picklists" not in entry for entry in record_types.values())


def build_record_types(read: OrgRead, name: str) -> dict[str, dict[str, Any]]:
    from ossie_studio.parsers.salesforce_format import build_schema

    schema = build_schema(read.objects[name])
    return {entry["name"]: entry for entry in schema.get("x-sf-record-types", [])}


def test_tooling_refusee_objets_ecrits_sans_descriptions_ni_valeurs() -> None:
    org = full_org(tooling=False)
    read = read_org(org)
    assert sorted(read.objects) == OBJECTS
    causes = sorted((note.source, note.cause) for note in read.notes)
    assert causes == [
        (ORG, DESCRIPTIONS_UNREAD),
        ("Facture__c", RECORD_TYPE_VALUES_UNREAD),
        ("Facture__c", RECORD_TYPE_VALUES_UNREAD),
    ]
    assert read.objects["Facture__c"].description == ""
    # La Tooling API n'est pas rappelée pour rien : une requête refusée, un groupe refusé.
    tooling = [path for _, path in api_paths(org) if "/tooling/" in path]
    assert len(tooling) == 2


def test_sans_les_valeurs_par_record_type() -> None:
    """Réglage de la source : ne pas lire les valeurs de picklist par record type."""
    org = full_org()
    read = read_org(org, values=False)
    assert read.notes == []
    assert read.calls == 4
    assert not any(path.endswith("/tooling/composite") for _, path in api_paths(org))
    record_types = build_record_types(read, "Facture__c")
    assert sorted(record_types) == ["Avoir", "Standard"]
    assert all("picklists" not in entry for entry in record_types.values())


def test_requetes_de_descriptions_paginees() -> None:
    one_page = read_org(full_org())
    org = full_org(page_size=1)
    read = read_org(org)
    # 2 objets et 6 champs personnalisés, une ligne par page : 8 appels au lieu de 2.
    assert read.calls == one_page.calls + 6
    assert {n: object_to_source(o) for n, o in read.objects.items()} == {
        n: object_to_source(o) for n, o in one_page.objects.items()
    }


def test_objets_homonymes_de_suffixes_differents_sans_description() -> None:
    """Deux objets `Facture__c` et `Facture__mdt` : la Tooling API ne dit pas lequel
    porte la description ; elle n'est attribuée à aucun plutôt qu'au mauvais."""
    org = full_org()
    org.sobjects.append({"name": "Facture__mdt", "label": "Facture (réglage)", "custom": True})
    read = read_org(org)
    assert read.objects["Facture__c"].description == ""
    assert read.failed["Facture__mdt"] == "404 NOT_FOUND"


def test_nom_d_objet_inattendu_jamais_mis_dans_une_adresse() -> None:
    org = full_org()
    org.sobjects.append({"name": "../../query?q=SELECT+Id+FROM+Account", "label": "x"})
    read = read_org(org)
    assert read.failed["../../query?q=SELECT+Id+FROM+Account"] == "nom inattendu"
    _assert_metadata_only(org)


# --- Déclaration de la source ------------------------------------------------------------------


def _manifest(**parameters: object) -> dict[str, object]:
    return {
        "version": 2,
        "slug": "org-acme",
        "label": "Org Acme",
        "type": "salesforce",
        "connection": "org-acme",
        "parameters": parameters,
    }


def test_manifeste_de_source_salesforce() -> None:
    manifest = manifest_from_mapping(_manifest())
    assert manifest.type == "salesforce" and manifest.parameters == {}
    manifest = manifest_from_mapping(_manifest(quota_reserve_percent=25, record_type_values=False))
    assert manifest.parameters == {"quota_reserve_percent": 25, "record_type_values": False}


@pytest.mark.parametrize(
    ("parameters", "error"),
    [
        ({"quota_reserve_percent": 101}, "quota_reserve_percent_invalid"),
        ({"quota_reserve_percent": -1}, "quota_reserve_percent_invalid"),
        ({"quota_reserve_percent": "10"}, "quota_reserve_percent_invalid"),
        ({"quota_reserve_percent": True}, "quota_reserve_percent_invalid"),
        ({"record_type_values": "oui"}, "record_type_values_invalid"),
    ],
)
def test_manifeste_de_source_salesforce_refus(parameters: dict[str, object], error: str) -> None:
    with pytest.raises(ManifestError) as refused:
        manifest_from_mapping(_manifest(**parameters))
    assert error in refused.value.fields


def test_manifeste_de_source_salesforce_cle_inconnue() -> None:
    # Pas de filtre d'objets à la collecte : tout est collecté, le tri se fait en curation.
    with pytest.raises(ManifestError):
        manifest_from_mapping(_manifest(objects=["Account"]))


def test_explorateur_objets_d_une_org_a_plat() -> None:
    entries = SourceEntries(
        slug="org-acme",
        label="Org Acme",
        type="salesforce",
        database="",
        collected=True,
        objects=[],
        documents=[],
    )
    obj = ExplorerObject(
        file="Facture__c.schema.yaml",
        title="Facture__c",
        kind="sobject",
        fields=14,
        origin="Facture__c",
        parser="salesforce",
        badges=(),
        excluded_by="",
    )
    # Une org n'a ni base ni schéma : pas de dossier, quel que soit l'objet.
    assert object_folder("origin", entries, obj) == ""
    assert object_folder("kind", entries, obj) == "sobject"


# === De bout en bout : le collecteur, la base ===================================================


@pytest.fixture
def plug(monkeypatch: pytest.MonkeyPatch) -> Callable[[FakeOrg], FakeOrg]:
    """Branche une org simulée à la place du réseau, pour la durée du test."""

    def _plug(org: FakeOrg) -> FakeOrg:
        monkeypatch.setattr(salesforce, "transport", org.transport())
        return org

    return _plug


async def _collect_org(
    collector: SourceCollector,
    space: GitSpace,
    org: FakeOrg,
    *,
    mode: str = MODE_CLIENT,
    reserve: int = 10,
    force: bool = False,
) -> CollectReport:
    return await collector.collect_salesforce(
        workdir=None,
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug="org",
        session=SalesforceSession(access_for(org, mode=mode)),
        reserve_percent=reserve,
        record_type_values=True,
        author_email="a@a",
        force=force,
    )


def _rows(report: CollectReport) -> dict[str, tuple[str, str]]:
    return {row.path: (row.statut, row.message) for row in report.files}


async def test_collecteur_inscrit_les_schemas_et_le_compte_rendu(
    setup: tuple[DraftCollector, GitSpace, Path, Path], plug: Callable[[FakeOrg], FakeOrg]
) -> None:
    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)
    report = await _collect_org(collector, space, plug(full_org()))
    assert (report.added, report.modified, report.deleted) == (7, 0, 0)
    # L'objet non descriptible est signalé ; les autres sont écrits.
    assert [(e.source, e.cause, e.detail) for e in report.errors] == [
        ("Secret__c", DESCRIBE_REFUSED, "404 NOT_FOUND")
    ]
    assert report.notes == []
    # Appels consommés et quota restant.
    assert report.api_usage == {
        "calls": 5,
        "used": 125,
        "limit": 15000,
        "remaining": 14875,
        "reserve_percent": 10,
        "stopped": False,
        "refused": False,
        "pending": 0,
    }
    # Table de travail : une ligne par objet de l'org, lu ou non.
    rows = _rows(report)
    assert sorted(rows) == sorted([*OBJECTS, "Secret__c"])
    assert all(rows[name] == (STATUT_TRAITE, "") for name in OBJECTS)
    assert rows["Secret__c"] == (STATUT_ERREUR, f"{DESCRIBE_REFUSED}\n404 NOT_FOUND")
    # En base : les schémas d'or et le manifeste technique, rien d'autre.
    stored = await _stored(collector, space, "org")
    expected = {p.name: p.read_text(encoding="utf-8") for p in sorted(GOLDEN.glob("*.yaml"))}
    assert {p: c for p, c in stored.items() if p != INDEX} == expected
    assert sorted(parse_tech_manifest(stored[INDEX]).entries) == OBJECTS

    # Collecte répétée sans changement : rien n'est retransformé ni réécrit.
    again = await _collect_org(collector, space, plug(full_org()))
    assert (again.added, again.modified, again.deleted, again.read) == (0, 0, 0, 0)
    assert again.unchanged == 7
    assert all(_rows(again)[name] == (STATUT_INCHANGE, "") for name in OBJECTS)
    assert await _stored(collector, space, "org") == stored


async def test_collecteur_arret_sur_quota_puis_reprise(
    setup: tuple[DraftCollector, GitSpace, Path, Path], plug: Callable[[FakeOrg], FakeOrg]
) -> None:
    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)
    report = await _collect_org(collector, space, plug(big_org(60, used=895, limit=1000)))
    assert report.added == 50 and report.errors == []
    assert report.api_usage is not None
    assert report.api_usage["stopped"] is True
    assert (report.api_usage["pending"], report.api_usage["remaining"]) == (10, 100)
    rows = _rows(report)
    assert len(rows) == 60
    # Les objets non lus sont « en attente », pas en erreur.
    waiting = [name for name, (statut, _) in rows.items() if statut == STATUT_EN_ATTENTE]
    assert waiting == [f"Lot{index:03d}__c" for index in range(51, 61)]
    assert rows["Lot051__c"] == (STATUT_EN_ATTENTE, QUOTA_RESERVED)
    stored = await _stored(collector, space, "org")
    assert len([p for p in stored if p.endswith(".schema.yaml")]) == 50

    # La collecte suivante reprend : les dix restants, sans refaire les autres.
    org = plug(big_org(60))
    report = await _collect_org(collector, space, org)
    assert (report.added, report.read, report.unchanged) == (10, 10, 50)
    assert report.api_usage is not None and report.api_usage["stopped"] is False
    assert [url.rsplit("/", 2)[1] for _, url in org.subrequests[:10]] == waiting
    stored = await _stored(collector, space, "org")
    assert len([p for p in stored if p.endswith(".schema.yaml")]) == 60

    # Un arrêt d'emblée (quota déjà court) ne retire rien de ce qui est collecté.
    report = await _collect_org(collector, space, plug(big_org(60, used=950, limit=1000)))
    assert (report.added, report.modified, report.deleted) == (0, 0, 0)
    assert {statut for statut, _ in _rows(report).values()} == {STATUT_EN_ATTENTE}
    # La ligne garde l'empreinte de la dernière lecture de l'objet.
    assert all(row.crc for row in report.files)
    assert await _stored(collector, space, "org") == stored


async def test_collecteur_refus_de_salesforce_en_cours_de_collecte(
    setup: tuple[DraftCollector, GitSpace, Path, Path], plug: Callable[[FakeOrg], FakeOrg]
) -> None:
    """Salesforce refuse un appel en cours de route (limite de requêtes) : ce qui est lu
    est écrit, le reste attend, et le compte rendu dit que c'est un refus."""
    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)
    report = await _collect_org(collector, space, plug(big_org(60, exhaust_after=4)))
    assert report.added == 25 and report.errors == []
    assert report.api_usage is not None
    assert (report.api_usage["stopped"], report.api_usage["refused"]) == (True, True)
    assert report.api_usage["pending"] == 35
    assert _rows(report)["Lot060__c"] == (STATUT_EN_ATTENTE, QUOTA_EXHAUSTED)


async def test_collecteur_objet_non_relu_garde_son_schema_objet_disparu_le_perd(
    setup: tuple[DraftCollector, GitSpace, Path, Path], plug: Callable[[FakeOrg], FakeOrg]
) -> None:
    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)
    await _collect_org(collector, space, plug(full_org()))
    before = await _stored(collector, space, "org")
    org = full_org()
    del org.describes["Task"]  # toujours dans l'org, plus descriptible
    del org.describes["User"]
    org.sobjects = [entry for entry in org.sobjects if entry["name"] != "User"]  # disparu
    report = await _collect_org(collector, space, plug(org))
    after = await _stored(collector, space, "org")
    assert after["Task.schema.yaml"] == before["Task.schema.yaml"]
    assert "User.schema.yaml" not in after
    assert report.deleted == 1
    assert _rows(report)["Task"] == (STATUT_ERREUR, f"{DESCRIBE_REFUSED}\n404 NOT_FOUND")
    assert "User" not in _rows(report)
    assert sorted(parse_tech_manifest(after[INDEX]).entries) == [n for n in OBJECTS if n != "User"]


async def test_collecteur_jeton_revoque_rien_n_est_ecrit(
    setup: tuple[DraftCollector, GitSpace, Path, Path], plug: Callable[[FakeOrg], FakeOrg]
) -> None:
    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)
    await _collect_org(collector, space, plug(full_org()), mode=MODE_USER)
    before = await _stored(collector, space, "org")
    org = plug(full_org(revoke_after=3))
    org.describes["Contact"]["fields"].append(api_field("Fonction__c", "string", "Fonction"))
    with pytest.raises(CollectionError) as refused:
        await _collect_org(collector, space, org, mode=MODE_USER)
    assert refused.value.code == TOKEN_REVOKED
    assert await _stored(collector, space, "org") == before
    # Jeton seulement échu : redemandé une fois, la collecte va au bout.
    org = plug(full_org(expire_after=3))
    report = await _collect_org(collector, space, org, mode=MODE_USER)
    assert report.unchanged == 7 and org.grants == ["refresh_token", "refresh_token"]


async def test_collecteur_quota_epuise_d_emblee(
    setup: tuple[DraftCollector, GitSpace, Path, Path], plug: Callable[[FakeOrg], FakeOrg]
) -> None:
    collector, space, _tmp, _ = setup
    await _base_branch(collector, space)
    with pytest.raises(CollectionError) as refused:
        await _collect_org(collector, space, plug(full_org(exhausted=True)))
    assert refused.value.code == QUOTA_EXHAUSTED
    assert await _stored(collector, space, "org") == {}


# === De bout en bout : l'API ====================================================================


async def _technical_connection(client: AsyncClient) -> str:
    """Une connexion « compte technique » à l'org simulée ; rend son slug."""
    await _secret(client)
    r = await _create_technical(client)
    assert r.status_code == 201, r.text
    return str(r.json()["slug"])


def _source_body(connection: str, **parameters: object) -> dict[str, object]:
    return {
        "slug": "org-acme",
        "label": "Org Acme",
        "type": "salesforce",
        "connection": connection,
        "parameters": parameters,
    }


async def test_api_declarer_puis_collecter_une_org(
    branch: tuple[AsyncClient, str, str, str],
    plug: Callable[[FakeOrg], FakeOrg],
    tmp_path: Path,
) -> None:
    client, space_id, branch_id, _forge = branch
    org = plug(full_org())
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    connection = await _technical_connection(client)
    r = await client.post(base, json=_source_body(connection))
    assert r.status_code == 201, r.text
    assert r.json()["type"] == "salesforce"
    assert r.json()["connection"]["engine"] == "salesforce"
    # Le manifeste de la source ne porte ni secret ni jeton.
    from tests.test_sources import _view

    manifest = (_view(tmp_path, space_id) / "sources" / "org-acme" / "manifest.yaml").read_text(
        encoding="utf-8"
    )
    assert "type: salesforce" in manifest and CLIENT_SECRET not in manifest

    org.requests.clear()
    org.subrequests.clear()
    calls_before = org.api_calls
    r = await client.post(f"{base}/org-acme/collect")
    assert r.status_code == 200, r.text
    report = r.json()
    assert (report["added"], report["modified"], report["deleted"]) == (7, 0, 0)
    assert report["errors"] == [
        {"source": "Secret__c", "cause": DESCRIBE_REFUSED, "detail": "404 NOT_FOUND"}
    ]
    # Compte rendu : appels consommés, quota restant.
    assert org.api_calls - calls_before == 5
    assert report["api_usage"] == {
        "calls": 5,
        "used": org.used,
        "limit": 15000,
        "remaining": 15000 - org.used,
        "reserve_percent": 10,
        "stopped": False,
        "refused": False,
        "pending": 0,
    }
    # Rien d'autre que des lectures de métadonnées n'est parti vers l'org.
    _assert_metadata_only(org)
    # Aucun secret ni jeton dans la réponse.
    assert CLIENT_SECRET not in r.text
    assert not any(token in r.text for token in org.issued)

    # Table de travail.
    scan = {f["path"]: f for f in (await client.get(f"{base}/org-acme/scan")).json()["fichiers"]}
    assert scan["Facture__c"]["statut"] == STATUT_TRAITE
    assert scan["Secret__c"]["statut"] == STATUT_ERREUR
    assert scan["Secret__c"]["message"] == f"{DESCRIBE_REFUSED}\n404 NOT_FOUND"

    # Explorateur : les objets de l'org, à plat.
    explorer = f"/api/spaces/{space_id}/branches/{branch_id}/raw-explorer"
    r = await client.get(f"{explorer}/org-acme/tree", params={"mode": "origin"})
    assert r.status_code == 200, r.text
    assert r.json()["type"] == "salesforce" and r.json()["objects"] == 7
    assert [f["path"] for f in r.json()["folders"]] == [""]
    r = await client.get(f"{explorer}/org-acme/folder", params={"mode": "origin", "path": ""})
    assert sorted(o["title"] for o in r.json()["objects"]) == sorted(OBJECTS)
    assert {o["parser"] for o in r.json()["objects"]} == {"salesforce"}

    # Une seconde collecte, sans changement dans l'org.
    r = await client.post(f"{base}/org-acme/collect")
    assert r.status_code == 200, r.text
    assert (r.json()["added"], r.json()["read"], r.json()["unchanged"]) == (0, 0, 7)


async def test_api_reglages_de_la_source(
    branch: tuple[AsyncClient, str, str, str], plug: Callable[[FakeOrg], FakeOrg]
) -> None:
    client, space_id, branch_id, forge = branch
    org = plug(full_org(used=14990, limit=15000))
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    connection = await _technical_connection(client)
    # Réglages refusés.
    r = await client.post(base, json=_source_body(connection, quota_reserve_percent=150))
    assert r.status_code == 400 and "quota_reserve_percent_invalid" in r.text
    r = await client.post(base, json=_source_body(connection, objects=["Account"]))
    assert r.status_code == 400, r.text
    # Une connexion d'un autre genre (forge) ne convient pas.
    r = await client.post(base, json=_source_body(forge))
    assert r.status_code == 400 and "connection_invalid" in r.text

    # Réserve à 0 % et pas de valeurs par record type : tout est lu malgré un quota court.
    r = await client.post(
        base, json=_source_body(connection, quota_reserve_percent=0, record_type_values=False)
    )
    assert r.status_code == 201, r.text
    org.requests.clear()
    r = await client.post(f"{base}/org-acme/collect")
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 7
    assert r.json()["api_usage"]["reserve_percent"] == 0
    assert not any(path.endswith("/tooling/composite") for _, path in api_paths(org))

    # Réserve par défaut (10 %) : avec ce quota, la collecte s'arrête et le dit.
    r = await client.put(
        f"{base}/org-acme", json={"label": "Org Acme", "connection": connection, "parameters": {}}
    )
    assert r.status_code == 200, r.text
    r = await client.post(f"{base}/org-acme/collect", params={"force": "true"})
    assert r.status_code == 200, r.text
    usage = r.json()["api_usage"]
    assert usage["stopped"] is True and usage["pending"] == 8
    # Ce qui était collecté reste là.
    assert (r.json()["deleted"], r.json()["added"]) == (0, 0)
    scan = (await client.get(f"{base}/org-acme/scan")).json()["fichiers"]
    assert {f["statut"] for f in scan} == {STATUT_EN_ATTENTE}
    assert {f["message"] for f in scan} == {QUOTA_RESERVED}


async def test_api_jeton_revoque_demande_de_reconnecter(
    branch: tuple[AsyncClient, str, str, str], plug: Callable[[FakeOrg], FakeOrg], app: FastAPI
) -> None:
    client, space_id, branch_id, _forge = branch
    org = plug(full_org())
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    await _secret(client)
    connection_id = await _connect_user(client, org)
    (row,) = [c for c in await _listed(client) if c["id"] == connection_id]
    r = await client.post(base, json=_source_body(str(row["slug"])))
    assert r.status_code == 201, r.text
    r = await client.post(f"{base}/org-acme/collect")
    assert r.status_code == 200, r.text

    # L'accès est révoqué côté Salesforce : la collecte s'arrête sans rien écrire et
    # dit de reconnecter la connexion.
    org.revoke()
    org.describes["Contact"]["fields"].append(api_field("Fonction__c", "string", "Fonction"))
    r = await client.post(f"{base}/org-acme/collect")
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "sf_reconnect_required"
    assert not any(token in r.text for token in org.issued)
    status = (await client.get(f"{base}/org-acme/collect")).json()
    assert status["state"] == "failed" and status["error"]["error"] == "sf_reconnect_required"
    # La connexion le dit aussi, pour proposer « Se reconnecter ».
    (row,) = [c for c in await _listed(client) if c["id"] == connection_id]
    assert (row["last_status"], row["last_error_code"]) == ("error", TOKEN_REVOKED)
    # Rien n'a été écrit : le schéma de Contact est celui d'avant.
    stored = await db_fetchval(
        app,
        "SELECT count(*) FROM scan_files WHERE source_slug = 'org-acme' AND statut = $1",
        STATUT_TRAITE,
    )
    assert stored == 7
    explorer = f"/api/spaces/{space_id}/branches/{branch_id}/raw-explorer"
    r = await client.get(f"{explorer}/search", params={"q": "Fonction__c", "source": "org-acme"})
    assert r.status_code == 200 and r.json()["results"] == []


async def test_api_quota_epuise(
    branch: tuple[AsyncClient, str, str, str], plug: Callable[[FakeOrg], FakeOrg]
) -> None:
    client, space_id, branch_id, _forge = branch
    org = plug(full_org())
    base = f"/api/spaces/{space_id}/branches/{branch_id}/sources"
    connection = await _technical_connection(client)
    assert (await client.post(base, json=_source_body(connection))).status_code == 201
    org.exhausted = True
    r = await client.post(f"{base}/org-acme/collect")
    assert r.status_code == 502, r.text
    assert r.json()["error"] == QUOTA_EXHAUSTED
