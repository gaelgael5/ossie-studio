"""Noms des fichiers sur la page Publier (tickets 7027bd01 et 24e04c21, epic « Publication
compréhensible ») : le nom de l'élément, son genre et son type, à la place d'un chemin seul."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.decision import new_decision_xml
from ossie_studio.cartographie.process import new_process_xml
from ossie_studio.doc_index.extract import INDEXER_VERSION, index_file
from ossie_studio.doc_index.labels import _PARTS, _is_written, part_of
from ossie_studio.doc_index.names import _NAMED, FACT, file_facts
from ossie_studio.doc_index.queue import PERIODIC, request_pass
from ossie_studio.doc_index.store import A_VALIDER, ViewKey
from tests.space_fixture import ApiSpace, draft_write, forge_edit, make_api_space, run_passes

TYPE = "cartographie/types/application.schema.yaml"
SHOP = "cartographie/objets/application/app-boutique.yaml"
STOCK = "cartographie/objets/application/app-stock.yaml"
LINKS = "cartographie/liens/application/app-boutique.yaml"
MODEL = "referentiels/pays/modele.schema.yaml"
VALUES = "referentiels/pays/valeurs.json"
CONTRACT = "contrats/ventes.ctr-commandes.contrat.yaml"
VERSION = "contrats/ventes.ctr-commandes.1.0@passerelle.version.yaml"
SOURCE = "sources/caisse/manifest.yaml"
CARTO_DOMAIN = "cartographie/domaines/rayons.yaml"
CONTRACT_DOMAIN = "contrats/ventes.yaml"
IMPORT = "contrats-imports/caisse/contrat.yaml"
IMPORT_VERSION = "contrats-imports/caisse/versions/1.0.yaml"

PUBLISHED = {
    TYPE: "title: Application\nx-archimate: ApplicationComponent\ntype: object\n",
    SHOP: "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique en ligne\n",
    STOCK: "cle: APP-STOCK\ntype: application\nnom: Stock\n",
    MODEL: "title: Pays\ntype: object\nproperties:\n  code:\n    type: string\n",
    VALUES: "[]\n",
    CONTRACT: "cle: CTR-COMMANDES\nnom: 'Commandes : suivi'\ndomaine: ventes\n",
}
# Les fichiers à nom que le registre ne connaît pas (ticket 24e04c21).
NAMED = {
    CARTO_DOMAIN: "libelle: Rayons de la boutique\nmembres: []\n",
    CONTRACT_DOMAIN: "libelle: Ventes en ligne\n",
    IMPORT: "cle: CAISSE\nnom: 'API : caisse'\nformat: openapi\nversions: []\n",
    IMPORT_VERSION: "openapi: 3.0.0\ninfo: {title: Autre titre, version: '1.0'}\npaths: {}\n",
}
NAMED_LABELS = {
    CARTO_DOMAIN: ("Rayons de la boutique", "carto_domaine"),
    CONTRACT_DOMAIN: ("Ventes en ligne", "contrat_domaine"),
    IMPORT: ("API : caisse", "contrat_import"),
    # Une version porte le nom de son contrat, pas le titre écrit dans le fichier déposé.
    IMPORT_VERSION: ("API : caisse", "contrat_import_version"),
}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, dict(PUBLISHED))
    return api_space


async def _open_page(app: FastAPI, space: ApiSpace) -> None:
    answer = await space.client.post(f"{space.base}/draft/validation/passes")
    assert answer.status_code == 200, answer.text
    await run_passes(app)


async def _state(space: ApiSpace, filter_name: str = "all", q: str = "") -> dict[str, Any]:
    answer = await space.client.get(
        f"{space.base}/draft/validation/state", params={"filter": filter_name, "q": q}
    )
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


async def _table(space: ApiSpace) -> dict[str, dict[str, Any]]:
    return {f["path"]: f["label"] for f in (await _state(space))["files"]}


async def _tree(space: ApiSpace) -> dict[str, dict[str, Any]]:
    answer = await space.client.get(f"{space.base}/draft/labels")
    assert answer.status_code == 200, answer.text
    labels: dict[str, dict[str, Any]] = answer.json()["labels"]
    return labels


def _label(name: str | None, kind: str | None, type_name: str | None = None) -> dict[str, Any]:
    return {"name": name, "kind": kind, "type_name": type_name}


async def test_nom_genre_et_type_dans_les_deux_listes(app: FastAPI, space: ApiSpace) -> None:
    """Un élément modifié : son nom, son genre et, pour un objet, le titre de son type. Un
    nom changé dans le brouillon est celui du brouillon."""
    await draft_write(
        app, space, SHOP, {"cle": "APP-BOUTIQUE", "type": "application", "nom": "Boutique 2"}
    )
    await draft_write(app, space, LINKS, {"liens": []})
    await _open_page(app, space)
    table = await _table(space)
    assert table[SHOP] == _label("Boutique 2", "carto_objet", "Application")
    assert table[STOCK] == _label("Stock", "carto_objet", "Application")
    assert table[TYPE] == _label("Application", "carto_type")
    assert await _tree(space) == {
        SHOP: _label("Boutique 2", "carto_objet", "Application"),
        # Le fichier des liens d'un objet porte le nom de l'objet.
        LINKS: _label("Boutique 2", "carto_liens"),
    }


async def test_fichier_rattache_prend_le_nom_de_son_element(app: FastAPI, space: ApiSpace) -> None:
    """Les valeurs d'un référentiel portent le nom du référentiel, une version de contrat
    celui du contrat, même si son nom contient « : »."""
    await draft_write(app, space, VERSION, {"version": "1.0"})
    await _open_page(app, space)
    table = await _table(space)
    assert table[MODEL] == _label("Pays", "referentiel_modele")
    assert table[VALUES] == _label("Pays", "referentiel_valeurs")
    assert table[CONTRACT] == _label("Commandes : suivi", "contrat")
    assert (await _tree(space))[VERSION] == _label("Commandes : suivi", "contrat_version")


async def test_repertoire_et_prereglage_ont_leur_nom(app: FastAPI, space: ApiSpace) -> None:
    """Un répertoire de la documentation et un préréglage de nommage ne sont pas des
    documents du registre, mais l'index garde leur nom."""
    folder, preset = "documentation/guides/repertoire.yaml", "sources/tickets.naming.yaml"
    forge_edit(space, {folder: "titre: Les guides\n", preset: "label: 'Tickets : caisse'\n"})
    await _open_page(app, space)
    table = await _table(space)
    assert table[folder] == _label("Les guides", "documentation_repertoire")
    assert table[preset] == _label("Tickets : caisse", "prereglage_nommage")
    assert [f["path"] for f in (await _state(space, "all", "les guides"))["files"]] == [folder]


async def _publish_pass(app: FastAPI, space: ApiSpace) -> None:
    """La vue publiée est dans l'index, comme après une publication."""
    async with app.state.pool.acquire() as conn:
        await request_pass(conn, ViewKey(UUID(space.space_id), UUID(space.branch_id)), PERIODIC)
    await run_passes(app)


async def test_domaines_et_contrats_d_import_ont_leur_nom(app: FastAPI, space: ApiSpace) -> None:
    """Critères 1, 2, 4 et 6 du ticket 24e04c21 : les deux listes, un nom changé dans le
    brouillon, une version modifiée seule, et la recherche par nom et par chemin."""
    forge_edit(space, dict(NAMED))
    await draft_write(app, space, CARTO_DOMAIN, {"libelle": "Rayons 2", "membres": []})
    await draft_write(app, space, IMPORT_VERSION, {"openapi": "3.0.1"})
    await _open_page(app, space)
    expected = {p: _label(*label) for p, label in NAMED_LABELS.items()}
    expected[CARTO_DOMAIN] = _label("Rayons 2", "carto_domaine")
    table = await _table(space)
    assert {p: table[p] for p in NAMED} == expected
    assert await _tree(space) == {p: expected[p] for p in (CARTO_DOMAIN, IMPORT_VERSION)}

    async def found(q: str) -> list[str]:
        return sorted(f["path"] for f in (await _state(space, "all", q))["files"])

    assert await found("rayons 2") == [CARTO_DOMAIN]
    assert await found("VENTES en ligne") == [CONTRACT_DOMAIN]
    assert await found("api : caisse") == [IMPORT, IMPORT_VERSION]
    assert await found("contrats-imports/") == [IMPORT, IMPORT_VERSION]


async def test_index_d_avant_ce_ticket_refait_sans_revalider(app: FastAPI, space: ApiSpace) -> None:
    """Critères 3 et 7 : un espace indexé avant la mise à jour montre les noms dès que sa page
    est ouverte, y compris celui d'un élément supprimé, que seule la version publiée porte.
    Aucun fichier n'est réécrit, aucun fichier validé ne redevient « à valider »."""
    forge_edit(space, dict(NAMED))
    await _publish_pass(app, space)
    await draft_write(app, space, CONTRACT_DOMAIN, None)
    await _open_page(app, space)
    statuses = "SELECT view_id, path, status, content_id FROM doc_index_file ORDER BY 1, 2"
    async with app.state.pool.acquire() as conn:
        before = await conn.fetch(statuses)
        await conn.execute(
            "UPDATE doc_index_content SET indexer_version = $1, facts = facts - $2::text",
            INDEXER_VERSION - 1,
            FACT,
        )
    assert (await _table(space))[CARTO_DOMAIN] == _label(None, "carto_domaine")
    await space.client.post(f"{space.base}/draft/validation/passes")
    async with app.state.pool.acquire() as conn:
        assert (
            await conn.fetchval("SELECT count(*) FROM doc_index_file WHERE status = $1", A_VALIDER)
            == 0
        )
    await run_passes(app)
    async with app.state.pool.acquire() as conn:
        assert await conn.fetch(statuses) == before
    table = await _table(space)
    assert {p: table[p] for p in NAMED} == {p: _label(*v) for p, v in NAMED_LABELS.items()}
    assert table[CONTRACT] == _label("Commandes : suivi", "contrat")


@pytest.mark.parametrize(
    "text",
    [
        "description: sans nom\n",
        "{key}:\n",
        "{key}: '  '\n",
        "{key}: 2024\n",
        "{key}: [a, b]\n",
        "- {key}\n",
        "{key}: 'cassé\n",
        # Des valeurs que leur type ne permet pas, ou une imbrication sans fin : le lecteur YAML
        # lève autre chose qu'une erreur de syntaxe.
        "{key}: 2026-13-45\n",
        "{key}: flux\ndate: 2026-13-45\n",
        "{key}: !!int abc\n",
        "{key}: !!int ''\n",
        "{key}: !!bool abc\n",
        "{key}: !!timestamp abc\n",
        "{key}: " + "[" * 5000 + "\n",
    ],
)
async def test_nom_absent_ou_illisible_montre_le_chemin(
    app: FastAPI, space: ApiSpace, text: str
) -> None:
    """Critère 5 : la ligne garde son genre, sans nom, et la page s'ouvre. Un seul fichier
    mal écrit ne doit pas la fermer à tout l'espace."""
    preset = "sources/tickets.naming.yaml"
    files = {CARTO_DOMAIN: "libelle", IMPORT: "nom", CONTRACT: "nom", preset: "label"}
    forge_edit(space, {p: text.replace("{key}", key) for p, key in files.items()})
    # Un modèle dont le nom écrit est aussi son identifiant : son texte est relu en YAML.
    model = "cartographie/modeles/flux.modele.yaml"
    forge_edit(space, {model: text.replace("{key}", "nom") + "slug: flux\n"})
    await _open_page(app, space)
    table = await _table(space)
    assert {p: table[p]["name"] for p in files} == dict.fromkeys(files)
    assert table[CARTO_DOMAIN]["kind"] == "carto_domaine"
    assert model in table


def test_nom_ecrit_sur_plusieurs_lignes_ou_hors_utf8() -> None:
    """Un nom rédigé à la main sur plusieurs lignes se lit en entier, sur une seule ; un
    fichier qui n'est pas en UTF-8 n'a pas de nom."""
    folded = b"nom: >-\n  Commandes de la\n  boutique\ncle: CTR-COMMANDES\n"
    assert file_facts(CONTRACT, folded) == {FACT: "Commandes de la boutique"}
    assert file_facts(CONTRACT, b"nom: \xff\n") is None


def test_les_autres_fichiers_n_ont_pas_de_nom_a_part() -> None:
    """Seuls les fichiers hors registre : ni une version, ni un fichier au nom invalide."""
    for path in (IMPORT_VERSION, VERSION, SHOP, "cartographie/domaines/Pas Valide.yaml"):
        assert file_facts(path, b"nom: Caisse\nlibelle: Caisse\n") is None


def test_l_ecran_traduit_chaque_genre_de_fichier() -> None:
    """Critère 10 : chaque genre donné par le serveur a son libellé, dans les deux langues."""
    locales = Path(__file__).parents[2] / "frontend" / "src" / "locales"
    kinds = {kind for _p, kind, _o in _PARTS} | {named.kind for _m, named in _NAMED}
    for lang in ("fr", "en"):
        text = (locales / f"{lang}.ts").read_text(encoding="utf-8")
        blocks = re.findall(r"^    (?:fileKind|gsType): \{\n(.*?)^    \},$", text, re.M | re.S)
        shown = set(re.findall(r"^      (\w+):", "".join(blocks), re.M))
        assert kinds - shown == set(), lang


async def test_sans_nom_connu_l_ecran_recoit_un_nom_vide(app: FastAPI, space: ApiSpace) -> None:
    """Fichier illisible, objet sans nom, fichier que rien ne reconnaît : pas de nom (l'écran
    montre le chemin), pas d'erreur, et jamais la clé donnée pour un nom."""
    unnamed = "cartographie/objets/application/app-vide.yaml"
    unknown = "notes/liste.txt"
    forge_edit(
        space,
        {SOURCE: "slug: [cassé", unnamed: "cle: APP-VIDE\ntype: application\n", unknown: "x\n"},
    )
    await draft_write(app, space, unknown, "y")
    await _open_page(app, space)
    table = await _table(space)
    assert table[SOURCE]["name"] is None
    assert table[unnamed] == _label(None, "carto_objet", "Application")
    assert (await _tree(space))[unknown]["name"] is None


async def test_nom_egal_a_la_cle_reste_un_nom(app: FastAPI, space: ApiSpace) -> None:
    """Un objet dont le nom écrit est le même que sa clé garde ce nom."""
    same = "cartographie/objets/application/caisse.yaml"
    forge_edit(space, {same: "cle: CAISSE\ntype: application\nnom: CAISSE\n"})
    await _open_page(app, space)
    assert (await _table(space))[same] == _label("CAISSE", "carto_objet", "Application")


async def test_element_supprime_garde_son_nom_publie(app: FastAPI, space: ApiSpace) -> None:
    """Un élément supprimé dans le brouillon porte le nom de la version publiée, et la
    recherche le trouve par ce nom."""
    await _publish_pass(app, space)
    await draft_write(app, space, SHOP, None)
    await _open_page(app, space)
    expected = _label("Boutique en ligne", "carto_objet", "Application")
    row = next(f for f in (await _state(space, "mine"))["files"] if f["path"] == SHOP)
    assert (row["draft"], row["label"]) == ("deleted", expected)
    assert (await _tree(space))[SHOP] == expected
    found = await _state(space, "mine", "boutique EN")
    assert [f["path"] for f in found["files"]] == [SHOP]


async def test_element_supprime_nomme_meme_si_la_version_publiee_n_est_pas_indexee(
    app: FastAPI, space: ApiSpace
) -> None:
    """La page Publier est la première ouverte de l'espace : elle nomme quand même un élément
    supprimé, dont seule la version publiée porte le nom."""
    await draft_write(app, space, SHOP, None)
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM doc_index_view")
    await _open_page(app, space)
    assert (await _tree(space))[SHOP] == _label("Boutique en ligne", "carto_objet", "Application")


async def test_recherche_par_nom_et_par_chemin(app: FastAPI, space: ApiSpace) -> None:
    """La recherche trouve par le nom affiché, y compris celui de l'élément auquel le
    fichier est rattaché, et toujours par le chemin."""
    await draft_write(app, space, VERSION, {"version": "1.0"})
    await _open_page(app, space)

    async def found(q: str) -> list[str]:
        return sorted(f["path"] for f in (await _state(space, "all", q))["files"])

    assert await found("boutique en") == [SHOP]
    assert await found("objets/application") == [SHOP, STOCK]
    assert VERSION in await found("commandes : suivi")
    assert await found("introuvable") == []


async def test_nom_pas_encore_connu_puis_donne_par_la_validation(
    app: FastAPI, space: ApiSpace
) -> None:
    """Sans brouillon : aucun nom. Un fichier que l'index ne connaît pas encore n'a pas de
    nom ; la passe suivante le lui donne."""
    assert await _tree(space) == {}
    new = "cartographie/objets/application/app-rayons.yaml"
    await draft_write(
        app, space, new, {"cle": "APP-RAYONS", "type": "application", "nom": "Rayons"}
    )
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM doc_index_view")
    assert await _tree(space) == {new: _label(None, None)}
    await _open_page(app, space)
    assert (await _tree(space))[new] == _label("Rayons", "carto_objet", "Application")


@pytest.mark.parametrize(
    ("path", "kind", "owner"),
    [
        (
            "cartographie/sequences/achat.mmd",
            "sequence",
            "cartographie/sequences/achat.extend.yaml",
        ),
        (
            "cartographie/types/application.extend.yaml",
            "carto_type_extend",
            "cartographie/types/application.schema.yaml",
        ),
        (
            "domaines/ventes.commandes.extend.yaml",
            "dataset_extend",
            "domaines/ventes.commandes.dataset.yaml",
        ),
        (
            "domaines/ventes.flux.diagram.class.yaml",
            "domaine_diagramme",
            "domaines/ventes.domain.yaml",
        ),
        (
            "sources/caisse/assets/tickets/Ligne.extend.yaml",
            "schema_asset_extend",
            "sources/caisse/assets/tickets/Ligne.schema.yaml",
        ),
        (
            "documentation/guide/accueil.extend.yaml",
            "documentation_annexe",
            "documentation/guide/accueil.md",
        ),
        (IMPORT_VERSION, "contrat_import_version", IMPORT),
        # Un fichier hors registre porte son propre nom.
        (CARTO_DOMAIN, "carto_domaine", CARTO_DOMAIN),
        (CONTRACT_DOMAIN, "contrat_domaine", CONTRACT_DOMAIN),
        (IMPORT, "contrat_import", IMPORT),
    ],
)
def test_fichiers_rattaches(path: str, kind: str, owner: str) -> None:
    part = part_of(path)
    assert part is not None
    assert (part.kind, part.owners[0]) == (kind, owner)


@pytest.mark.parametrize(
    "path",
    [SHOP, SOURCE, "domaines/ventes.commandes.dataset.yaml", "contrats/A_B.yaml", "README.md"],
)
def test_fichiers_a_leur_propre_nom(path: str) -> None:
    assert part_of(path) is None


# Un élément nommé comme son identifiant, par type de document : chemin et contenu.
NAMED_AS_THEIR_KEY = {
    "carto_objet": ("cartographie/objets/application/caisse.yaml", "cle: CAISSE\nnom: CAISSE\n"),
    "carto_type": ("cartographie/types/caisse.schema.yaml", "title: caisse\n"),
    "carto_modele": ("cartographie/modeles/caisse.modele.yaml", "slug: caisse\nnom: caisse\n"),
    "processus": ("cartographie/processus/caisse.bpmn", new_process_xml("CAISSE", "CAISSE")),
    "decision": ("cartographie/decisions/caisse.dmn", new_decision_xml("CAISSE", "CAISSE")),
    "sequence": ("cartographie/sequences/caisse.extend.yaml", "version: 1\nnom: CAISSE\n"),
    "definition": ("definitions/caisse.yaml", "terme: caisse\ndefinition: Un tiroir.\n"),
    "referentiel_modele": ("referentiels/caisse/modele.schema.yaml", "title: caisse\n"),
    "source": ("sources/caisse/manifest.yaml", "slug: caisse\nlabel: caisse\ntype: git\n"),
    "domaine": ("domaines/caisse.domain.yaml", "version: 1\nname: caisse\nlabel: caisse\n"),
    "documentation": ("documentation/caisse.md", "# caisse\n"),
    "theme": ("themes/caisse/manifest.yaml", "slug: caisse\nlabel: caisse\n"),
    "theme_document": ("themes/ventes/caisse.md", "# caisse\n"),
    "tag": ("governance/tags/caisse.yaml", "id: caisse\nlabel: caisse\n"),
}


@pytest.mark.parametrize("document_type", NAMED_AS_THEIR_KEY)
def test_un_nom_egal_a_l_identifiant_est_reconnu(document_type: str) -> None:
    """L'index nomme un document sans nom par son identifiant : le nom vraiment écrit doit
    s'en distinguer, sinon l'écran cacherait un nom, ou montrerait une clé."""
    path, text = NAMED_AS_THEIR_KEY[document_type]
    found = index_file(path, text.encode())
    document = found.documents[0]
    assert document.document_type == document_type
    assert document.name in document.identity.values()
    assert _is_written(document_type, {**(found.facts or {}), "fields": document.fields})
    # Illisible, ou sans nom écrit : le nom donné par l'index n'est que l'identifiant.
    unnamed = re.sub(
        r"^(nom|title|label|terme): .*\n|^# .*\n| name=\"CAISSE\"", "", text, flags=re.M
    )
    assert unnamed != text
    # Un thème ou une définition lisibles sans nom s'appellent partout par leur identifiant.
    kept = document_type in ("definition", "theme")
    for data in (b"\xff\xfe", *([] if kept else [unnamed.encode()])):
        found = index_file(path, data)
        fields = found.documents[0].fields if found.documents else {}
        assert not _is_written(document_type, {**(found.facts or {}), "fields": fields})
