"""Liens d'un objet de la cartographie vers un contrat, un dataset ou une page de
documentation (ticket docflow 0318d40d, epic 59fd0084).

Gael, 14/12/2026 : « Je suis dans un flux. Je voudrais accrocher un contrat. Et je voudrais
que ce soit possible même si l'objet est verrouillé. » Les liens sont rangés hors du fichier
de l'objet (`cartographie/liens/<type>/<clé>.yaml`), permis par sorte sur le type (aucune
par défaut), et les contrats déjà posés sur les flux y sont migrés.

Exemple inventé : une boutique en ligne, ses applications et le flux des commandes."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.bulk import IN_USE, NOT_FOUND, delete_where_possible
from ossie_studio.cartographie.contract_links_migration import (
    allow_contracts,
    migrate_flow_contracts,
    move_flow_contracts,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoObject, parse_object
from ossie_studio.cartographie.object_link_uses import file_citing_objects
from ossie_studio.cartographie.object_link_writes import (
    file_object_links,
    file_save_object_links,
)
from ossie_studio.cartographie.object_links import CONTRACT, DATASET, DOCUMENT, links_path
from ossie_studio.cartographie.space import (
    delete_object,
    read_cartographie,
    save_allowed_links,
    save_object,
)
from ossie_studio.cartographie.type_lock_rules import object_lock, refuse_locked
from ossie_studio.contrats.operations import ContractIndex, flow_uses
from ossie_studio.domains.citation_rights import CitationRights, RenameRefused, check_citations
from ossie_studio.domains.citations import file_find_citations, file_write_citations
from ossie_studio.domains.derive import dataset_from_asset
from ossie_studio.domains.documents import Domain, write_domain
from ossie_studio.mcp_surface.document_type_base import DocumentError
from ossie_studio.mcp_surface.document_types import get_document_type
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_cartographie_imports import _declare, _import

IMPORT_TEMPLATE = '{"cle": $.cle, "nom": $.nom}'

FLOW = "cartographie/objets/flux/rel-commandes.yaml"
FLOW_TEXT = (
    "cle: REL-COMMANDES\ntype: flux\nnom: Envoie les commandes\n"
    "source: application/APP-BOUTIQUE\ncible: application/APP-LOGISTIQUE\n"
)
_TYPES = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    ),
    "cartographie/types/flux.schema.yaml": (
        "title: Flux\nx-archimate: Flow\ntype: object\nproperties:\n  canal:\n    type: string\n"
    ),
    "cartographie/types/service.schema.yaml": (
        "title: Service\nx-archimate: Serving\ntype: object\n"
    ),
}
_OBJECTS = {
    "cartographie/objets/application/app-boutique.yaml": (
        "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique\n"
    ),
    "cartographie/objets/application/app-logistique.yaml": (
        "cle: APP-LOGISTIQUE\ntype: application\nnom: Logistique\n"
    ),
    FLOW: FLOW_TEXT,
}
_CONTRACT = {
    "contrats/ventes.ctr-commandes.contrat.yaml": (
        "cle: CTR-COMMANDES\nnom: API Commandes\nformat: openapi\nversions:\n"
        "- version: v1\n  fichier: versions/v1.yaml\n"
    ),
    "contrats/ventes.ctr-commandes.v1.version.yaml": (
        "openapi: 3.0.3\ninfo: {title: Commandes, version: 1.0.0}\npaths:\n"
        "  /commandes:\n    post: {responses: {'201': {description: ok}}}\n"
    ),
}
POST = {"contrat": "CTR-COMMANDES", "operation": "POST /commandes"}
WHOLE = {"contrat": "CTR-COMMANDES"}
ORDERS = {"domaine": "ventes", "dataset": "Order"}
GUIDE = {"document": "architecture/guide"}


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")


def _domain() -> Domain:
    order = {
        "$id": "order.schema.yaml",
        "title": "Order",
        "type": "object",
        "x-kind": "table",
        "properties": {"id": {"type": "integer"}},
    }
    return Domain(name="ventes", datasets=[dataset_from_asset(("app", "o.yaml"), order, "Order")])


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """La boutique : deux applications, le flux des commandes, son contrat, un domaine
    « ventes » (dataset Order) et une page de documentation."""
    _write(
        tmp_path,
        {
            **_TYPES,
            **_OBJECTS,
            **_CONTRACT,
            "documentation/architecture/guide.md": "# Guide d'architecture\n",
        },
    )
    write_domain(tmp_path, _domain())
    return tmp_path


def _allow(root: Path, type_slug: str, *kinds: str) -> None:
    save_allowed_links(root, type_slug, kinds)


def _links(root: Path, ref: str) -> dict[str, list[Any]]:
    links = read_cartographie(root).object_links.get(ref)
    return links.payload() if links else {"contrats": [], "datasets": [], "documentation": []}


def _lock_imported(root: Path, type_slug: str, key: str) -> None:
    """L'objet créé par un import, et son type qui verrouille les objets importés."""
    extend = root / f"cartographie/types/{type_slug}.extend.yaml"
    data = yaml.safe_load(extend.read_text("utf-8")) if extend.is_file() else {}
    data["verrous"] = {"objets_importes": True}
    extend.write_text(yaml.safe_dump(data), encoding="utf-8")
    _write(
        root, {f"cartographie/imports/{type_slug}/fichier.provenance.yaml": f"created: [{key}]\n"}
    )


# --- Réglage du type -------------------------------------------------------------------------


def test_aucune_sorte_permise_par_defaut(root: Path) -> None:
    """Critère 1 : un type sans case cochée refuse tout lien, et le dit à la fiche."""
    payload = file_object_links(root, "flux", "REL-COMMANDES")
    assert payload["allowed"] == {"contrat": False, "dataset": False, "documentation": False}
    with pytest.raises(CartographieError) as refused:
        file_save_object_links(root, "flux", "REL-COMMANDES", {CONTRACT: [POST]})
    assert (refused.value.code, refused.value.status) == ("object_link_not_allowed", 403)
    assert not (root / "cartographie/liens").exists()


def test_reglage_range_dans_l_extension_du_type(root: Path) -> None:
    _allow(root, "flux", DOCUMENT, CONTRACT)
    extend = yaml.safe_load((root / "cartographie/types/flux.extend.yaml").read_text("utf-8"))
    assert extend == {"liens_permis": ["contrat", "documentation"]}
    _allow(root, "flux")
    assert not (root / "cartographie/types/flux.extend.yaml").exists()


# --- Hors du fichier de l'objet, même verrouillé ---------------------------------------------


def test_contrat_sur_un_flux_importe_et_verrouille(root: Path) -> None:
    """Critère 2 : le fichier de l'objet est inchangé à l'octet près ; le verrou tient."""
    _allow(root, "flux", CONTRACT)
    _lock_imported(root, "flux", "REL-COMMANDES")
    assert object_lock(root, "flux", "REL-COMMANDES").by_type
    before = (root / FLOW).read_bytes()
    saved = file_save_object_links(root, "flux", "REL-COMMANDES", {CONTRACT: [POST, WHOLE]})
    assert [{k: v for k, v in c.items() if k != "broken"} for c in saved["contrats"]] == [
        POST,
        WHOLE,
    ]
    assert (root / FLOW).read_bytes() == before
    annex = yaml.safe_load((root / "cartographie/liens/flux/rel-commandes.yaml").read_text())
    assert annex == {"version": 1, "contrats": [POST, WHOLE]}
    with pytest.raises(CartographieError) as locked:
        refuse_locked(root, "flux", "REL-COMMANDES")
    assert locked.value.code == "object_locked"


def test_contrat_sur_un_flux_dont_une_extremite_est_verrouillee(root: Path) -> None:
    _allow(root, "flux", CONTRACT)
    shop = root / "cartographie/objets/application/app-boutique.yaml"
    shop.write_text(shop.read_text("utf-8") + "locked: true\n", encoding="utf-8")
    assert object_lock(root, "flux", "REL-COMMANDES").ends == ("application/APP-BOUTIQUE",)
    before = (root / FLOW).read_bytes()
    file_save_object_links(root, "flux", "REL-COMMANDES", {CONTRACT: [POST]})
    assert (root / FLOW).read_bytes() == before
    assert _links(root, "flux/REL-COMMANDES")["contrats"] == [POST]


def test_une_reecriture_de_l_objet_ne_retire_pas_les_liens(root: Path) -> None:
    """Critère 3, au niveau du service : l'import réécrit le fichier de l'objet (par
    `save_object`), jamais l'annexe."""
    _allow(root, "flux", CONTRACT)
    file_save_object_links(root, "flux", "REL-COMMANDES", {CONTRACT: [POST]})
    flow = parse_object(FLOW_TEXT)
    flow.name = "Envoie les commandes payées"
    save_object(root, flow, create=False)
    assert _links(root, "flux/REL-COMMANDES")["contrats"] == [POST]


@pytest.mark.parametrize(
    ("type_slug", "key", "path"),
    [
        ("application", "APP-BOUTIQUE", "cartographie/objets/application/app-boutique.yaml"),
        ("service", "REL-SERT", "cartographie/objets/service/rel-sert.yaml"),
    ],
)
def test_dataset_et_documentation_sur_objet_et_relation(
    root: Path, type_slug: str, key: str, path: str
) -> None:
    """Critère 4 : un type d'objet et un type de relation, verrouillés ; la page du dataset
    et celle du document listent l'objet qui les cite (critère 7)."""
    _write(
        root,
        {
            "cartographie/objets/service/rel-sert.yaml": (
                "cle: REL-SERT\ntype: service\nnom: Sert\n"
                "source: application/APP-LOGISTIQUE\ncible: application/APP-BOUTIQUE\n"
            )
        },
    )
    _allow(root, type_slug, DATASET, DOCUMENT)
    _lock_imported(root, type_slug, key)
    before = (root / path).read_bytes()
    saved = file_save_object_links(root, type_slug, key, {DATASET: [ORDERS], DOCUMENT: [GUIDE]})
    assert saved["datasets"] == [{**ORDERS, "broken": ""}]
    assert saved["documentation"] == [{**GUIDE, "title": "Guide d'architecture", "broken": ""}]
    assert (root / path).read_bytes() == before
    ref = f"{type_slug}/{key}"
    assert [o["ref"] for o in file_citing_objects(root, dataset=("ventes", "Order"))] == [ref]
    assert [o["ref"] for o in file_citing_objects(root, document="architecture/guide")] == [ref]
    assert file_citing_objects(root, dataset=("ventes", "Autre")) == []


def test_la_page_du_contrat_liste_tout_type(root: Path) -> None:
    """Critère 7 : la page d'un contrat liste aussi une application qui le cite."""
    _allow(root, "application", CONTRACT)
    file_save_object_links(root, "application", "APP-BOUTIQUE", {CONTRACT: [WHOLE]})
    uses = flow_uses(read_cartographie(root), ContractIndex(root, None))
    assert [(u.ref, u.contract, u.broken) for u in uses] == [
        ("application/APP-BOUTIQUE", "CTR-COMMANDES", "")
    ]


# --- Décocher ne détruit rien ------------------------------------------------------------------


def test_decocher_garde_les_liens_retirables_sans_ajout(root: Path) -> None:
    """Critère 5."""
    _allow(root, "flux", CONTRACT)
    file_save_object_links(root, "flux", "REL-COMMANDES", {CONTRACT: [POST, WHOLE]})
    _allow(root, "flux")
    payload = file_object_links(root, "flux", "REL-COMMANDES")
    assert payload["allowed"]["contrat"] is False
    assert [c["contrat"] for c in payload["contrats"]] == ["CTR-COMMANDES", "CTR-COMMANDES"]
    with pytest.raises(CartographieError) as refused:
        added = {"contrat": "CTR-COMMANDES", "operation": "GET /x"}
        file_save_object_links(root, "flux", "REL-COMMANDES", {CONTRACT: [POST, WHOLE, added]})
    assert refused.value.code == "object_link_not_allowed"
    file_save_object_links(root, "flux", "REL-COMMANDES", {CONTRACT: [WHOLE]})
    assert _links(root, "flux/REL-COMMANDES")["contrats"] == [WHOLE]
    file_save_object_links(root, "flux", "REL-COMMANDES", {})
    assert not (root / "cartographie/liens/flux/rel-commandes.yaml").exists()


# --- Références cassées --------------------------------------------------------------------------


def test_cibles_disparues_signalees_sans_plantage(root: Path) -> None:
    """Critère 7 : contrat, opération, dataset et page disparus sont signalés sur l'objet."""
    _allow(root, "flux", CONTRACT, DATASET, DOCUMENT)
    file_save_object_links(
        root,
        "flux",
        "REL-COMMANDES",
        {
            CONTRACT: [{"contrat": "CTR-COMMANDES", "operation": "DELETE /commandes"}],
            DATASET: [
                {"domaine": "ventes", "dataset": "Retour"},
                {"domaine": "achats", "dataset": "X"},
            ],
            DOCUMENT: [{"document": "architecture/ancien"}],
        },
    )
    found = sorted(
        (p.code, p.detail)
        for p in read_cartographie(root).problems
        if p.path == FLOW and p.code.startswith(("flow_", "object_link"))
    )
    assert found == [
        ("flow_operation_unknown", "CTR-COMMANDES · DELETE /commandes"),
        ("object_link_dataset_unknown", "achats · X"),
        ("object_link_dataset_unknown", "ventes · Retour"),
        ("object_link_document_unknown", "architecture/ancien"),
    ]
    payload = file_object_links(root, "flux", "REL-COMMANDES")
    assert [d["broken"] for d in payload["datasets"]] == ["object_link_dataset_unknown"] * 2


def test_entree_mal_formee_refusee(root: Path) -> None:
    _allow(root, "flux", DATASET)
    with pytest.raises(CartographieError) as refused:
        file_save_object_links(root, "flux", "REL-COMMANDES", {DATASET: [{"domaine": "ventes"}]})
    assert [(p.code, p.field) for p in refused.value.problems] == [
        ("object_link_invalid", "datasets/0")
    ]


def test_annexe_orpheline_signalee_et_supprimee_avec_l_objet(root: Path) -> None:
    _allow(root, "application", DATASET)
    file_save_object_links(root, "application", "APP-BOUTIQUE", {DATASET: [ORDERS]})
    _write(root, {"cartographie/liens/application/app-absente.yaml": "version: 1\n"})
    codes = [p.code for p in read_cartographie(root).problems if p.code.startswith("object_links")]
    assert codes == ["object_links_orphan"]
    delete_object(root, "flux/REL-COMMANDES")
    delete_object(root, "application/APP-BOUTIQUE")
    assert not (root / "cartographie/liens/application/app-boutique.yaml").exists()


def test_suppression_en_masse_retire_les_liens_des_seuls_objets_supprimes(root: Path) -> None:
    """Bug C15 (bf9f8bc4) : la suppression en masse retire le fichier de liens de chaque
    objet qu'elle supprime ; un objet gardé (utilisé, introuvable) garde le sien, et un
    objet recréé sous la même clé n'hérite d'aucun lien."""
    _allow(root, "application", DATASET)
    _allow(root, "flux", DOCUMENT)
    file_save_object_links(root, "application", "APP-BOUTIQUE", {DATASET: [ORDERS]})
    file_save_object_links(root, "flux", "REL-COMMANDES", {DOCUMENT: [GUIDE]})
    boutique = root / links_path("application", "APP-BOUTIQUE")
    flow = root / links_path("flux", "REL-COMMANDES")
    # Clé en majuscules, fichier au nom en minuscules.
    assert flow.name == "rel-commandes.yaml" and boutique.exists() and flow.exists()
    # La boutique est retenue par le flux : gardée, avec ses liens.
    kept = delete_where_possible(root, ["application/APP-BOUTIQUE"])
    assert kept.deleted == [] and kept.kept["application/APP-BOUTIQUE"][0] == IN_USE
    assert boutique.exists()
    # Le flux (avec liens), la logistique (sans fichier de liens) et une clé introuvable.
    result = delete_where_possible(
        root, ["flux/REL-COMMANDES", "application/APP-LOGISTIQUE", "application/APP-ABSENTE"]
    )
    assert result.deleted == ["flux/REL-COMMANDES", "application/APP-LOGISTIQUE"]
    assert result.kept == {"application/APP-ABSENTE": (NOT_FOUND, [])}
    assert not flow.exists()
    assert boutique.exists()
    assert _links(root, "application/APP-BOUTIQUE")["datasets"] == [ORDERS]
    again = FLOW_TEXT.replace("APP-LOGISTIQUE", "APP-BOUTIQUE").replace("Envoie", "Rejoue")
    save_object(root, parse_object(again), create=True)
    assert _links(root, "flux/REL-COMMANDES") == {
        "contrats": [],
        "datasets": [],
        "documentation": [],
    }


# --- Dataset renommé ---------------------------------------------------------------------


ALL_RIGHTS = CitationRights.of(
    {"definitions:read", "definitions:write", "cartographie:read", "cartographie:write"}
)


def test_dataset_renomme_le_lien_suit_meme_verrouille(root: Path) -> None:
    """Critère 6 : le lien suit le renommage sur un objet verrouillé, le fichier de
    l'objet n'est pas touché ; sans droit d'écrire la cartographie, le renommage est
    refusé."""
    _allow(root, "application", DATASET)
    _lock_imported(root, "application", "APP-BOUTIQUE")
    shop = root / "cartographie/objets/application/app-boutique.yaml"
    file_save_object_links(root, "application", "APP-BOUTIQUE", {DATASET: [ORDERS]})
    before = shop.read_bytes()
    citations = file_find_citations(root, "ventes", "Order", "Commande")
    impacts = check_citations(citations, ALL_RIGHTS, [])
    assert {(i.kind, i.name, i.effect) for i in impacts} == {
        ("carto_object", "application/APP-BOUTIQUE", "follows")
    }
    with pytest.raises(RenameRefused) as refused:
        check_citations(citations, CitationRights.of({"cartographie:read"}), [])
    assert refused.value.code == "dataset_rename_forbidden"
    file_write_citations(root, citations)
    assert _links(root, "application/APP-BOUTIQUE")["datasets"] == [
        {"domaine": "ventes", "dataset": "Commande"}
    ]
    assert shop.read_bytes() == before


# --- Migration des contrats des flux --------------------------------------------------------------


LEGACY = (
    "# Flux saisi à la main\n"
    "cle: REL-COMMANDES\ntype: flux\nnom: Envoie les commandes\n"
    "source: application/APP-BOUTIQUE\ncible: application/APP-LOGISTIQUE\n"
    "proprietes:\n"
    "  contrats:\n"
    "  - contrat: CTR-COMMANDES\n"
    "    operation: POST /commandes\n"
    "  - contrat: CTR-COMMANDES\n"
    "  canal: 'yes'\n"
)
MIGRATED = (
    "# Flux saisi à la main\n"
    "cle: REL-COMMANDES\ntype: flux\nnom: Envoie les commandes\n"
    "source: application/APP-BOUTIQUE\ncible: application/APP-LOGISTIQUE\n"
    "proprietes:\n"
    "  canal: 'yes'\n"
)


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*.yaml"))}


def test_lecture_avant_migration(root: Path) -> None:
    """Une vue pas encore migrée (branche publiée) : les contrats se lisent à l'ancienne
    place, sans « propriété inconnue »."""
    _write(root, {FLOW: LEGACY})
    space = read_cartographie(root)
    assert space.object_links["flux/REL-COMMANDES"].payload()["contrats"] == [POST, WHOLE]
    assert [p.code for p in space.problems if p.path == FLOW] == []


def test_migration_sans_perte_puis_idempotente(root: Path) -> None:
    """Critère « Migration » : même liste, même ordre, retirée du fichier de l'objet dont le
    reste garde ses octets ; relancée, elle ne change rien."""
    _write(root, {FLOW: LEGACY})
    migrate_flow_contracts(root)
    assert (root / FLOW).read_text("utf-8") == MIGRATED
    assert _links(root, "flux/REL-COMMANDES")["contrats"] == [POST, WHOLE]
    assert read_cartographie(root).allowed_links["flux"] == frozenset({CONTRACT})
    before = _snapshot(root)
    migrate_flow_contracts(root)
    assert _snapshot(root) == before


def test_migration_coche_contrat_sur_le_type(root: Path) -> None:
    """Gael, 14/12/2026 : A, la migration coche « contrat » sur les types de flux qui en
    portent déjà. Étape isolée (`allow_contracts`) : elle garde les autres cases, et ne
    touche pas un type déjà coché."""
    _allow(root, "flux", DOCUMENT)
    allow_contracts(root, ["flux"])
    assert read_cartographie(root).allowed_links["flux"] == frozenset({CONTRACT, DOCUMENT})
    before = _snapshot(root)
    allow_contracts(root, ["flux"])
    assert _snapshot(root) == before


def test_un_type_decoche_apres_migration_n_est_pas_recoche(root: Path) -> None:
    _write(root, {FLOW: LEGACY})
    migrate_flow_contracts(root)
    _allow(root, "flux")
    migrate_flow_contracts(root)
    assert "flux" not in read_cartographie(root).allowed_links


def test_migration_apres_fusion_garde_l_union(root: Path) -> None:
    """Contrats aux deux places (fusion Git) : l'annexe d'abord, sans doublon."""
    _write(
        root,
        {
            FLOW: LEGACY,
            "cartographie/liens/flux/rel-commandes.yaml": (
                "version: 1\ncontrats:\n- contrat: CTR-COMMANDES\n- contrat: CTR-AUTRE\n"
            ),
        },
    )
    assert move_flow_contracts(root) == ["flux"]
    assert _links(root, "flux/REL-COMMANDES")["contrats"] == [
        WHOLE,
        {"contrat": "CTR-AUTRE"},
        POST,
    ]


def test_seul_un_flux_est_migre(root: Path) -> None:
    """Un autre type peut avoir sa propre propriété `contrats` : ce n'est pas un lien."""
    _write(
        root,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
                "properties:\n  contrats:\n    type: string\n"
            ),
            "cartographie/objets/application/app-boutique.yaml": (
                "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique\n"
                "proprietes:\n  contrats: CTR-COMMANDES\n"
            ),
        },
    )
    before = _snapshot(root)
    assert move_flow_contracts(root) == []
    assert _snapshot(root) == before


def test_la_fiche_ne_perd_pas_les_contrats_non_migres(root: Path) -> None:
    """La fiche n'envoie plus `contrats` : ils restent dans le fichier jusqu'à la
    migration. Une valeur différente est refusée : un contrat s'ajoute par les liens."""
    _write(root, {FLOW: LEGACY})
    flow = parse_object(LEGACY)
    renamed = CartoObject(
        key=flow.key,
        type=flow.type,
        name="Envoie les commandes payées",
        source=flow.source,
        target=flow.target,
        properties={"canal": "yes"},
    )
    save_object(root, renamed, create=False)
    assert parse_object((root / FLOW).read_text("utf-8")).properties["contrats"] == [POST, WHOLE]
    other = replace(renamed, properties={"contrats": [WHOLE]})
    with pytest.raises(CartographieError) as refused:
        save_object(root, other, create=False)
    assert [(p.code, p.field) for p in refused.value.problems] == [("property_unknown", "contrats")]
    migrate_flow_contracts(root)
    assert _links(root, "flux/REL-COMMANDES")["contrats"] == [POST, WHOLE]


def test_un_contrat_retire_avant_migration_ne_revient_pas(root: Path) -> None:
    _write(root, {FLOW: LEGACY})
    _allow(root, "flux", CONTRACT)
    file_save_object_links(root, "flux", "REL-COMMANDES", {CONTRACT: [WHOLE]})
    migrate_flow_contracts(root)
    assert _links(root, "flux/REL-COMMANDES")["contrats"] == [WHOLE]


# --- API ---------------------------------------------------------------------------------


PASSWORD = "motdepasse-solide"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(sp, {**_TYPES, **_OBJECTS, **_CONTRACT})
    return sp


def _carto(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie{rest}"


async def _yaml_of(space: ApiSpace, ref: str) -> str:
    answer = await space.client.get(_carto(space, f"/objets/{ref}"))
    assert answer.status_code == 200, answer.text
    text: str = answer.json()["yaml"]
    return text


async def test_api_reglage_liens_et_verrou(space: ApiSpace) -> None:
    """Critères 1, 2 et 5 par l'API : refus nommé sans case, lien posé sur un flux
    verrouillé par sa fiche sans toucher au fichier, puis décoché."""
    links = _carto(space, "/objets/flux/REL-COMMANDES/liens")
    refused = await space.client.put(links, json={"contrats": [POST]})
    assert (refused.status_code, refused.json()["error"]) == (403, "carto_object_link_not_allowed")
    allowed = await space.client.put(
        _carto(space, "/types/flux/liens-permis"), json={"contrat": True}
    )
    assert allowed.json()["liens_permis"] == {
        "contrat": True,
        "dataset": False,
        "documentation": False,
    }
    detail = (await space.client.get(_carto(space, "/types/flux"))).json()
    assert detail["liens_permis"]["contrat"] is True
    locked = await space.client.put(
        _carto(space, "/objets/flux/REL-COMMANDES/verrou"), json={"locked": True}
    )
    assert locked.status_code == 200, locked.text
    before = await _yaml_of(space, "flux/REL-COMMANDES")
    saved = await space.client.put(links, json={"contrats": [POST]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["contrats"] == [{**POST, "broken": ""}]
    assert await _yaml_of(space, "flux/REL-COMMANDES") == before
    contract = (await space.client.get(f"{space.base}/contrats/CTR-COMMANDES")).json()
    assert [(f["ref"], f["operation"]) for f in contract["flows"]] == [
        ("flux/REL-COMMANDES", "POST /commandes")
    ]
    await space.client.put(_carto(space, "/types/flux/liens-permis"), json={})
    kept = (await space.client.get(links)).json()
    assert [c["contrat"] for c in kept["contrats"]] == ["CTR-COMMANDES"]
    again = await space.client.put(links, json={"contrats": [POST, WHOLE]})
    assert again.json()["error"] == "carto_object_link_not_allowed"
    removed = await space.client.put(links, json={"contrats": []})
    assert removed.status_code == 200 and removed.json()["contrats"] == []


async def test_api_citations_d_un_dataset_et_d_une_page(space: ApiSpace) -> None:
    await space.client.put(
        _carto(space, "/types/application/liens-permis"),
        json={"dataset": True, "documentation": True},
    )
    saved = await space.client.put(
        _carto(space, "/objets/application/APP-BOUTIQUE/liens"),
        json={"datasets": [ORDERS], "documentation": [GUIDE]},
    )
    assert saved.status_code == 200, saved.text
    by_domain = await space.client.get(_carto(space, "/liens/citations/domaines/ventes"))
    assert [(o["ref"], o["datasets"]) for o in by_domain.json()["objects"]] == [
        ("application/APP-BOUTIQUE", ["Order"])
    ]
    other = await space.client.get(_carto(space, "/liens/citations/domaines/achats"))
    assert other.json()["objects"] == []
    by_page = await space.client.get(_carto(space, "/liens/citations/documents/architecture/guide"))
    assert [(o["ref"], o["name"]) for o in by_page.json()["objects"]] == [
        ("application/APP-BOUTIQUE", "Boutique")
    ]


async def test_api_migration_au_brouillon(space: ApiSpace) -> None:
    """La migration passe à la première écriture du brouillon, quelle qu'elle soit, et
    coche « contrat » sur le type du flux."""
    forge_edit(space, {FLOW: LEGACY})
    links = _carto(space, "/objets/flux/REL-COMMANDES/liens")
    assert [c["contrat"] for c in (await space.client.get(links)).json()["contrats"]] == [
        "CTR-COMMANDES",
        "CTR-COMMANDES",
    ]
    other = await space.client.put(
        _carto(space, "/objets/application/APP-LOGISTIQUE/verrou"), json={"locked": True}
    )
    assert other.status_code == 200, other.text
    assert "contrats" not in await _yaml_of(space, "flux/REL-COMMANDES")
    read = (await space.client.get(links)).json()
    assert [{k: v for k, v in c.items() if k != "broken"} for c in read["contrats"]] == [
        POST,
        WHOLE,
    ]
    assert read["allowed"]["contrat"] is True


async def test_api_premier_geste_sur_un_flux_non_migre(space: ApiSpace) -> None:
    """Gael, 14/12/2026 : A. Sur une vue pas encore migrée, « contrat » vaut déjà coché pour
    le type d'un flux qui en porte : le premier ajout passe, après les contrats d'avant, et
    la case reste cochée une fois le flux migré."""
    forge_edit(space, {FLOW: LEGACY})
    links = _carto(space, "/objets/flux/REL-COMMANDES/liens")
    assert (await space.client.get(links)).json()["allowed"]["contrat"] is True
    added = {"contrat": "CTR-AUTRE"}
    saved = await space.client.put(links, json={"contrats": [POST, WHOLE, added]})
    assert saved.status_code == 200, saved.text
    assert [{k: v for k, v in c.items() if k != "broken"} for c in saved.json()["contrats"]] == [
        POST,
        WHOLE,
        added,
    ]
    detail = (await space.client.get(_carto(space, "/types/flux"))).json()
    assert detail["liens_permis"]["contrat"] is True
    assert "contrats" not in await _yaml_of(space, "flux/REL-COMMANDES")


async def test_api_un_nouvel_import_ne_retire_pas_les_liens(space: ApiSpace) -> None:
    """Critère 3 : l'application créée par un import, liée à un dataset, puis réimportée
    sous un autre nom : le lien reste."""
    await space.client.put(_carto(space, "/types/application/liens-permis"), json={"dataset": True})
    await _declare(space, "application", IMPORT_TEMPLATE)
    first = await _import(space, "application", b"cle;nom\nAPP-IMPORTEE;Importee\n")
    assert first.status_code == 200, first.text
    links = _carto(space, "/objets/application/APP-IMPORTEE/liens")
    saved = await space.client.put(links, json={"datasets": [ORDERS]})
    assert saved.status_code == 200, saved.text
    again = await _import(space, "application", b"cle;nom\nAPP-IMPORTEE;Renommee\n")
    assert again.json()["modified"] == 1, again.text
    assert "Renommee" in await _yaml_of(space, "application/APP-IMPORTEE")
    read = (await space.client.get(links)).json()
    assert [{k: v for k, v in d.items() if k != "broken"} for d in read["datasets"]] == [ORDERS]


async def test_api_sans_droit_d_ecrire_la_cartographie(app: FastAPI, space: ApiSpace) -> None:
    """Critère « Droits » : lire oui, poser ou retirer non."""
    await space.client.put(_carto(space, "/types/flux/liens-permis"), json={"contrat": True})
    await create_plain_user(app, "lea@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'lea@example.org'")
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur-liens', '{spaces:read,cartographie:read}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, reader)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as lea:
        await login(lea, "lea@example.org", PASSWORD)
        links = _carto(space, "/objets/flux/REL-COMMANDES/liens")
        assert (await lea.get(links)).status_code == 200
        denied = await lea.put(links, json={"contrats": [POST]})
        assert denied.status_code == 403
        denied_type = await lea.put(
            _carto(space, "/types/flux/liens-permis"), json={"contrat": False}
        )
        assert denied_type.status_code == 403


# --- Agent MCP -------------------------------------------------------------------------------


def test_agent_ecrit_les_liens_par_le_meme_service(root: Path) -> None:
    """Critère 8 : même règle par type, même passage sur un objet verrouillé ; un objet
    absent n'a pas de liens."""
    kind = get_document_type("carto_liens")
    location = kind.locate(root, {"type": "flux", "key": "REL-COMMANDES"})
    with pytest.raises(CartographieError) as refused:
        kind.store.write(root, location, {"contrats": [POST]}, create=True)
    assert refused.value.code == "object_link_not_allowed"
    _allow(root, "flux", CONTRACT)
    _lock_imported(root, "flux", "REL-COMMANDES")
    before = (root / FLOW).read_bytes()
    kind.store.write(root, location, {"version": 1, "contrats": [POST]}, create=True)
    read = kind.store.read(root, location)
    assert read is not None and read.content == {"version": 1, "contrats": [POST]}
    assert (root / FLOW).read_bytes() == before
    kind.store.delete(root, location)
    assert kind.store.read(root, location) is None
    with pytest.raises(DocumentError):
        kind.locate(root, {"type": "flux", "key": "REL-ABSENT"})
