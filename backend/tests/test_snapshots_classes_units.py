"""Exposer un diagramme de datasets, sans base (ticket 91a40b5e) : la clé d'un diagramme, ses
pointeurs dans son fichier de mise en page (`*.class.yaml`), gardés par toutes les écritures
du domaine, et l'empreinte de ce qu'il montre.

Décision de Gael du 10 décembre 2026 : l'empreinte est calculée sur le contenu généré (texte
Mermaid, annexe, schémas des datasets, domaines cités par un diagramme ajouté) ; les GUID
vont dans le fichier de mise en page du diagramme, pas dans un fichier de plus."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from ossie_studio.domains.derive import remove_dataset
from ossie_studio.domains.documents import (
    CLASS_SCHEMA,
    DIAGRAM_SCHEMA,
    AddedDiagram,
    DiagramObject,
    Domain,
    DomainError,
    read_added_diagram,
    read_domain,
    write_added_diagram,
    write_added_layout,
    write_diagram_pointers,
    write_domain,
    write_layout,
)
from ossie_studio.domains.manual import DatasetInput, FieldInput, save_manual_dataset
from ossie_studio.snapshots import classes as classes_module
from ossie_studio.snapshots.classes import (
    inputs_digest,
    parse_key,
    pointers_path,
    relocate,
    touched_domains,
    valid_key,
)
from ossie_studio.snapshots.genres import (
    CLASSES,
    GENRES,
    clear_fingerprint_memo,
    document_of,
    fingerprint,
)
from ossie_studio.snapshots.pointers import read_pointers
from ossie_studio.snapshots.store import Snapshot, SnapshotStore
from ossie_studio.snapshots.sync import (
    REMOVED,
    STALE,
    apply_merged,
    candidates,
    classify,
    concerned,
    fingerprints,
    relocations,
)
from tests.test_domain_files import _doc, _names, _put, _ventes
from tests.test_snapshots_units import _snapshot

GENRE = GENRES[CLASSES]
ID1 = "11111111-1111-4111-8111-111111111111"
ID2 = "22222222-2222-4222-8222-222222222222"
POSITIONS = {"Client web": {"x": 40, "y": 60}}


def _domain(root: Path, name: str = "ventes") -> Domain:
    found = read_domain(root, name)
    assert found is not None
    return found


def _written(root: Path) -> Domain:
    write_domain(root, _ventes())
    return _domain(root)


def _autre(root: Path) -> None:
    """Un second domaine, dont un dataset est cité par un diagramme ajouté de `ventes`."""
    other = _ventes()
    other.name = "autre"
    other.relationships = []
    write_domain(root, other)


def _added(root: Path, name: str = "Vue A") -> AddedDiagram:
    objects = [
        DiagramObject("ventes", "Client web", {"x": 10, "y": 20}),
        DiagramObject("autre", "Commande", None),
    ]
    return write_added_diagram(root, _domain(root), AddedDiagram("", name, objects, []))


def _class_snapshot(key: str, fp: str) -> Snapshot:
    base = _snapshot()
    return (
        Snapshot.from_dict(
            {
                **base.as_dict(),
                "genre": CLASSES,
                "key": key,
                "document": pointers_path(key),
                "view": None,
                "fingerprint": fp,
            }
        )
        or base
    )


# --- Clé et pointeurs ----------------------------------------------------------------


def test_cle_d_un_diagramme_de_datasets() -> None:
    assert pointers_path("ventes") == "domaines/ventes.class.yaml"
    assert pointers_path("ventes/Client web") == "domaines/ventes.client-web.class.yaml"
    assert pointers_path("ventes:vue-a") == "domaines/ventes.vue-a.diagram.class.yaml"
    # Un nom de dataset peut porter un deux-points : le premier séparateur après le domaine
    # (qui n'a ni « / » ni « : ») dit le genre de diagramme.
    target = parse_key("ventes/Client: web")
    assert target is not None and (target.kind, target.domain, target.name) == (
        "dataset",
        "ventes",
        "Client: web",
    )
    for good in ("ventes", "ventes/Client web", "ventes:vue-a"):
        assert valid_key(good)
    for bad in ("", "Ventes", "../x", "ventes/", "ventes:", "ventes:Vue A", "ventes/!!!",
                "ventes/a\nb", "ventes:../x"):  # fmt: skip
        assert not valid_key(bad)
    # Aucun fichier de domaine n'est le document d'un diagramme : ce qu'il montre est généré.
    assert document_of("domaines/ventes.class.yaml") is None
    assert document_of("domaines/ventes.domain.yaml") is None
    Draft202012Validator.check_schema(CLASS_SCHEMA)
    Draft202012Validator.check_schema(DIAGRAM_SCHEMA)


def test_pointeurs_dans_la_mise_en_page_du_domaine(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    write_diagram_pointers(tmp_path, "ventes.class.yaml", [ID1])
    # Le fichier est une mise en page valide : version, positions (aucune), GUID.
    assert _doc(tmp_path, "ventes.class.yaml") == {
        "version": 1,
        "positions": {},
        "cliches": [ID1],
    }
    assert read_pointers(tmp_path, "domaines/ventes.class.yaml") == [ID1]
    # Ranger la mise en page garde les GUID ; plus aucune position non plus.
    write_layout(tmp_path, domain, POSITIONS)
    assert _doc(tmp_path, "ventes.class.yaml")["cliches"] == [ID1]
    write_layout(tmp_path, domain, {})
    assert _doc(tmp_path, "ventes.class.yaml") == {
        "version": 1,
        "positions": {},
        "cliches": [ID1],
    }
    # Le dernier GUID parti, sans position : plus de fichier, comme avant.
    write_diagram_pointers(tmp_path, "ventes.class.yaml", [])
    assert "ventes.class.yaml" not in _names(tmp_path)
    # Avec des positions, le fichier reste, sans la clé `cliches`.
    write_layout(tmp_path, domain, POSITIONS)
    write_diagram_pointers(tmp_path, "ventes.class.yaml", [ID1, ID2])
    write_diagram_pointers(tmp_path, "ventes.class.yaml", [])
    assert _doc(tmp_path, "ventes.class.yaml") == {"version": 1, "positions": POSITIONS}


def test_pointeurs_d_un_fichier_ecrit_a_la_main_invalide_refuses(tmp_path: Path) -> None:
    _written(tmp_path)
    _put(tmp_path, "ventes.class.yaml", {"version": 1, "positions": {}, "texte": "x"})
    with pytest.raises(DomainError) as refused:
        write_diagram_pointers(tmp_path, "ventes.class.yaml", [ID1])
    assert refused.value.code == "class_document_invalid"
    with pytest.raises(DomainError) as other:
        write_diagram_pointers(tmp_path, "ventes.domain.yaml", [ID1])
    assert other.value.code == "draft_path_invalid"


def test_renommer_un_dataset_emporte_ses_pointeurs(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    write_layout(tmp_path, domain, POSITIONS, "Client web")
    write_diagram_pointers(tmp_path, "ventes.client-web.class.yaml", [ID1])
    write_diagram_pointers(tmp_path, "ventes.class.yaml", [ID2])
    data = DatasetInput("Client", source="crm.client", fields=[FieldInput("id", "id")])
    save_manual_dataset(domain, data, "Client web")
    write_domain(tmp_path, domain)
    assert "ventes.client-web.class.yaml" not in _names(tmp_path)
    assert _doc(tmp_path, "ventes.client.class.yaml") == {
        "version": 1,
        "positions": {"Client": POSITIONS["Client web"]},
        "cliches": [ID1],
    }
    assert _doc(tmp_path, "ventes.class.yaml")["cliches"] == [ID2]
    # Le cliché suit le diagramme renommé : son GUID est dans le fichier du nouveau nom.
    assert relocate(tmp_path, "ventes/Client web", ID1) == "ventes/Client"
    assert relocate(tmp_path, "ventes/Client web", ID2) is None


def test_pointeurs_sans_position_suivent_aussi_le_dataset(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    write_diagram_pointers(tmp_path, "ventes.client-web.class.yaml", [ID1])
    data = DatasetInput("Client", source="crm.client", fields=[FieldInput("id", "id")])
    save_manual_dataset(domain, data, "Client web")
    write_domain(tmp_path, domain)
    assert _doc(tmp_path, "ventes.client.class.yaml") == {
        "version": 1,
        "positions": {},
        "cliches": [ID1],
    }


def test_retirer_un_dataset_emporte_ses_pointeurs(tmp_path: Path) -> None:
    domain = _written(tmp_path)
    write_diagram_pointers(tmp_path, "ventes.client-web.class.yaml", [ID1])
    write_diagram_pointers(tmp_path, "ventes.class.yaml", [ID2])
    assert remove_dataset(domain, "Client web")
    write_domain(tmp_path, domain)
    # Le diagramme du dataset n'existe plus : son fichier part, et le lien avec lui à la
    # fusion (règle commune de l'epic). Celui du domaine garde le sien.
    assert "ventes.client-web.class.yaml" not in _names(tmp_path)
    assert _doc(tmp_path, "ventes.class.yaml")["cliches"] == [ID2]
    assert fingerprint(tmp_path, GENRE, "ventes/Client web") is None
    assert relocate(tmp_path, "ventes/Client web", ID1) is None


def test_un_diagramme_ajoute_garde_ses_pointeurs(tmp_path: Path) -> None:
    _written(tmp_path)
    _autre(tmp_path)
    _added(tmp_path)
    write_diagram_pointers(tmp_path, "ventes.vue-a.diagram.class.yaml", [ID1])
    domain = _domain(tmp_path)
    stored = read_added_diagram(tmp_path, domain, "vue-a")
    assert stored is not None and stored.pointers == [ID1]
    # L'écran renvoie le document entier, sans les GUID : ils restent.
    resent = AddedDiagram("vue-a", "Vue A", stored.objects[:1], [])
    write_added_diagram(tmp_path, domain, resent, previous="vue-a")
    assert _doc(tmp_path, "ventes.vue-a.diagram.class.yaml")["cliches"] == [ID1]
    write_added_layout(tmp_path, domain, "vue-a", {"ventes/Client web": {"x": 1, "y": 2}})
    assert _doc(tmp_path, "ventes.vue-a.diagram.class.yaml")["cliches"] == [ID1]
    # Renommé, le diagramme change de fichier : ses GUID le suivent.
    write_added_diagram(tmp_path, domain, AddedDiagram("", "Vue B", resent.objects, []), "vue-a")
    assert "ventes.vue-a.diagram.class.yaml" not in _names(tmp_path)
    assert _doc(tmp_path, "ventes.vue-b.diagram.class.yaml")["cliches"] == [ID1]
    assert relocate(tmp_path, "ventes:vue-a", ID1) == "ventes:vue-b"
    # Un dataset cité renommé est suivi dans le diagramme ajouté (c0dff4f6) : ses GUID aussi.
    data = DatasetInput("Client", source="crm.client", fields=[FieldInput("id", "id")])
    save_manual_dataset(domain, data, "Client web")
    write_domain(tmp_path, domain)
    doc = _doc(tmp_path, "ventes.vue-b.diagram.class.yaml")
    assert doc["objects"][0]["dataset"] == "Client" and doc["cliches"] == [ID1]
    # Retirer le dernier GUID ne retire jamais le diagramme lui-même.
    write_diagram_pointers(tmp_path, "ventes.vue-b.diagram.class.yaml", [])
    assert "cliches" not in _doc(tmp_path, "ventes.vue-b.diagram.class.yaml")
    # Un diagramme ajouté absent du brouillon : rien n'est créé.
    write_diagram_pointers(tmp_path, "ventes.absent.diagram.class.yaml", [ID2])
    assert "ventes.absent.diagram.class.yaml" not in _names(tmp_path)


# --- Empreinte ---------------------------------------------------------------------------


def _prints(root: Path) -> dict[str, str | None]:
    keys = ("ventes", "ventes/Client web", "ventes/Commande", "ventes:vue-a")
    return {key: fingerprint(root, GENRE, key) for key in keys}


def test_empreinte_du_contenu_genere(tmp_path: Path) -> None:
    _written(tmp_path)
    _autre(tmp_path)
    _added(tmp_path)
    before = _prints(tmp_path)
    assert None not in before.values()
    # L'empreinte porte sur ce que l'image montre, pas sur la clé : le domaine de deux
    # datasets reliés et le diagramme de l'un d'eux montrent les mêmes boîtes.
    assert before["ventes:vue-a"] != before["ventes"]
    # Les GUID ne sont pas du contenu : en ajouter ne change rien.
    for key in before:
        write_diagram_pointers(tmp_path, pointers_path(key).removeprefix("domaines/"), [ID1])
    assert _prints(tmp_path) == before
    # Ce que l'image ne montre pas (la description du domaine) ne change rien.
    domain = _domain(tmp_path)
    domain.description = "Autre description."
    write_domain(tmp_path, domain)
    assert _prints(tmp_path) == before
    # Une position rangée change l'image de son seul diagramme.
    write_layout(tmp_path, _domain(tmp_path), POSITIONS, "Commande")
    moved = _prints(tmp_path)
    assert moved["ventes/Commande"] != before["ventes/Commande"]
    assert {k: v for k, v in moved.items() if k != "ventes/Commande"} == {
        k: v for k, v in before.items() if k != "ventes/Commande"
    }


def test_empreinte_suit_le_schema_d_un_dataset_et_les_domaines_cites(tmp_path: Path) -> None:
    _written(tmp_path)
    _autre(tmp_path)
    _added(tmp_path)
    before = _prints(tmp_path)
    # Un champ ajouté au dataset « Commande » de `ventes` : le diagramme du domaine, celui
    # du dataset et celui de son voisin changent ; le diagramme ajouté, qui montre le
    # « Commande » de l'autre domaine, non.
    domain = _domain(tmp_path)
    data = DatasetInput(
        "Commande", source="crm.commande",
        fields=[FieldInput("id", "id"), FieldInput("client_id", "client_id"),
                FieldInput("total", "total")],
    )  # fmt: skip
    save_manual_dataset(domain, data, "Commande")
    write_domain(tmp_path, domain)
    after = _prints(tmp_path)
    assert after["ventes"] != before["ventes"]
    assert after["ventes/Commande"] != before["ventes/Commande"]
    assert after["ventes/Client web"] != before["ventes/Client web"]
    assert after["ventes:vue-a"] == before["ventes:vue-a"]
    # Le même changement dans l'autre domaine change le diagramme ajouté qui le cite.
    other = _domain(tmp_path, "autre")
    save_manual_dataset(other, data, "Commande")
    write_domain(tmp_path, other)
    assert fingerprint(tmp_path, GENRE, "ventes:vue-a") != after["ventes:vue-a"]
    assert GENRE.domains is not None
    assert GENRE.domains(tmp_path, "ventes:vue-a") == frozenset({"ventes", "autre"})
    assert GENRE.domains(tmp_path, "ventes/Commande") == frozenset({"ventes"})


def test_diagramme_absent_ou_illisible(tmp_path: Path) -> None:
    assert fingerprint(tmp_path, GENRE, "ventes") is None
    _written(tmp_path)
    assert fingerprint(tmp_path, GENRE, "ventes/Absent") is None
    assert fingerprint(tmp_path, GENRE, "ventes:absente") is None
    # Un domaine qui ne se lit plus n'est pas supprimé : ses liens ne doivent pas partir.
    (tmp_path / "domaines" / "ventes.domain.yaml").write_text("{ pas du yaml", encoding="utf-8")
    broken = fingerprint(tmp_path, GENRE, "ventes")
    assert broken is not None and broken == fingerprint(tmp_path, GENRE, "ventes")


# --- Empreinte mémorisée (ticket 94ec5892) ---------------------------------------------


@pytest.fixture
def drawings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Les diagrammes générés pour une empreinte (le calcul coûteux), par clé ; la mémoire
    des empreintes part vide."""
    clear_fingerprint_memo()
    done: list[str] = []
    real = classes_module._drawing

    def counted(root: Path, target: classes_module.ClassTarget) -> object:
        done.append(classes_module.key_of(target))
        return real(root, target)

    monkeypatch.setattr(classes_module, "_drawing", counted)
    yield done
    clear_fingerprint_memo()


def test_empreinte_memorisee_meme_contenu_un_seul_calcul(
    tmp_path: Path, drawings: list[str]
) -> None:
    """Critère 1 : le même contenu ne se calcule qu'une fois, quelle que soit la copie qui le
    porte (la vue publiée et celle du brouillon ont souvent les mêmes fichiers)."""
    root = tmp_path / "a"
    _written(root)
    _autre(root)
    _added(root)
    first = _prints(root)
    assert sorted(drawings) == sorted(first)
    drawings.clear()
    assert _prints(root) == first
    assert drawings == []
    copy = tmp_path / "b"
    shutil.copytree(root, copy)
    assert _prints(copy) == first
    assert drawings == []
    # Les GUID ne sont pas du contenu, mais ils sont dans un fichier lu : le recalcul a
    # lieu, et donne la même empreinte.
    write_diagram_pointers(root, "ventes.class.yaml", [ID1])
    assert fingerprint(root, GENRE, "ventes") == first["ventes"]


def _fresh(root: Path) -> dict[str, str | None]:
    """Les empreintes recalculées sans mémoire : ce que la mémoire doit rendre."""
    clear_fingerprint_memo()
    found = _prints(root)
    clear_fingerprint_memo()
    return found


def test_empreinte_memorisee_jamais_perimee(tmp_path: Path, drawings: list[str]) -> None:
    """Critères 2 et 3 : chaque entrée qui change le contenu généré change la clé de la
    mémoire. Après chaque changement, l'empreinte rendue (mémoire remplie juste avant) est
    celle d'un calcul sans mémoire."""
    _written(tmp_path)
    _autre(tmp_path)
    _added(tmp_path)
    commande = DatasetInput(
        "Commande", source="crm.commande",
        fields=[FieldInput("id", "id"), FieldInput("client_id", "client_id"),
                FieldInput("total", "total")],
    )  # fmt: skip

    def schema_change() -> None:
        domain = _domain(tmp_path)
        save_manual_dataset(domain, commande, "Commande")
        write_domain(tmp_path, domain)

    def cited_domain_change() -> None:
        other = _domain(tmp_path, "autre")
        save_manual_dataset(other, commande, "Commande")
        write_domain(tmp_path, other)

    def removed_dataset() -> None:
        domain = _domain(tmp_path)
        remove_dataset(domain, "Commande")
        write_domain(tmp_path, domain)

    changes = [
        ("position d'une boîte (domaine entier)", lambda: write_layout(
            tmp_path, _domain(tmp_path), POSITIONS)),
        ("position d'une boîte (dataset)", lambda: write_layout(
            tmp_path, _domain(tmp_path), POSITIONS, "Client web")),
        ("position d'une boîte (diagramme ajouté)", lambda: write_added_layout(
            tmp_path, _domain(tmp_path), "vue-a", {"ventes/Client web": {"x": 5, "y": 6}})),
        ("schéma d'un dataset montré", schema_change),
        ("domaine cité par un diagramme ajouté", cited_domain_change),
        ("dataset retiré", removed_dataset),
        ("fichier de mise en page retiré", lambda: (
            tmp_path / "domaines" / "ventes.class.yaml").unlink()),
        ("domaine illisible", lambda: (tmp_path / "domaines" / "ventes.domain.yaml").write_text(
            "{ pas du yaml", encoding="utf-8")),
    ]  # fmt: skip
    for label, change in changes:
        before = _prints(tmp_path)
        change()
        drawings.clear()
        after = _prints(tmp_path)
        assert after == _fresh(tmp_path), label
        assert after != before, label
        assert drawings, label


def test_empreinte_memorisee_cle_des_entrees(tmp_path: Path) -> None:
    """La clé de la mémoire : les fichiers que lit le diagramme (ceux de son domaine, et des
    domaines cités par un diagramme ajouté), par leur contenu ; rien pour une clé invalide.
    Un fichier d'un autre domaine n'y entre pas."""
    _written(tmp_path)
    _autre(tmp_path)
    _added(tmp_path)
    assert inputs_digest(tmp_path, "Ventes/../x") is None
    keys = ("ventes", "ventes/Commande", "ventes:vue-a")
    before = {key: inputs_digest(tmp_path, key) for key in keys}
    assert None not in before.values() and len(set(before.values())) == 3
    other = _domain(tmp_path, "autre")
    other.description = "Autre texte."
    write_domain(tmp_path, other)
    after = {key: inputs_digest(tmp_path, key) for key in keys}
    assert after["ventes"] == before["ventes"]
    assert after["ventes/Commande"] == before["ventes/Commande"]
    assert after["ventes:vue-a"] != before["ventes:vue-a"]


def test_domaines_touches_par_une_publication() -> None:
    paths = [
        "domaines/ventes.commande.dataset.yaml",
        "domaines/autre.class.yaml",
        "domaines/sous/ventes.domain.yaml",
        "cartographie/modeles/vue.modele.yaml",
        "domaines/README.md",
    ]
    assert touched_domains(paths) == frozenset({"ventes", "autre"})


# --- À la publication --------------------------------------------------------------------


def test_publication_concernee_par_les_domaines_lus(tmp_path: Path) -> None:
    _written(tmp_path)
    _autre(tmp_path)
    _added(tmp_path)
    store = SnapshotStore(tmp_path / "volume")
    prints = _prints(tmp_path)
    exposed = {key: _class_snapshot(key, fp or "") for key, fp in prints.items()}
    for snapshot in exposed.values():
        store.save(snapshot, b"x")
    # Une publication qui touche `autre` : seul le diagramme ajouté qui le cite est concerné.
    domains = touched_domains(["domaines/autre.commande.dataset.yaml"])
    found = candidates(store, "s", "b", set(), frozenset(), domains)
    assert set(found) == {(CLASSES, key) for key in prints}
    kept = concerned(tmp_path, found, set(), frozenset(), domains)
    assert set(kept) == {(CLASSES, "ventes:vue-a")}
    # Rien n'a changé dans ce qu'il montre : rien à resynchroniser.
    assert classify(store, kept, fingerprints(tmp_path, set(kept))) == []
    # Sans domaine touché, aucun diagramme de datasets n'est candidat.
    assert candidates(store, "s", "b", set(), frozenset()) == {}


def test_renommer_un_dataset_garde_le_lien(tmp_path: Path) -> None:
    """Le cliché du diagramme d'un dataset renommé suit son pointeur : à resynchroniser sous
    sa nouvelle clé (le nom du dataset est dessiné), puis l'index prend la nouvelle clé à la
    fusion, sous le même GUID. Un diagramme supprimé, lui, perd son lien."""
    domain = _written(tmp_path)
    store = SnapshotStore(tmp_path / "volume")
    renamed = _class_snapshot(
        "ventes/Client web", fingerprint(tmp_path, GENRE, "ventes/Client web") or ""
    )
    gone = _class_snapshot("ventes/Commande", fingerprint(tmp_path, GENRE, "ventes/Commande") or "")
    for snapshot in (renamed, gone):
        store.save(snapshot, b"avant")
        write_diagram_pointers(
            tmp_path, pointers_path(snapshot.key).removeprefix("domaines/"), [snapshot.id]
        )
    data = DatasetInput("Client", source="crm.client", fields=[FieldInput("id", "id")])
    save_manual_dataset(domain, data, "Client web")
    assert remove_dataset(domain, "Commande")
    write_domain(tmp_path, domain)

    domains = touched_domains(["domaines/ventes.domain.yaml"])
    found = concerned(
        tmp_path,
        candidates(store, "s", "b", set(), frozenset(), domains),
        set(),
        frozenset(),
        domains,
    )
    prints = fingerprints(tmp_path, set(found))
    moves = relocations(tmp_path, found)
    new_print = fingerprint(tmp_path, GENRE, "ventes/Client")
    assert moves == {renamed.id: ("ventes/Client", new_print)}
    items = classify(store, found, prints, moves)
    assert [(i.snapshot.id, i.state, i.key) for i in items] == [
        (renamed.id, STALE, "ventes/Client"),
        (gone.id, REMOVED, "ventes/Commande"),
    ]
    assert new_print is not None
    store.save_pending(renamed, new_print, b"apres")
    promoted, deleted = apply_merged(store, found, prints, moves)
    assert (promoted, deleted) == ([renamed.id], [gone.id])
    moved = store.get(renamed.id)
    assert moved is not None
    assert (moved.key, moved.document, moved.fingerprint) == (
        "ventes/Client",
        "domaines/ventes.client.class.yaml",
        new_print,
    )
    assert store.read_image(moved) == b"apres"
    assert store.get(gone.id) is None
