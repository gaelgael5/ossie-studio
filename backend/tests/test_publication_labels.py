"""Noms des fichiers sur la page Publier (ticket 7027bd01, epic « Publication
compréhensible ») : le nom de l'élément, son genre et son type, à la place d'un chemin seul."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.decision import new_decision_xml
from ossie_studio.cartographie.process import new_process_xml
from ossie_studio.doc_index.extract import index_file
from ossie_studio.doc_index.labels import _is_written, part_of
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

PUBLISHED = {
    TYPE: "title: Application\nx-archimate: ApplicationComponent\ntype: object\n",
    SHOP: "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique en ligne\n",
    STOCK: "cle: APP-STOCK\ntype: application\nnom: Stock\n",
    MODEL: "title: Pays\ntype: object\nproperties:\n  code:\n    type: string\n",
    VALUES: "[]\n",
    CONTRACT: "cle: CTR-COMMANDES\nnom: 'Commandes : suivi'\ndomaine: ventes\n",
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
    async with app.state.pool.acquire() as conn:
        from uuid import UUID

        from ossie_studio.doc_index.queue import PERIODIC, request_pass
        from ossie_studio.doc_index.store import ViewKey

        await request_pass(conn, ViewKey(UUID(space.space_id), UUID(space.branch_id)), PERIODIC)
    await run_passes(app)
    await draft_write(app, space, SHOP, None)
    await _open_page(app, space)
    expected = _label("Boutique en ligne", "carto_objet", "Application")
    row = next(f for f in (await _state(space, "mine"))["files"] if f["path"] == SHOP)
    assert (row["draft"], row["label"]) == ("deleted", expected)
    assert (await _tree(space))[SHOP] == expected
    found = await _state(space, "mine", "boutique EN")
    assert [f["path"] for f in found["files"]] == [SHOP]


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
    ],
)
def test_fichiers_rattaches(path: str, kind: str, owner: str) -> None:
    part = part_of(path)
    assert part is not None
    assert (part.kind, part.owners[0]) == (kind, owner)


@pytest.mark.parametrize(
    "path",
    [SHOP, SOURCE, "domaines/ventes.commandes.dataset.yaml", "contrats/ventes.yaml", "README.md"],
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
