"""Diagramme consultable depuis un dataset (ticket docflow 947f7416) et diagrammes ajoutés
à un domaine (ticket 579e0064), par l'API : ce qui est dessiné, ce qui est rangé (la mise
en page seule, ou les datasets choisis et les liens propres), les droits et le brouillon.
Les règles du texte lui-même sont dans `tests/test_domain_diagram.py`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.authz.diagram_types import CLASSES
from ossie_studio.authz.kind_rights import UPDATE, diagram_kind
from ossie_studio.sources.explorer import clear_caches
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space, set_credential
from tests.test_documentation_copies import _as as _with_caps
from tests.test_domain_files_api import _draft_paths
from tests.test_kind_rights_cartographie import _as
from tests.test_kind_rights_curation import CUR_ALL, CUR_READ, _member

A = "modele-a"
B = "modele-b"
FILE = f"domaines/{A}.vue-a.diagram.class.yaml"


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


def _dataset(name: str, *fields: str) -> dict[str, Any]:
    return {
        "name": name,
        "consultable": False,
        "description": f"Le dataset {name}.",
        "fields": [{"name": f, "expression": f, "datatype": "Integer"} for f in fields],
    }


async def _post(sp: ApiSpace, url: str, body: dict[str, Any]) -> None:
    r = await sp.client.post(url, json=body)
    assert r.status_code == 201, r.text


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    """Deux domaines publiés. Dans `modele-a` : Element A → Element B par une relation,
    Element B se référence lui-même, Element C référence Element A ; Element E est seul.
    Dans `modele-b` : Element D."""
    space = await make_api_space(client, app, tmp_path)
    api = f"{space.base}/domains"
    for name in (A, B):
        await _post(space, api, {"name": name, "label": name, "description": "Un modèle."})
    for body in (
        _dataset("Element A", "id", "b_id"),
        _dataset("Element B", "id", "parent"),
        _dataset("Element C", "id", "a"),
        _dataset("Element E", "id"),
    ):
        await _post(space, f"{api}/{A}/datasets", body)
    await _post(space, f"{api}/{B}/datasets", _dataset("Element D", "id"))
    relation = {
        "name": "a_vers_b",
        "from_dataset": "Element A",
        "to_dataset": "Element B",
        "from_columns": ["b_id"],
        "to_columns": ["id"],
    }
    await _post(space, f"{api}/{A}/relationships", relation)
    for name, source, field, target in (
        ("b_parent", "Element B", "parent", "Element B"),
        ("c_a", "Element C", "a", "Element A"),
    ):
        reference = {"name": name, "from_dataset": source, "field": field, "to_dataset": target}
        await _post(space, f"{api}/{A}/references", reference)
    await _publish(space, app, "modèles")
    return space


async def _publish(sp: ApiSpace, app: FastAPI, comment: str) -> None:
    await set_credential(app, sp)
    published = await sp.client.post(f"{sp.base}/draft/publish", json={"comment": comment})
    assert published.status_code == 200, published.text
    assert await _draft_paths(sp) == {}


def _domain(sp: ApiSpace, name: str = A, rest: str = "") -> str:
    return f"{sp.base}/domains/{name}{rest}"


async def _get(sp: ApiSpace, url: str) -> dict[str, Any]:
    r = await sp.client.get(url)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _relations(body: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """Chaque liaison : sa nature, son nom et ses deux bouts (`<domaine>/<dataset>`)."""
    return [(r["kind"], r["name"], r["from"], r["to"]) for r in body["relations"]]


def _key(dataset: str, domain: str = A) -> str:
    return f"{domain}/{dataset}"


# --- Diagramme consultable depuis un dataset (947f7416) --------------------------


async def test_dataset_et_ses_voisins_directs(sp: ApiSpace) -> None:
    """Critères 1, 2 et 8 : le dataset, ses voisins par relation et par référence, et les
    liens entre ces voisins ; une référence se distingue d'une relation (pointillé)."""
    body = await _get(sp, _domain(sp, rest="/datasets/Element A/diagram"))
    assert [e["dataset"] for e in body["entities"]] == ["Element A", "Element B", "Element C"]
    assert all(e["found"] and e["domain"] == A for e in body["entities"])
    ids = {e["dataset"]: e["id"] for e in body["entities"]}
    assert _relations(body) == [
        ("relationship", "a_vers_b", _key("Element A"), _key("Element B")),
        ("reference", "b_parent", _key("Element B"), _key("Element B")),
        ("reference", "c_a", _key("Element C"), _key("Element A")),
    ]
    mermaid = body["mermaid"]
    assert f"  {ids['Element A']} }}o--|| {ids['Element B']} : " in mermaid
    assert f"  {ids['Element C']} }}o..|| {ids['Element A']} : " in mermaid
    # Element E n'est relié à rien : il n'est pas un voisin.
    assert "Element E" not in mermaid and "Element_E" not in body["extend"]["items"]


async def test_dataset_seul_et_dataset_qui_se_reference_lui_meme(sp: ApiSpace) -> None:
    """Critères 3 et 4 : une seule boîte sans erreur ; une liaison sur elle-même, pas de
    boîte en double."""
    alone = await _get(sp, _domain(sp, rest="/datasets/Element E/diagram"))
    assert [e["dataset"] for e in alone["entities"]] == ["Element E"]
    assert alone["relations"] == [] and alone["skipped"] == []
    itself = await _get(sp, _domain(sp, rest="/datasets/Element B/diagram"))
    # Le dataset d'abord, puis ses voisins.
    assert [e["dataset"] for e in itself["entities"]] == ["Element B", "Element A"]
    assert [r["name"] for r in itself["relations"]] == ["a_vers_b", "b_parent"]


async def test_dataset_ou_domaine_introuvable(sp: ApiSpace) -> None:
    """Critère 12 : un lien périmé est un refus nommé, pas une erreur du serveur."""
    for url, code in (
        (_domain(sp, rest="/datasets/Fantôme/diagram"), "dataset_not_found"),
        (_domain(sp, "absent", "/datasets/Element A/diagram"), "domain_not_found"),
    ):
        r = await sp.client.get(url)
        assert (r.status_code, r.json()["error"]) == (404, code), url


async def test_mise_en_page_rangee_portee_par_le_diagramme(sp: ApiSpace) -> None:
    """Critère 5, côté lecture : la mise en page rangée pour le dataset (et elle seule) est
    dans l'annexe de son diagramme ; celle du domaine entier dans le diagramme du domaine."""
    own = {"Element A": {"x": 10, "y": 20}, "Element C": {"x": 300, "y": 20}}
    whole = {"Element A": {"x": 500, "y": 400}}
    layout = _domain(sp, rest="/datasets/Element A/diagram/layout")
    assert (await sp.client.put(layout, json={"positions": own})).status_code == 200
    put = await sp.client.put(_domain(sp, rest="/diagram/layout"), json={"positions": whole})
    assert put.status_code == 200
    body = await _get(sp, _domain(sp, rest="/datasets/Element A/diagram"))
    ids = {e["dataset"]: e["id"] for e in body["entities"]}
    items = body["extend"]["items"]
    assert items[ids["Element A"]]["position"] == own["Element A"]
    assert items[ids["Element C"]]["position"] == own["Element C"]
    assert "position" not in items[ids["Element B"]]
    domain = await _get(sp, _domain(sp, rest="/diagram"))
    placed = {
        e["dataset"]: domain["extend"]["items"][e["id"]].get("position") for e in domain["entities"]
    }
    assert placed == {"Element A": whole["Element A"]} | dict.fromkeys(
        ("Element B", "Element C", "Element E")
    )


async def test_lecture_demande_curation_read(sp: ApiSpace, app: FastAPI) -> None:
    """Critère 11 : mêmes droits que la lecture du domaine."""
    url = _domain(sp, rest="/datasets/Element A/diagram")
    for email, capabilities, expected in (
        ("sans@example.org", ["spaces:read", "sources:read"], 403),
        ("lecture@example.org", ["spaces:read", "curation:read"], 200),
    ):
        person = await _with_caps(app, email, capabilities)
        try:
            assert (await person.get(url)).status_code == expected, email
        finally:
            await person.aclose()


# --- Diagrammes ajoutés à un domaine (579e0064) ----------------------------------


def _object(domain: str, dataset: str, x: int | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"domain": domain, "dataset": dataset}
    if x is not None:
        out["position"] = {"x": x, "y": 40}
    return out


def _ref(domain: str, dataset: str) -> dict[str, str]:
    return {"domain": domain, "dataset": dataset}


async def _create(sp: ApiSpace, name: str = "Vue A") -> dict[str, Any]:
    r = await sp.client.post(_domain(sp, rest="/class-diagrams"), json={"name": name})
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


async def test_creer_lister_et_rouvrir(sp: ApiSpace, app: FastAPI) -> None:
    """Critères 1, 2, 3, 4 et 6 : le fichier du diagramme est le seul changement du
    brouillon ; les liens Ossie sont reconstruits, les liens propres rangés, et aucun
    fichier de domaine ne change."""
    created = await _create(sp)
    assert (created["slug"], created["name"], created["objects"], created["links"]) == (
        "vue-a",
        "Vue A",
        [],
        [],
    )
    assert created["diagram"]["entities"] == [] and created["diagram"]["mermaid"] == "erDiagram\n"
    assert await _draft_paths(sp) == {FILE: "created"}
    listed = await _get(sp, _domain(sp, rest="/class-diagrams"))
    assert listed["diagrams"] == [
        {"slug": "vue-a", "name": "Vue A", "objects": 0, "links": 0, "error": None}
    ]
    # Les datasets proposés : ceux de tous les domaines, chacun avec son domaine.
    assert [(d["domain"], d["dataset"]) for d in listed["datasets"]] == [
        (A, "Element A"),
        (A, "Element B"),
        (A, "Element C"),
        (A, "Element E"),
        (B, "Element D"),
    ]

    document = {
        "name": "Vue A",
        "objects": [
            _object(A, "Element A", 10),
            _object(A, "Element B", 300),
            _object(B, "Element D"),
        ],
        "links": [{"from": _ref(A, "Element A"), "to": _ref(B, "Element D"), "label": "voir"}],
    }
    saved = await sp.client.put(_domain(sp, rest="/class-diagrams/vue-a"), json=document)
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["objects"] == [
        _object(A, "Element A", 10),
        _object(A, "Element B", 300),
        {**_object(B, "Element D"), "position": None},
    ]
    diagram = body["diagram"]
    entities = {e["dataset"]: e for e in diagram["entities"]}
    assert [(e["domain"], e["found"]) for e in diagram["entities"]] == [
        (A, True),
        (A, True),
        (B, True),
    ]
    ids = {name: e["id"] for name, e in entities.items()}
    # Relation et référence du domaine, reconstruites ; le lien propre, à part.
    assert _relations(diagram) == [
        ("relationship", "a_vers_b", _key("Element A"), _key("Element B")),
        ("reference", "b_parent", _key("Element B"), _key("Element B")),
        ("link", "voir", _key("Element A"), _key("Element D", B)),
    ]
    assert entities["Element D"]["key"] == f"{B}/Element D"
    # Critère 3 : une boîte d'un autre domaine porte le nom de son domaine.
    assert f'{ids["Element D"]}["{B} / Element D (virtuel)"]' in diagram["mermaid"]
    items = diagram["extend"]["items"]
    assert items[ids["Element A"]]["position"] == {"x": 10, "y": 40}
    assert "position" not in items[ids["Element D"]]
    # Critère 4 : seul le fichier du diagramme est à publier ; il ne porte ni texte ni lien
    # Ossie.
    assert await _draft_paths(sp) == {FILE: "created"}
    await _publish(sp, app, "vue")
    text = forge_read(sp, FILE) or ""
    assert "a_vers_b" not in text and "erDiagram" not in text and "voir" in text

    # Critère 6 : une relation ajoutée entre-temps dans le domaine apparaît à la réouverture.
    relation = {
        "name": "b_vers_a",
        "from_dataset": "Element B",
        "to_dataset": "Element A",
        "from_columns": ["parent"],
        "to_columns": ["id"],
    }
    await _post(sp, _domain(sp, rest="/relationships"), relation)
    again = await _get(sp, _domain(sp, rest="/class-diagrams/vue-a"))
    assert [r["name"] for r in again["diagram"]["relations"]] == [
        "a_vers_b",
        "b_vers_a",
        "b_parent",
        "voir",
    ]
    assert again["objects"] == body["objects"] and again["links"] == body["links"]


async def test_retirer_un_objet_emporte_ses_liens(sp: ApiSpace) -> None:
    """Critère 5 : le dataset n'est pas touché ; ses liens, propres compris, disparaissent."""
    await _create(sp)
    url = _domain(sp, rest="/class-diagrams/vue-a")
    document = {
        "name": "Vue A",
        "objects": [_object(A, "Element A"), _object(B, "Element D")],
        "links": [{"from": _ref(A, "Element A"), "to": _ref(B, "Element D")}],
    }
    assert (await sp.client.put(url, json=document)).status_code == 200
    removed = await sp.client.put(url, json={**document, "objects": [_object(A, "Element A")]})
    assert removed.status_code == 200, removed.text
    assert removed.json()["links"] == [] and removed.json()["diagram"]["relations"] == []
    assert await _draft_paths(sp) == {FILE: "created"}


async def test_dataset_renomme_suivi_puis_retire_introuvable(sp: ApiSpace) -> None:
    """Critère 7 : un dataset renommé dans le même domaine est suivi ; retiré, sa boîte est
    dite « introuvable », sans erreur."""
    await _create(sp)
    url = _domain(sp, rest="/class-diagrams/vue-a")
    document = {
        "name": "Vue A",
        "objects": [_object(A, "Element A"), _object(A, "Element E", 50)],
        "links": [{"from": _ref(A, "Element E"), "to": _ref(A, "Element A"), "label": "lien"}],
    }
    assert (await sp.client.put(url, json=document)).status_code == 200
    renamed = {
        "name": "Element F",
        "consultable": False,
        "fields": [{"name": "id", "expression": "id", "datatype": "Integer", "previous": "id"}],
        "confirm": True,
    }
    r = await sp.client.put(_domain(sp, rest="/datasets/Element E"), json=renamed)
    assert r.status_code == 200, r.text
    body = await _get(sp, url)
    assert body["objects"][1] == _object(A, "Element F", 50)
    assert body["links"] == [
        {"from": _ref(A, "Element F"), "to": _ref(A, "Element A"), "label": "lien"}
    ]

    assert (await sp.client.delete(_domain(sp, rest="/datasets/Element F"))).status_code == 204
    body = await _get(sp, url)
    lost = body["diagram"]["entities"][1]
    assert (lost["dataset"], lost["found"]) == ("Element F", False)
    assert "Element F (introuvable)" in body["diagram"]["mermaid"]
    assert (
        lost["id"] not in body["diagram"]["extend"]["items"]
        or "reference" not in (body["diagram"]["extend"]["items"][lost["id"]])
    )
    # Le lien propre reste : ses deux bouts sont toujours dans le diagramme.
    assert [r["kind"] for r in body["diagram"]["relations"]] == ["link"]


async def test_renommer_supprimer_et_refus(sp: ApiSpace) -> None:
    """Renommer change le fichier ; un nom pris, un objet invalide ou un diagramme absent
    sont des refus nommés ; supprimer ne retire que le fichier du diagramme."""
    await _create(sp)
    await _create(sp, "Vue B")
    url = _domain(sp, rest="/class-diagrams")
    taken = await sp.client.put(f"{url}/vue-a", json={"name": "Vue B"})
    assert (taken.status_code, taken.json()["error"]) == (409, "class_diagram_name_taken")
    again = await sp.client.post(url, json={"name": "vue a"})
    assert (again.status_code, again.json()["error"]) == (409, "class_diagram_name_taken")
    empty = await sp.client.post(url, json={"name": "!!!"})
    assert (empty.status_code, empty.json()["error"]) == (400, "class_diagram_name_invalid")
    bad = await sp.client.put(
        f"{url}/vue-a", json={"name": "Vue A", "objects": [_object("Pas un domaine", "X")]}
    )
    assert (bad.status_code, bad.json()["error"]) == (400, "class_diagram_object_invalid")
    position = {"name": "Vue A", "objects": [{**_object(A, "Element A"), "position": {"x": "a"}}]}
    refused = await sp.client.put(f"{url}/vue-a", json=position)
    assert (refused.status_code, refused.json()["error"]) == (400, "diagram_position_invalid")

    renamed = await sp.client.put(f"{url}/vue-a", json={"name": "Vue C"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["slug"] == "vue-c"
    assert await _draft_paths(sp) == {
        f"domaines/{A}.vue-b.diagram.class.yaml": "created",
        f"domaines/{A}.vue-c.diagram.class.yaml": "created",
    }
    for method, path in (("GET", "vue-a"), ("PUT", "vue-a"), ("DELETE", "vue-a")):
        r = await sp.client.request(method, f"{url}/{path}", json={"name": "X"})
        assert (r.status_code, r.json()["error"]) == (404, "class_diagram_not_found"), method
    assert (await sp.client.delete(f"{url}/vue-b")).status_code == 204
    assert [d["slug"] for d in (await _get(sp, url))["diagrams"]] == ["vue-c"]
    absent = await sp.client.get(_domain(sp, "absent", "/class-diagrams"))
    assert (absent.status_code, absent.json()["error"]) == (404, "domain_not_found")


async def test_droits_du_type_classes(sp: ApiSpace, app: FastAPI) -> None:
    """Critère 8 : sans le droit de modifier les diagrammes de classes, lecture seule ; avec
    lui (réglage d'équipe), création permise même sans `curation:write`."""
    await _create(sp)
    await _publish(sp, app, "vue")
    url = _domain(sp, rest="/class-diagrams")
    await _member(app, "lecture@example.org", (CUR_READ, {}))
    await _member(app, "sans-classes@example.org", (CUR_ALL, {diagram_kind(CLASSES): []}))
    await _member(app, "classes@example.org", (CUR_READ, {diagram_kind(CLASSES): [UPDATE]}))
    for email, write in (
        ("lecture@example.org", 403),
        ("sans-classes@example.org", 403),
        ("classes@example.org", 201),
    ):
        async with _as(app, email) as person:
            assert (await person.get(url)).status_code == 200, email
            assert (await person.get(f"{url}/vue-a")).status_code == 200, email
            created = await person.post(url, json={"name": "Vue Z"})
            assert created.status_code == write, (email, created.text)
            if write == 403:
                saved = await person.put(f"{url}/vue-a", json={"name": "Vue A"})
                assert saved.status_code == 403, email
                assert (await person.delete(f"{url}/vue-a")).status_code == 403, email
    async with _as(app, "sans-classes@example.org") as person:
        refused = await person.post(url, json={"name": "Vue Y"})
        assert refused.json()["error"] == "kind_forbidden"


# --- Déplacer les boîtes et garder leur position (2edcc93e) ----------------------
#
# Les écrans rangent la place de chaque boîte sous sa clé de rangement (`place` de chaque
# entité servie) : le nom du dataset pour le diagramme du domaine entier et pour celui d'un
# dataset, la clé `<domaine>/<dataset>` pour un diagramme ajouté.


async def _added(sp: ApiSpace) -> str:
    """Un diagramme ajouté « Vue A » : deux datasets de `modele-a` (l'un placé), un de
    `modele-b` (placé), et un lien propre."""
    await _create(sp)
    url = _domain(sp, rest="/class-diagrams/vue-a")
    document = {
        "name": "Vue A",
        "objects": [
            _object(A, "Element A", 10),
            _object(A, "Element B"),
            _object(B, "Element D", 600),
        ],
        "links": [{"from": _ref(A, "Element A"), "to": _ref(B, "Element D"), "label": "voir"}],
    }
    assert (await sp.client.put(url, json=document)).status_code == 200
    return url


def _without_positions(text: str) -> list[str]:
    """Les lignes d'un fichier de diagramme, sans celles des positions."""
    return [
        line
        for line in text.splitlines()
        if line.strip() not in ("position:",) and not line.strip().startswith(("x:", "y:"))
    ]


async def test_chaque_boite_dit_sous_quelle_cle_sa_place_se_range(sp: ApiSpace) -> None:
    """Le domaine entier et un dataset rangent par nom de dataset ; un diagramme ajouté par
    clé de dataset (il montre aussi des datasets d'autres domaines)."""
    whole = await _get(sp, _domain(sp, rest="/diagram"))
    assert [(e["dataset"], e["place"]) for e in whole["entities"]] == [
        (name, name) for name in ("Element A", "Element B", "Element C", "Element E")
    ]
    own = await _get(sp, _domain(sp, rest="/datasets/Element A/diagram"))
    assert own["entities"] and all(e["place"] == e["dataset"] for e in own["entities"])
    url = await _added(sp)
    added = (await _get(sp, url))["diagram"]
    assert [e["place"] for e in added["entities"]] == [
        _key("Element A"),
        _key("Element B"),
        _key("Element D", B),
    ]


async def test_mise_en_page_d_un_diagramme_ajoute(sp: ApiSpace, app: FastAPI) -> None:
    """Critère 3 : les places envoyées sont rangées dans le fichier du diagramme, seul
    changement du brouillon ; ses datasets, son nom et ses liens propres sont inchangés. Une
    boîte sans place envoyée garde la sienne ; une clé qui n'est pas une boîte du diagramme
    est laissée de côté."""
    url = await _added(sp)
    await _publish(sp, app, "vue")
    before = forge_read(sp, FILE) or ""
    positions = {
        _key("Element A"): {"x": 120, "y": 80.5},
        _key("Element B"): {"x": 400, "y": 80},
        _key("Element Z"): {"x": 1, "y": 1},
        "pas une clé": {"x": 2, "y": 2},
    }
    r = await sp.client.put(f"{url}/layout", json={"positions": positions})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["objects"] == [
        {**_object(A, "Element A"), "position": {"x": 120, "y": 80.5}},
        {**_object(A, "Element B"), "position": {"x": 400, "y": 80}},
        _object(B, "Element D", 600),
    ]
    assert body["links"] == [
        {"from": _ref(A, "Element A"), "to": _ref(B, "Element D"), "label": "voir"}
    ]
    assert (body["slug"], body["name"]) == ("vue-a", "Vue A")
    items = body["diagram"]["extend"]["items"]
    ids = {e["dataset"]: e["id"] for e in body["diagram"]["entities"]}
    assert items[ids["Element B"]]["position"] == {"x": 400, "y": 80}
    assert await _draft_paths(sp) == {FILE: "modified"}
    assert (await _get(sp, url))["objects"] == body["objects"]
    await _publish(sp, app, "mise en page")
    after = forge_read(sp, FILE) or ""
    # Seules les positions ont bougé : le reste du fichier est le même, ligne pour ligne.
    assert _without_positions(after) == _without_positions(before)
    assert "x: 120" in after and "Element Z" not in after

    # Les mêmes places renvoyées : rien à publier.
    again = await sp.client.put(f"{url}/layout", json={"positions": positions})
    assert again.status_code == 200 and again.json()["objects"] == body["objects"]
    assert await _draft_paths(sp) == {}


async def test_mise_en_page_d_un_diagramme_ajoute_refus(sp: ApiSpace) -> None:
    """Une valeur invalide est refusée sans rien écrire ; un diagramme ou un domaine absent
    est un refus nommé ; la demande ne porte que des positions."""
    url = await _added(sp)
    paths = await _draft_paths(sp)
    for value in ({"x": "a", "y": 1}, {"x": 1}, [1, 2], None):
        sent = {_key("Element A"): {"x": 5, "y": 5}, _key("Element B"): value}
        r = await sp.client.put(f"{url}/layout", json={"positions": sent})
        assert (r.status_code, r.json()["error"]) == (400, "diagram_position_invalid"), value
    assert await _draft_paths(sp) == paths
    assert (await _get(sp, url))["objects"][0]["position"] == {"x": 10, "y": 40}
    other = await sp.client.put(
        _domain(sp, rest="/class-diagrams/absent/layout"), json={"positions": {}}
    )
    assert (other.status_code, other.json()["error"]) == (404, "class_diagram_not_found")
    gone = await sp.client.put(
        _domain(sp, "absent", "/class-diagrams/vue-a/layout"), json={"positions": {}}
    )
    assert (gone.status_code, gone.json()["error"]) == (404, "domain_not_found")
    extra = await sp.client.put(f"{url}/layout", json={"positions": {}, "links": []})
    assert extra.status_code == 422


async def test_mise_en_page_garde_le_fichier_d_un_diagramme_ecrit_a_la_main(
    sp: ApiSpace,
) -> None:
    """Un diagramme écrit à la main dont le nom ne donne pas le slug de son fichier : ranger
    sa mise en page ne le renomme pas."""
    hand = f"domaines/{A}.vue-x.diagram.class.yaml"
    text = (
        "version: 1\nname: Autre nom\nobjects:\n- domain: modele-a\n  dataset: Element A\n"
        "links: []\n"
    )
    forge_edit(sp, {hand: text})
    url = _domain(sp, rest="/class-diagrams/vue-x")
    r = await sp.client.put(
        f"{url}/layout", json={"positions": {_key("Element A"): {"x": 3, "y": 4}}}
    )
    assert r.status_code == 200, r.text
    assert (r.json()["slug"], r.json()["name"]) == ("vue-x", "Autre nom")
    assert await _draft_paths(sp) == {hand: "modified"}


async def test_ecrire_une_position_demande_le_droit_de_modifier_les_classes(
    sp: ApiSpace, app: FastAPI
) -> None:
    """Critère 5 : sans le droit de modifier les diagrammes de classes, l'API refuse
    l'écriture d'une position dans les trois diagrammes ; avec lui, elle l'accepte."""
    url = await _added(sp)
    await _publish(sp, app, "vue")
    await _member(app, "lecture@example.org", (CUR_READ, {}))
    await _member(app, "sans-classes@example.org", (CUR_ALL, {diagram_kind(CLASSES): []}))
    await _member(app, "classes@example.org", (CUR_READ, {diagram_kind(CLASSES): [UPDATE]}))
    place = {"x": 1, "y": 2}
    writes = (
        (_domain(sp, rest="/diagram/layout"), {"Element A": place}),
        (_domain(sp, rest="/datasets/Element A/diagram/layout"), {"Element A": place}),
        (f"{url}/layout", {_key("Element A"): place}),
    )
    for email, expected in (
        ("lecture@example.org", 403),
        ("sans-classes@example.org", 403),
        ("classes@example.org", 200),
    ):
        async with _as(app, email) as person:
            for target, positions in writes:
                r = await person.put(target, json={"positions": positions})
                assert r.status_code == expected, (email, target, r.text)
    # Ce qui a été refusé n'a rien écrit dans ce qui est publié.
    assert "x: 1\n" not in (forge_read(sp, FILE) or "")


async def test_abandonner_le_brouillon_annule_les_positions(sp: ApiSpace, app: FastAPI) -> None:
    """Critère 8 : les positions déplacées dans les trois diagrammes partent avec le
    brouillon."""
    url = await _added(sp)
    await _publish(sp, app, "vue")
    whole = _domain(sp, rest="/diagram/layout")
    own = _domain(sp, rest="/datasets/Element A/diagram/layout")
    place = {"x": 77, "y": 88}
    assert (await sp.client.put(whole, json={"positions": {"Element A": place}})).is_success
    assert (await sp.client.put(own, json={"positions": {"Element B": place}})).is_success
    moved = await sp.client.put(f"{url}/layout", json={"positions": {_key("Element B"): place}})
    assert moved.is_success
    assert await _draft_paths(sp) == {
        f"domaines/{A}.class.yaml": "created",
        f"domaines/{A}.element-a.class.yaml": "created",
        FILE: "modified",
    }
    reverted = await sp.client.post(f"{sp.base}/draft/revert", json={"all": True})
    assert reverted.status_code == 200, reverted.text
    assert await _draft_paths(sp) == {}
    assert (await _get(sp, whole))["positions"] == {}
    assert (await _get(sp, own))["positions"] == {}
    assert (await _get(sp, url))["objects"][1] == {**_object(A, "Element B"), "position": None}


async def test_un_dataset_ajoute_ensuite_n_a_pas_de_place_les_autres_gardent_la_leur(
    sp: ApiSpace,
) -> None:
    """Critère 6, côté serveur : toutes les places rangées restent dans l'annexe ; le
    dataset ajouté entre-temps n'en a pas, le composant le place sans chevaucher les
    autres."""
    places = {
        name: {"x": 16 + 300 * i, "y": 16}
        for i, name in enumerate(("Element A", "Element B", "Element C", "Element E"))
    }
    put = await sp.client.put(_domain(sp, rest="/diagram/layout"), json={"positions": places})
    assert put.status_code == 200, put.text
    await _post(sp, _domain(sp, rest="/datasets"), _dataset("Element F", "id"))
    body = await _get(sp, _domain(sp, rest="/diagram"))
    placed = {
        e["dataset"]: body["extend"]["items"][e["id"]].get("position") for e in body["entities"]
    }
    assert placed == places | {"Element F": None}


# --- Renommage suivi depuis un autre domaine (c0dff4f6) ---------------------------


async def test_renommer_un_dataset_fait_suivre_les_diagrammes_des_autres_domaines(
    sp: ApiSpace, app: FastAPI
) -> None:
    """Critères 1, 5 et 6, par l'API : « Vue A » de `modele-a` cite `modele-b/Element D`.
    Le renommer en `Element G` dans `modele-b` fait suivre le diagramme dans le même
    brouillon (même position, même lien propre, boîte trouvée) ; un diagramme illisible de
    `modele-a` ne fait pas échouer le renommage. Abandonner le brouillon annule tout."""
    url = await _added(sp)
    await _publish(sp, app, "vue")
    forge_edit(sp, {f"domaines/{A}.casse.diagram.class.yaml": "version: 1\nobjects: x\n"})
    before = await _get(sp, url)
    renamed = {
        "name": "Element G",
        "consultable": False,
        "fields": [{"name": "id", "expression": "id", "datatype": "Integer", "previous": "id"}],
        "confirm": True,
    }
    r = await sp.client.put(_domain(sp, B, "/datasets/Element D"), json=renamed)
    assert r.status_code == 200, r.text

    body = await _get(sp, url)
    assert body["objects"] == [*before["objects"][:2], _object(B, "Element G", 600)]
    assert body["links"] == [
        {"from": _ref(A, "Element A"), "to": _ref(B, "Element G"), "label": "voir"}
    ]
    boxes = {e["key"]: e["found"] for e in body["diagram"]["entities"]}
    assert boxes == {_key("Element A"): True, _key("Element B"): True, _key("Element G", B): True}
    assert "introuvable" not in body["diagram"]["mermaid"]
    draft = await _draft_paths(sp)
    assert draft[FILE] == "modified"
    # Le diagramme suivi et les fichiers de `modele-b`, rien d'autre ; l'illisible est intact.
    assert {path for path in draft if not path.startswith(f"domaines/{B}.")} == {FILE}

    reverted = await sp.client.post(f"{sp.base}/draft/revert", json={"all": True})
    assert reverted.status_code == 200, reverted.text
    assert await _draft_paths(sp) == {}
    assert (await _get(sp, url))["objects"] == before["objects"]
    names = [d["name"] for d in (await _get(sp, _domain(sp, B)))["datasets"]]
    assert names == ["Element D"]
