"""Remarques : suivre l'objet (epic « Remarques », ticket 5). Une remarque vaut pour
l'espace ; elle suit les déplacements, renommages et suppressions publiés sur la branche
de base. Les critères d'acceptation sont cités. Décor de `test_remarks.py` (Ana, Bob…)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.remarks.follow import (
    MAX_CANDIDATES,
    _move,
    candidate_paths,
    find_renames,
    follow_published_tree,
    property_found,
)
from ossie_studio.spaces.branch_service import db_create_branch
from tests.space_fixture import (
    ApiSpace,
    admin_workdir,
    forge_edit,
    forge_read,
    make_api_space,
    set_credential,
)
from tests.test_remarks import OBJ, REMARKS, _as, _commit, _create, _person, _root

BASE = "work/principale"
BOOK = "cle: LIV-1\ntype: livre\nnom: Un livre\ndocumentation: Un roman.\nproprietes:\n  editeur: Acme\n  format: poche\n"  # noqa: E501
RENAMED = "cartographie/objets/livre/liv-1-bis.yaml"
MOVED = "cartographie/objets/roman/liv-1.yaml"
# Renommer un objet change sa clé (et son fichier) ; le déplacer change son type (et son
# répertoire).
BOOK_RENAMED = BOOK.replace("cle: LIV-1\n", "cle: LIV-1-BIS\n")
BOOK_MOVED = BOOK.replace("type: livre\n", "type: roman\n")


def _type(title: str) -> str:
    return (
        f"title: {title}\nx-archimate: BusinessObject\ntype: object\nproperties:\n"
        "  editeur: {type: string}\n  format: {type: string}\n  collection: {type: string}\n"
    )


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    await _person(app, "ana@example.org", REMARKS)
    _commit(
        sp,
        {
            "cartographie/types/livre.schema.yaml": _type("Livre"),
            "cartographie/types/roman.schema.yaml": _type("Roman"),
            OBJ: BOOK,
        },
        "ana@example.org",
    )
    return sp


async def _remark(app: FastAPI, sp: ApiSpace, **body: object) -> str:
    async with _as(app, "ana@example.org") as ana:
        status, created = await _create(ana, sp, **body)
    assert status == 201, created
    return str(created["id"])


async def _row(app: FastAPI, remark_id: str) -> dict[str, Any]:
    async with app.state.pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM remarks WHERE id = $1", uuid.UUID(remark_id))
        kinds = await conn.fetch(
            "SELECT kind FROM remark_messages WHERE remark_id = $1 ORDER BY created_at, id",
            uuid.UUID(remark_id),
        )
    assert row is not None
    return {**dict(row), "kinds": [k["kind"] for k in kinds]}


async def _listed(app: FastAPI, sp: ApiSpace, path: str) -> list[str]:
    async with _as(app, "ana@example.org") as ana:
        response = await ana.get(_root(sp), params={"path": path})
    assert response.status_code == 200, response.text
    return [r["id"] for r in response.json()["remarks"]]


async def _draft(app: FastAPI, sp: ApiSpace, edits: dict[str, str | None]) -> None:
    """Écrit dans le brouillon de l'administrateur : chemin → contenu, None pour supprimer
    (un renommage : l'ancien supprimé, le nouveau écrit)."""
    workdir = await admin_workdir(app, sp)

    def write(root: Path) -> None:
        for rel, text in edits.items():
            target = root / rel
            if text is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)

    await workdir.commit_to_branch(
        uuid.UUID(sp.space_id), BASE, sp.url, "x", None, "a", "a", "écrit", write
    )


async def _publisher(app: FastAPI, sp: ApiSpace, *extra: str) -> None:
    """L'administrateur publie (avec « relire et fusionner » : fusion immédiate)."""
    await set_credential(app, sp)
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"p-{uuid.uuid4().hex[:6]}",
            ["spaces:read", "spaces:publish", "cartographie:read", *extra],
        )
        await conn.execute("UPDATE users SET profile_id = $1 WHERE is_bootstrap", profile)


async def _publish(app: FastAPI, sp: ApiSpace, edits: dict[str, str | None]) -> dict[str, Any]:
    await _draft(app, sp, edits)
    response = await sp.client.post(f"{sp.base}/draft/publish", json={"comment": "Publication"})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _compare_base(app: FastAPI, sp: ApiSpace) -> None:
    """Ossie-studio relit la base (comme à l'ouverture d'une page) : la vue publiée est
    comparée à Git."""
    app.state.workdir_manager.forget_alignment(uuid.UUID(sp.space_id), BASE)
    workdir = await admin_workdir(app, sp)
    await workdir.indexed_view(uuid.UUID(sp.space_id), BASE, sp.url, "x", None)


# --- Critères 1, 2, 7 : déplacer, renommer ----------------------------------------------


async def test_critere_1_renommage_suivi_a_la_publication_seulement(
    app: FastAPI, space: ApiSpace
) -> None:
    whole = await _remark(app, space)
    on_name = await _remark(app, space, property_path="nom")
    await _publisher(app, space, "spaces:pr_merge")
    # Dans le brouillon : rien ne bouge.
    await _draft(app, space, {OBJ: None, RENAMED: BOOK_RENAMED})
    assert (await _row(app, whole))["path"] == OBJ
    # Publié : les remarques suivent, et apparaissent sur la fiche au nouveau chemin.
    response = await space.client.post(
        f"{space.base}/draft/publish", json={"comment": "Renomme le livre"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "merged"
    assert forge_read(space, RENAMED) is not None and forge_read(space, OBJ) is None
    for remark in (whole, on_name):
        row = await _row(app, remark)
        assert row["path"] == RENAMED and row["resolved_at"] is None
        assert row["orphaned_at"] is None
    assert set(await _listed(app, space, RENAMED)) == {whole, on_name}
    assert await _listed(app, space, OBJ) == []
    # La relecture de la base qui suit ne défait rien.
    await _compare_base(app, space)
    assert (await _row(app, whole))["path"] == RENAMED
    assert (await _row(app, whole))["orphaned_at"] is None


async def test_critere_2_et_7_deplacement_puis_second_renommage(
    app: FastAPI, space: ApiSpace
) -> None:
    remark = await _remark(app, space)
    await _publisher(app, space, "spaces:pr_merge")
    await _publish(app, space, {OBJ: None, MOVED: BOOK_MOVED})
    assert (await _row(app, remark))["path"] == MOVED
    last = "cartographie/objets/roman/liv-1-ter.yaml"
    third = BOOK_MOVED.replace("cle: LIV-1\n", "cle: LIV-1-TER\n") + "  collection: Poche\n"
    await _publish(app, space, {MOVED: None, last: third})
    row = await _row(app, remark)
    assert row["path"] == last and row["resolved_at"] is None
    assert await _listed(app, space, last) == [remark]


# --- Critères 3, 4 : supprimer ----------------------------------------------------------


async def test_critere_3_suppression_publiee_resout_les_ouvertes(
    app: FastAPI, space: ApiSpace
) -> None:
    opened = await _remark(app, space)
    done = await _remark(app, space)
    async with _as(app, "ana@example.org") as ana:
        assert (await ana.post(f"{_root(space)}/{done}/resolve")).status_code == 200
    before = await _row(app, done)
    await _publisher(app, space, "spaces:pr_merge")
    await _publish(app, space, {OBJ: None})
    row = await _row(app, opened)
    assert row["resolved_at"] is not None and row["resolved_by"] is None
    assert row["kinds"] == ["message", "object_deleted"]
    # Déjà résolue : rien ne change (ni date, ni message).
    after = await _row(app, done)
    assert after["resolved_at"] == before["resolved_at"] and after["kinds"] == before["kinds"]
    # Le message système se lit dans la conversation.
    async with _as(app, "ana@example.org") as ana:
        detail = (await ana.get(f"{_root(space)}/{opened}")).json()
    assert detail["state"] == "resolved"
    assert [m["kind"] for m in detail["messages"]] == ["message", "object_deleted"]


async def test_critere_4_propriete_supprimee_resolue_objet_entier_intact(
    app: FastAPI, space: ApiSpace
) -> None:
    on_format = await _remark(app, space, property_path="proprietes.format")
    on_publisher = await _remark(app, space, property_path="proprietes.editeur")
    whole = await _remark(app, space)
    await _publisher(app, space, "spaces:pr_merge")
    await _publish(app, space, {OBJ: BOOK.replace("  format: poche\n", "")})
    row = await _row(app, on_format)
    assert row["resolved_at"] is not None and row["kinds"] == ["message", "property_deleted"]
    for untouched in (on_publisher, whole):
        row = await _row(app, untouched)
        assert row["resolved_at"] is None and row["orphaned_at"] is None
        assert row["kinds"] == ["message"]


# --- Critère 5 : un fichier disparu hors d'Ossie-studio ---------------------------------


async def test_critere_5_push_direct_rend_orpheline_sans_resoudre(
    app: FastAPI, space: ApiSpace
) -> None:
    whole = await _remark(app, space)
    on_format = await _remark(app, space, property_path="proprietes.format")
    other = "cartographie/objets/livre/liv-2.yaml"
    _commit(space, {other: "cle: LIV-2\ntype: livre\nnom: Autre\n"}, "ana@example.org")
    on_other = await _remark(app, space, path=other, property_path="nom")
    await _compare_base(app, space)
    # Hors d'Ossie : le fichier supprimé, la propriété retirée de l'autre.
    forge_edit(space, {OBJ: None, other: "cle: LIV-2\ntype: livre\n"})
    await _compare_base(app, space)
    for remark in (whole, on_format, on_other):
        row = await _row(app, remark)
        assert row["orphaned_at"] is not None and row["resolved_at"] is None
        assert row["kinds"] == ["message"]
    async with _as(app, "ana@example.org") as ana:
        detail = (await ana.get(f"{_root(space)}/{whole}")).json()
        mine = (await ana.get("/api/me/remarks")).json()["remarks"]
    assert detail["state"] == "orphan"
    # « Mes remarques » la montre orpheline (Ana est l'autrice, pas destinataire : la liste
    # ne porte que les remarques où l'on est tagué, elle se lit par l'API de la remarque).
    assert all(r["state"] == "orphan" for r in mine if r["id"] == whole)
    # L'objet revient : la remarque n'est plus orpheline.
    forge_edit(space, {other: "cle: LIV-2\ntype: livre\nnom: Autre\n"})
    await _compare_base(app, space)
    assert (await _row(app, on_other))["orphaned_at"] is None
    assert (await _row(app, whole))["orphaned_at"] is not None


async def test_push_direct_reconnu_comme_deplacement_suivi(app: FastAPI, space: ApiSpace) -> None:
    """Un déplacement poussé hors d'Ossie-studio et reconnu (contenu proche) : la remarque
    suit plutôt que de devenir orpheline."""
    remark = await _remark(app, space)
    await _compare_base(app, space)
    forge_edit(space, {OBJ: None, MOVED: BOOK_MOVED})
    await _compare_base(app, space)
    row = await _row(app, remark)
    assert row["path"] == MOVED and row["orphaned_at"] is None


async def test_suppression_publiee_apres_orpheline_resout(app: FastAPI, space: ApiSpace) -> None:
    """Ordre inverse : la base relue d'abord (orpheline), puis la publication réglée."""
    remark = await _remark(app, space)
    await _compare_base(app, space)
    await _publisher(app, space, "spaces:pr_merge")
    await _publish(app, space, {OBJ: None})
    await _compare_base(app, space)
    row = await _row(app, remark)
    assert row["resolved_at"] is not None and row["kinds"] == ["message", "object_deleted"]


SECOND = "cartographie/objets/livre/liv-2.yaml"
# Un autre livre du même type : beaucoup de lignes en commun avec le premier.
BOOK_2 = BOOK.replace("cle: LIV-1\n", "cle: LIV-2\n").replace("Un livre", "Un autre livre")


async def test_push_direct_un_autre_objet_renomme_n_emmene_pas_la_remarque(
    app: FastAPI, space: ApiSpace
) -> None:
    """LIV-1 renommé et LIV-2 supprimé dans le même push : le fichier renommé ressemble aux
    deux, il revient à LIV-1 (le plus proche), et la remarque de LIV-2 devient orpheline au
    lieu de passer sur un autre objet."""
    _commit(space, {SECOND: BOOK_2}, "ana@example.org")
    remark = await _remark(app, space, path=SECOND)
    await _compare_base(app, space)
    forge_edit(space, {OBJ: None, SECOND: None, RENAMED: BOOK_RENAMED})
    await _compare_base(app, space)
    row = await _row(app, remark)
    assert row["path"] == SECOND and row["orphaned_at"] is not None


async def test_push_direct_objet_sans_rapport_reste_orpheline(
    app: FastAPI, space: ApiSpace
) -> None:
    remark = await _remark(app, space)
    await _compare_base(app, space)
    other = BOOK.replace("cle: LIV-1\n", "cle: LIV-4\n").replace("Un roman.", "Un essai.")
    forge_edit(
        space,
        {OBJ: None, "cartographie/objets/livre/liv-4.yaml": other.replace("Un livre", "Un essai")},
    )
    await _compare_base(app, space)
    row = await _row(app, remark)
    assert row["path"] == OBJ and row["orphaned_at"] is not None


async def test_publication_supprime_un_objet_et_en_renomme_un_autre(
    app: FastAPI, space: ApiSpace
) -> None:
    _commit(space, {SECOND: BOOK_2}, "ana@example.org")
    remark = await _remark(app, space, path=SECOND)
    await _publisher(app, space, "spaces:pr_merge")
    await _publish(app, space, {OBJ: None, SECOND: None, RENAMED: BOOK_RENAMED})
    row = await _row(app, remark)
    assert row["path"] == SECOND and row["kinds"] == ["message", "object_deleted"]


async def test_chemin_illisible_n_arrete_pas_le_suivi_des_autres(
    app: FastAPI, space: ApiSpace, caplog: pytest.LogCaptureFixture
) -> None:
    """Une remarque dont le dernier segment est `²` sur une liste, et une remarque sur un
    objet déplacé par la même publication : la seconde suit le déplacement."""
    listed = BOOK_2 + "  editeurs: [Acme, Globex]\n"
    schema = _type("Livre") + "  editeurs: {type: array, items: {type: string}}\n"
    _commit(
        space,
        {"cartographie/types/livre.schema.yaml": schema, SECOND: listed},
        "ana@example.org",
    )
    odd = await _remark(app, space, path=SECOND, property_path="proprietes.editeurs.\u00b2")
    whole = await _remark(app, space)
    await _publisher(app, space, "spaces:pr_merge")
    await _publish(
        app,
        space,
        {OBJ: None, MOVED: BOOK_MOVED, SECOND: listed.replace("Un autre livre", "Un tome")},
    )
    assert (await _row(app, whole))["path"] == MOVED
    assert (await _row(app, odd))["path"] == SECOND
    assert "remarks_follow_publication_failed" not in caplog.text


# --- Critère 6 : une publication qui n'arrive pas sur la base ---------------------------


async def test_critere_6_publication_en_attente_ne_touche_rien(
    app: FastAPI, space: ApiSpace
) -> None:
    remark = await _remark(app, space)
    await _publisher(app, space)  # ni ouverture ni fusion de PR : « prête pour la fusion »
    body = await _publish(app, space, {OBJ: None, RENAMED: BOOK_RENAMED})
    assert body["outcome"] == "ready"
    await _compare_base(app, space)
    row = await _row(app, remark)
    assert row["path"] == OBJ and row["resolved_at"] is None and row["orphaned_at"] is None


async def test_autre_branche_ne_touche_rien(app: FastAPI, space: ApiSpace) -> None:
    """Décision de Gael : seule la branche de base de l'espace fait suivre les remarques."""
    remark = await _remark(app, space)
    async with app.state.pool.acquire() as conn:
        child = await db_create_branch(conn, uuid.UUID(space.space_id), "Essai", "essai", "child")

    async def nothing(_blobs: list[str]) -> dict[str, bytes]:
        return {}

    async with app.state.pool.acquire() as conn:
        await follow_published_tree(conn, uuid.UUID(space.space_id), child.id, {}, nothing)
    row = await _row(app, remark)
    assert row["path"] == OBJ and row["orphaned_at"] is None


# --- Règles pures, critère 8 ------------------------------------------------------------


def test_reconnaitre_un_deplacement() -> None:
    old = BOOK.encode()
    renames = find_renames(
        {OBJ: old},
        {
            RENAMED: BOOK_RENAMED.encode(),
            "cartographie/objets/livre/sans-rapport.yaml": b"cle: X\nnom: Rien\n",
        },
    )
    assert renames == {OBJ: RENAMED}
    # Trop différent : pas un déplacement.
    assert find_renames({OBJ: old}, {RENAMED: b"cle: Z\ntype: autre\n"}) == {}
    # Un fichier apparu ne sert qu'une fois ; à égalité, le même nom l'emporte.
    twice = find_renames({OBJ: old, "a/liv-1.yaml": old}, {MOVED: old})
    assert list(twice.values()) == [MOVED] and len(twice) == 1


def test_critere_8_candidats_bornes() -> None:
    arrived = [f"cartographie/objets/x/o-{i}.yaml" for i in range(5000)]
    arrived.append("cartographie/objets/roman/liv-1.yaml")
    wanted = candidate_paths([OBJ], arrived)
    assert len(wanted) <= MAX_CANDIDATES
    assert "cartographie/objets/roman/liv-1.yaml" in wanted


def test_propriete_trouvee() -> None:
    data = BOOK.encode()
    assert property_found(data, "nom") is True
    assert property_found(data, "proprietes.editeur") is True
    assert property_found(data, "proprietes.collection") is False
    assert property_found(b"cle: X\nproprietes:\n  a.b: 1\n", "proprietes.a.b") is True
    assert property_found(b"# Un document\n\nDu texte.", "nom") is None


EDITORS = b"cle: APP-1\nproprietes:\n  editeurs: [Acme, Globex]\n"


@pytest.mark.parametrize(
    "segment", ["\u00b2", "\u2460", "\u0663", "-1", "1.5", "", "1" * 20, "\uff11"]
)
def test_indice_illisible_non_trouve_sans_exception(segment: str) -> None:
    """Un segment que `int` ne lit pas comme un indice ASCII ne fait jamais échouer la
    lecture : sur une liste, la propriété n'est pas trouvée."""
    assert property_found(EDITORS, f"proprietes.editeurs.{segment}") is False


def test_indice_de_liste_inchange() -> None:
    assert property_found(EDITORS, "proprietes.editeurs.1") is True
    assert property_found(EDITORS, "proprietes.editeurs.5") is False
    # Sur un objet (et non une liste), `²` reste une clé comme une autre.
    square = "cle: X\nproprietes:\n  surface:\n    \u00b2: 12\n".encode()
    assert property_found(square, "proprietes.surface.\u00b2") is True


async def test_deplacement_vers_un_autre_type_emmene_le_type_enregistre(
    app: FastAPI, space: ApiSpace
) -> None:
    """Le type enregistré avec la remarque (qui décide quand elle est orpheline) suit un
    objet qui change de type en se déplaçant ; celui d'une relation (ses extrémités)
    reste tel quel."""
    whole = await _remark(app, space)
    other = await _remark(app, space)
    moved = "cartographie/objets/revue/liv-1.yaml"
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE remarks SET object_kinds = $2 WHERE id = $1",
            uuid.UUID(whole),
            ["cartographie-objet:livre"],
        )
        await conn.execute(
            "UPDATE remarks SET object_kinds = $2 WHERE id = $1",
            uuid.UUID(other),
            ["cartographie-objet:auteur", "cartographie-objet:editeur"],
        )
        assert await _move(conn, uuid.UUID(space.space_id), {OBJ: moved}) == 2
    assert (await _row(app, whole))["object_kinds"] == ["cartographie-objet:revue"]
    row = await _row(app, other)
    assert row["path"] == moved
    assert row["object_kinds"] == ["cartographie-objet:auteur", "cartographie-objet:editeur"]
