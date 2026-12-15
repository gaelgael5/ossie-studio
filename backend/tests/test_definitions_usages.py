"""« Employé dans » sur la fiche d'une définition (ticket docflow c56a976a, epic
« Définitions d'entreprise » b4ec4298).

À chaque enregistrement d'un document rédigé d'un contrat ou de la description d'un objet
de la cartographie, l'index des documents garde son texte utile ; la fiche d'une
définition liste les documents et les objets dont le texte emploie le terme ou un
synonyme, calculé à la lecture depuis l'index, sans relire `contrats/` ni
`cartographie/`, et sans rien écrire dans les fichiers du dépôt.
"""

from __future__ import annotations

import builtins
import io
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie import service as carto_service
from ossie_studio.cartographie import space as carto_space
from ossie_studio.cartographie.model import CartoObject, dump_object
from ossie_studio.contrats import format as contrats_format
from ossie_studio.definitions.format import conflicts, read_definitions
from ossie_studio.definitions.matching import TEXT_FACT
from ossie_studio.doc_index.extract import INDEXER_VERSION, index_file
from tests.space_fixture import ApiSpace, admin_workdir, forge_edit, make_api_space
from tests.test_definitions import _as

CRM = "application/APP-CRM"
REGLES = ("CTR-VENTES", "regles")

CARTOGRAPHIE: dict[str, str | None] = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    ),
    "cartographie/objets/application/app-crm.yaml": "cle: APP-CRM\ntype: application\nnom: CRM\n",
    "cartographie/objets/application/app-erp.yaml": "cle: APP-ERP\ntype: application\nnom: ERP\n",
}

CLIENT_ACTIF: dict[str, Any] = {
    "key": "client-actif",
    "term": "Client actif",
    "text": "Client ayant commandé dans les 12 derniers mois.",
    "synonyms": ["client en activité"],
}
CA: dict[str, Any] = {"key": "ca", "term": "CA", "text": "Chiffre d'affaires.", "synonyms": []}
CLIENT: dict[str, Any] = {
    "key": "client",
    "term": "Client",
    "text": "Une personne.",
    "synonyms": [],
}

# Le critère : un document de contrat avec le titre « ## CLIENT ACTIF » et « calcul du ca ».
REGLES_TEXT = "## CLIENT ACTIF\n\nLe calcul du ca se fait chaque mois.\n"
CRM_DOC = "Suivi du client en activité."

_MANIFEST = (
    "cle: CTR-VENTES\nnom: Ventes\nformat: openapi\ndocuments:\n"
    "- cle: regles\n  sujet: Règles de calcul\n"
)
_DEFINITION = (
    "cle: client-actif\nterme: Client actif\ndefinition: x\nsynonymes:\n- client en activité\n"
)


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, CARTOGRAPHIE)
    return space


async def _usages(client: AsyncClient, space: ApiSpace, key: str) -> dict[str, Any]:
    answer = await client.get(f"{space.base}/definitions/{key}/emplois")
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


async def _found(
    client: AsyncClient, space: ApiSpace, key: str
) -> tuple[list[Any] | None, list[Any] | None]:
    """Les documents (contrat, clé) et les objets (`type/CLÉ`) qui emploient `key` ; None :
    pas cherché (droit manquant, glossaire sans mot)."""
    body = await _usages(client, space, key)
    documents, objects = body["documents"], body["objects"]
    return (
        None if documents is None else [(d["contract"], d["key"]) for d in documents],
        None if objects is None else [o["ref"] for o in objects],
    )


async def _define(space: ApiSpace, *definitions: dict[str, Any]) -> None:
    for definition in definitions:
        created = await space.client.post(f"{space.base}/definitions", json=definition)
        assert created.status_code == 201, created.text


async def _contract(space: ApiSpace, key: str = "CTR-VENTES", name: str = "Ventes") -> None:
    created = await space.client.post(
        f"{space.base}/contrats",
        json={"key": key, "name": name, "format": "openapi", "domain": "ventes"},
    )
    assert created.status_code == 201, created.text


async def _write_document(
    space: ApiSpace, document: str, text: str, contract: str = "CTR-VENTES"
) -> None:
    base = f"{space.base}/contrats/{contract}/documents"
    if (await space.client.get(f"{base}/{document}")).status_code == 404:
        added = await space.client.post(
            base,
            json={
                "key": document,
                "subject": "Règles de calcul" if document == "regles" else document,
            },
        )
        assert added.status_code == 201, added.text
    written = await space.client.put(f"{base}/{document}/texte", json={"text": text})
    assert written.status_code == 200, written.text


async def _describe(space: ApiSpace, ref: str, name: str, documentation: str) -> None:
    saved = await space.client.put(
        f"{space.base}/cartographie/objets/{ref}",
        json={"name": name, "documentation": documentation, "properties": {}},
    )
    assert saved.status_code == 200, saved.text


# --- Repérage ---------------------------------------------------------------------------------


async def test_document_et_description_reperes_a_l_enregistrement(space: ApiSpace) -> None:
    """Critères de repérage 1 à 3 : le document « ## CLIENT ACTIF … calcul du ca » est
    listé sur la fiche de « Client actif » et sur celle de « CA » ; l'objet décrit avec
    « client en activité » sur celle de « Client actif »."""
    await _define(space, CLIENT_ACTIF, CA)
    await _contract(space)
    await _write_document(space, "regles", REGLES_TEXT)
    await _describe(space, CRM, "CRM", CRM_DOC)

    client_actif = await _usages(space.client, space, "client-actif")
    assert client_actif == {
        "documents": [
            {
                "contract": "CTR-VENTES",
                "contract_name": "Ventes",
                "key": "regles",
                "subject": "Règles de calcul",
            }
        ],
        "objects": [
            {
                "ref": CRM,
                "type": "application",
                "key": "APP-CRM",
                "type_title": "Application",
                "name": "CRM",
                "relation": False,
            }
        ],
    }
    assert await _found(space.client, space, "ca") == ([REGLES], [])


async def test_ne_reperent_rien_cas_pluriel_code_et_liens(space: ApiSpace) -> None:
    """Critère 4 : « CAS », « Clients actifs », un terme dans un bloc de code ou dans un
    lien ne repèrent rien. Critère 5 : « client actif » repère « Client actif », pas
    « Client ». Depuis le ticket 071aa423, « Clients actifs » n'échappe au repérage que
    pluriels coupés (voir `test_pluriels_calcules_reperes`)."""
    no_plurals = {"plurals_enabled": False}
    await _define(space, CLIENT_ACTIF | no_plurals, CA, CLIENT | no_plurals)
    await _contract(space)
    await _write_document(
        space,
        "autre",
        "Un CAS particulier. Des Clients actifs.\n\n"
        "```\nclient actif et CA, un client\n```\n\n"
        "Voir [le client actif](https://exemple.fr/client) et [CA](#ca), `un client actif`.\n",
    )
    await _describe(space, CRM, "CRM", "Des CAS de Clients actifs : [client](https://x.fr/ca).")
    for key in ("client-actif", "ca", "client"):
        assert await _found(space.client, space, key) == ([], []), key

    await _write_document(space, "regles", "Le client actif du mois.")
    assert await _found(space.client, space, "client-actif") == ([REGLES], [])
    assert await _found(space.client, space, "client") == ([], [])


async def test_pluriels_calcules_reperes(space: ApiSpace) -> None:
    """Ticket 071aa423 : « Nos clients actifs » fait apparaître l'objet dans « Employé
    dans » de « Client actif », sans que personne ait saisi le pluriel ; le synonyme
    « client en activité » donne « clients en activité ». La case coupée, plus rien."""
    await _define(space, CLIENT_ACTIF, CLIENT)
    await _contract(space)
    await _write_document(space, "regles", "Le suivi des clients en activité.")
    await _describe(space, CRM, "CRM", "Nos clients actifs.")
    assert await _found(space.client, space, "client-actif") == ([REGLES], [CRM])
    # Le plus long l'emporte : « clients actifs » n'est pas un emploi de « Client ».
    assert await _found(space.client, space, "client") == ([], [])
    fields = {k: v for k, v in CLIENT_ACTIF.items() if k != "key"}
    off = await space.client.put(
        f"{space.base}/definitions/client-actif", json=fields | {"plurals_enabled": False}
    )
    assert off.status_code == 200, off.text
    assert await _found(space.client, space, "client-actif") == ([], [])
    # « Client » garde son propre pluriel : « clients » est maintenant à lui.
    assert await _found(space.client, space, "client") == ([REGLES], [CRM])


async def test_termes_des_cultures_reperes(space: ApiSpace) -> None:
    """Ticket 85b7abe2 (Gael : « souligne-le ») : le terme d'une culture et son pluriel
    font apparaître le document dans « Employé dans » ; une définition qui porte ce même
    nom comme terme le garde pour elle."""
    cultures = [{"culture": "en-GB", "term": "Active customer"}]
    await _define(space, CLIENT_ACTIF | {"cultures": cultures})
    await _contract(space)
    await _write_document(space, "regles", "Our active customers.")
    await _describe(space, CRM, "CRM", "An active customer.")
    assert await _found(space.client, space, "client-actif") == ([REGLES], [CRM])
    english = {"key": "active-customer", "term": "Active customer", "text": "x"}
    await _define(space, english | {"plurals_enabled": False})
    assert await _found(space.client, space, "active-customer") == ([], [CRM])
    assert await _found(space.client, space, "client-actif") == ([REGLES], [])


# --- Mise à jour ------------------------------------------------------------------------------


async def test_terme_ajoute_apres_coup_sans_reenregistrer(app: FastAPI, space: ApiSpace) -> None:
    """Un terme ajouté au glossaire après l'enregistrement d'un texte apparaît, sans
    réenregistrer le texte (le fichier du document ne change pas)."""
    await _define(space, CA)
    await _contract(space)
    await _write_document(space, "regles", "Le stock tampon est recalculé.")
    await _describe(space, CRM, "CRM", "Garde le stock tampon.")
    before = await _tree(app, space)
    await _define(
        space, {"key": "stock-tampon", "term": "Stock tampon", "text": "x", "synonyms": []}
    )
    assert await _found(space.client, space, "stock-tampon") == ([REGLES], [CRM])
    after = await _tree(app, space)
    assert set(after) - set(before) == {"definitions/stock-tampon.yaml"}
    assert {p: v for p, v in after.items() if p in before} == before


async def test_supprime_ou_retire_disparait(space: ApiSpace) -> None:
    """Un terme retiré d'un texte, un document supprimé, un objet supprimé disparaissent
    de « Employé dans »."""
    await _define(space, CLIENT_ACTIF, CA)
    await _contract(space)
    await _write_document(space, "regles", REGLES_TEXT)
    await _describe(space, CRM, "CRM", CRM_DOC)
    assert await _found(space.client, space, "client-actif") == ([REGLES], [CRM])

    await _write_document(space, "regles", "Le calcul du ca se fait chaque mois.\n")
    assert await _found(space.client, space, "client-actif") == ([], [CRM])
    assert await _found(space.client, space, "ca") == ([REGLES], [])
    deleted = await space.client.delete(f"{space.base}/contrats/CTR-VENTES/documents/regles")
    assert deleted.status_code in (200, 204), deleted.text
    assert await _found(space.client, space, "ca") == ([], [])

    await _describe(space, CRM, "CRM", "Plus rien.")
    assert await _found(space.client, space, "client-actif") == ([], [])
    await _describe(space, CRM, "CRM", CRM_DOC)
    assert await _found(space.client, space, "client-actif") == ([], [CRM])
    removed = await space.client.delete(f"{space.base}/cartographie/objets/{CRM}")
    assert removed.status_code in (200, 204), removed.text
    assert await _found(space.client, space, "client-actif") == ([], [])


async def test_illisible_aucune_entree_aucune_erreur(app: FastAPI, space: ApiSpace) -> None:
    """Un document ou un objet illisible ne donne aucune entrée et aucune erreur ; un
    document absent du manifeste de son contrat, ou d'un manifeste illisible, non plus."""
    forge_edit(
        space,
        {
            "definitions/client-actif.yaml": _DEFINITION,
            "cartographie/objets/application/app-bad.yaml": (
                "type: application\ndocumentation: client actif\ncle: [\n"
            ),
            "contrats/ventes.ctr-ventes.contrat.yaml": _MANIFEST
            + "- cle: binaire\n  sujet: Binaire\n",
            "contrats/ventes.ctr-ventes.orphelin.document.md": "Le client actif.\n",
            "contrats/ventes.ctr-casse.contrat.yaml": "cle: [\n",
            "contrats/ventes.ctr-casse.regles.document.md": "Le client actif.\n",
        },
    )
    workdir = await admin_workdir(app, space)

    def write(root: Path) -> None:
        target = root / "contrats/ventes.ctr-ventes.binaire.document.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"Le client actif \xff\xfe\n")

    await workdir.commit_to_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, "a", "a", "x", write
    )
    assert await _found(space.client, space, "client-actif") == ([], [])
    # Le même fichier, lisible, est listé.
    written = await space.client.put(
        f"{space.base}/contrats/CTR-VENTES/documents/binaire/texte",
        json={"text": "Le client actif."},
    )
    assert written.status_code == 200, written.text
    assert await _found(space.client, space, "client-actif") == ([("CTR-VENTES", "binaire")], [])


def _text_fact(path: str, data: bytes) -> Any:
    return (index_file(path, data).facts or {}).get(TEXT_FACT)


def test_extraction_par_fichier() -> None:
    """Le texte utile est extrait du seul fichier ; rien pour un fichier illisible ou sans
    texte ; `INDEXER_VERSION` incrémenté (20)."""
    assert INDEXER_VERSION >= 20
    regles = "contrats/ventes.ctr-a.regles.document.md"
    assert _text_fact(regles, REGLES_TEXT.encode()) == [
        "## CLIENT ACTIF",
        "Le calcul du ca se fait chaque mois.",
    ]
    assert _text_fact(regles, b"client actif \xff") is None
    crm = "cartographie/objets/application/app-crm.yaml"
    described = f"cle: APP-CRM\ntype: application\nnom: CRM\ndocumentation: {CRM_DOC}\n"
    assert _text_fact(crm, described.encode()) == [CRM_DOC]
    assert _text_fact(crm, b"cle: APP-CRM\n") is None
    assert _text_fact(crm, b"cle: [\n") is None
    # Hors du ticket : une description de type, un document collecté dans raw, un
    # fichier rangé ailleurs.
    for path, data in [
        ("cartographie/types/application.schema.yaml", b"description: client actif\n"),
        ("sources/depot/raw/docs/a.md", b"client actif\n"),
        ("cartographie/objets/application/sous/app.yaml", b"documentation: client actif\n"),
        ("contrats/ventes.ctr-a.notes.md", b"client actif\n"),
    ]:
        assert _text_fact(path, data) is None, path


# --- Droits et vues ---------------------------------------------------------------------------


def _published(space: ApiSpace, regles: str = REGLES_TEXT) -> None:
    forge_edit(
        space,
        {
            "definitions/client-actif.yaml": _DEFINITION,
            "cartographie/objets/application/app-crm.yaml": (
                f"cle: APP-CRM\ntype: application\nnom: CRM\ndocumentation: {CRM_DOC}\n"
            ),
            "contrats/ventes.ctr-ventes.contrat.yaml": _MANIFEST,
            "contrats/ventes.ctr-ventes.regles.document.md": regles,
        },
    )


async def test_droits(app: FastAPI, space: ApiSpace) -> None:
    """Sans `contrats:read`, aucune entrée de contrat ; sans `cartographie:read`, aucune
    entrée de cartographie (None : pas cherché, l'écran ne montre pas la section quand
    rien n'est cherché) ; sans `definitions:read`, la fiche est refusée."""
    _published(space)
    cases = [
        (["spaces:read", "definitions:read"], (None, None)),
        (["spaces:read", "definitions:read", "cartographie:read"], (None, [CRM])),
        (["spaces:read", "definitions:read", "contrats:read"], ([REGLES], None)),
        (
            ["spaces:read", "definitions:read", "contrats:read", "cartographie:read"],
            ([REGLES], [CRM]),
        ),
    ]
    for n, (capabilities, expected) in enumerate(cases):
        reader = await _as(app, f"lecteur{n}@example.org", capabilities)
        try:
            assert await _found(reader, space, "client-actif") == expected, capabilities
        finally:
            await reader.aclose()
    outsider = await _as(
        app, "ana@example.org", ["spaces:read", "contrats:read", "cartographie:read"]
    )
    try:
        refused = await outsider.get(f"{space.base}/definitions/client-actif/emplois")
        assert refused.status_code == 403
    finally:
        await outsider.aclose()
    missing = await space.client.get(f"{space.base}/definitions/inconnue/emplois")
    assert (missing.status_code, missing.json()["error"]) == (404, "definition_not_found")


async def test_glossaire_sans_mot_rien_cherche(space: ApiSpace) -> None:
    """Glossaire vide (aucun mot à repérer) : rien n'est cherché, pas de section."""
    _published(space)
    forge_edit(
        space,
        {
            "definitions/client-actif.yaml": None,
            "definitions/tiret.yaml": "cle: tiret\nterme: —\ndefinition: x\n",
        },
    )
    assert await _found(space.client, space, "tiret") == (None, None)


async def test_vue_du_brouillon_ou_de_la_branche_publiee(app: FastAPI, space: ApiSpace) -> None:
    """Ce qui est listé correspond à la vue affichée : le brouillon de la personne, ou la
    branche publiée pour qui n'a pas de brouillon."""
    _published(space)
    await _write_document(space, "regles", "Plus de terme ici.\n")
    await _describe(space, "application/APP-ERP", "ERP", "Le client actif.")
    assert await _found(space.client, space, "client-actif") == ([], [CRM, "application/APP-ERP"])
    reader = await _as(
        app,
        "ana@example.org",
        ["spaces:read", "definitions:read", "contrats:read", "cartographie:read"],
    )
    try:
        assert await _found(reader, space, "client-actif") == ([REGLES], [CRM])
    finally:
        await reader.aclose()


# --- Garanties techniques ---------------------------------------------------------------------


def test_conflits_du_glossaire_comme_avant(tmp_path: Path) -> None:
    """Lire 1 000 définitions ne compare plus chacune à toutes les autres
    (`definitions.format`) : mêmes conflits, dans le même ordre, qu'en les comparant
    toutes."""
    base = tmp_path / "definitions"
    base.mkdir()
    for i in range(1000):
        (base / f"n-{i:04d}.yaml").write_text(
            f"cle: n-{i:04d}\nterme: Notion {i}\ndefinition: x\nsynonymes:\n- syn {i}\n"
        )
    for name, body in [
        ("double", "terme: NOTION 5\nsynonymes:\n- notion 7\n- Syn 9\n"),
        ("synonyme", "terme: syn 3\n"),
        ("vide", "terme: '—'\nsynonymes:\n- '—'\n"),
    ]:
        (base / f"{name}.yaml").write_text(f"cle: {name}\ndefinition: x\n{body}")
    found = read_definitions(tmp_path)
    expected = [
        (found.paths[d.key], c.code, c.args(d.key))
        for d in sorted(found.definitions, key=lambda d: found.paths[d.key])
        for c in conflicts(d, sorted(found.definitions, key=lambda d: found.paths[d.key]))
    ]
    seen = [(p.path, p.code, p.args) for p in found.problems]
    assert seen == expected
    assert len(seen) == 6


async def _tree(app: FastAPI, space: ApiSpace) -> dict[str, bytes]:
    """Les fichiers du dépôt tels que le brouillon de l'administrateur les voit."""
    workdir = await admin_workdir(app, space)

    def read(root: Path) -> dict[str, bytes]:
        return {
            p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(root).parts
        }

    tree: dict[str, bytes] = await workdir.read_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, read
    )
    return tree


async def test_enregistrer_n_ecrit_que_ce_qu_il_ecrit(app: FastAPI, space: ApiSpace) -> None:
    """L'enregistrement d'un document ou d'une description n'écrit que ce qu'il écrit
    sans le repérage : le seul fichier du texte, à l'identique."""
    await _define(space, CLIENT_ACTIF, CA)
    await _contract(space)
    await _write_document(space, "regles", "Brouillon.\n")
    before = await _tree(app, space)
    await _write_document(space, "regles", REGLES_TEXT)
    after = await _tree(app, space)
    path = "contrats/ventes.ctr-ventes.regles.document.md"
    assert {p for p in set(before) | set(after) if before.get(p) != after.get(p)} == {path}
    assert after[path] == REGLES_TEXT.encode()

    before = after
    await _describe(space, CRM, "CRM", CRM_DOC)
    after = await _tree(app, space)
    path = "cartographie/objets/application/app-crm.yaml"
    assert {p for p in set(before) | set(after) if before.get(p) != after.get(p)} == {path}
    expected = CartoObject(key="APP-CRM", type="application", name="CRM", documentation=CRM_DOC)
    assert after[path].decode() == dump_object(expected)
    assert set(yaml.safe_load(after[path])) == {"cle", "type", "nom", "documentation"}
    assert await _found(space.client, space, "client-actif") == ([REGLES], [CRM])


def _no_file_read(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Note chaque lecture d'un fichier de `contrats/` ou de `cartographie/` (par `Path`
    ou par `open`), et refuse les lectures des deux espaces par leurs fichiers."""
    seen: list[str] = []
    real_text, real_bytes, real_open = Path.read_text, Path.read_bytes, Path.open
    real_builtin = builtins.open

    def watched(path: Any) -> None:
        posix = Path(path).as_posix() if isinstance(path, (str, Path)) else ""
        if "/contrats/" in posix or "/cartographie/" in posix:
            seen.append(posix)

    def builtin_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        watched(file)
        return real_builtin(file, *args, **kwargs)

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("les fichiers des contrats et de la cartographie ne sont pas lus")

    def read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        watched(self)
        return real_text(self, *args, **kwargs)

    def read_bytes(self: Path) -> bytes:
        watched(self)
        return real_bytes(self)

    def open_(self: Path, *args: Any, **kwargs: Any) -> Any:
        watched(self)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(Path, "open", open_)
    monkeypatch.setattr(builtins, "open", builtin_open)
    monkeypatch.setattr(io, "open", builtin_open)
    monkeypatch.setattr(carto_space, "read_cartographie", forbidden)
    monkeypatch.setattr(carto_service, "read_cartographie", forbidden)
    for name in ("read_contracts", "load_contracts", "read_contract"):
        monkeypatch.setattr(contrats_format, name, forbidden)
    return seen


async def test_sans_lire_contrats_ni_cartographie(
    space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le calcul de « Employé dans » ne lit aucun fichier de `contrats/` ni de
    `cartographie/`, avec un glossaire de 1 000 termes et 500 textes (250 descriptions
    d'objets, 250 documents de contrat)."""
    files: dict[str, str | None] = {"definitions/client-actif.yaml": _DEFINITION}
    for i in range(999):
        files[f"definitions/notion-{i:03d}.yaml"] = (
            f"cle: notion-{i:03d}\nterme: Notion {i:03d}\ndefinition: x\n"
            f"synonymes:\n- synonyme {i:03d}\n"
        )
    for i in range(250):
        files[f"cartographie/objets/application/app-{i:03d}.yaml"] = (
            f"cle: APP-{i:03d}\ntype: application\nnom: Application {i:03d}\n"
            f"documentation: La notion {i:03d} du client actif.\n"
        )
    for c in range(25):
        manifest = f"cle: CTR-{c:02d}\nnom: Contrat {c:02d}\nformat: openapi\ndocuments:\n"
        for d in range(10):
            manifest += f"- cle: doc-{d}\n  sujet: Document {d}\n"
            files[f"contrats/ventes.ctr-{c:02d}.doc-{d}.document.md"] = (
                f"# Synonyme {c * 10 + d:03d}\n\nLe client en activité, voir `client actif`.\n"
            )
        files[f"contrats/ventes.ctr-{c:02d}.contrat.yaml"] = manifest
    forge_edit(space, files)

    # Une première lecture met l'index à jour (il lit alors les fichiers du dépôt).
    expected = await _usages(space.client, space, "client-actif")
    assert (len(expected["objects"]), len(expected["documents"])) == (250, 250)
    assert expected["objects"][0]["ref"] == "application/APP-000"
    assert expected["documents"][0] == {
        "contract": "CTR-00",
        "contract_name": "Contrat 00",
        "key": "doc-0",
        "subject": "Document 0",
    }

    seen = _no_file_read(monkeypatch)
    started = time.perf_counter()
    again = await _usages(space.client, space, "client-actif")
    elapsed = time.perf_counter() - started
    assert again == expected
    assert await _found(space.client, space, "notion-007") == (
        [("CTR-00", "doc-7")],
        ["application/APP-007"],
    )
    assert await _found(space.client, space, "notion-123") == (
        [("CTR-12", "doc-3")],
        ["application/APP-123"],
    )
    assert seen == []
    assert elapsed < 5.0
