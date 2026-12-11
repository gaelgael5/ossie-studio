"""Production des fiches à la publication (epic bc81f597 « Producteurs de contenu », ticket
cae6084d) : quelles fiches recalculer d'après ce que la publication change, et n'écrire que
celles dont le contenu diffère de la branche.

Jeu de test du ticket : le type application porte le gabarit `indexation` ; « Portail
client » envoie un flux à « Paiement » ; « Annuaire » envoie un flux au portail ; « Isolé »
n'a aucune relation. Les publications sont simulées sur un arbre de travail : la branche
porte les fiches produites par les publications précédentes."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from ossie_studio.cartographie import production as production_module
from ossie_studio.cartographie.fiches import render_fiche
from ossie_studio.cartographie.model import CartoObject
from ossie_studio.cartographie.production import (
    Change,
    FicheFailed,
    Production,
    blob_sha,
    produce,
)

APP = "cartographie/types/application.schema.yaml"
APP_EXTEND = "cartographie/types/application.extend.yaml"
FLUX = "cartographie/types/flux.schema.yaml"
PORTAIL = "cartographie/objets/application/portail-client.yaml"
PAIEMENT = "cartographie/objets/application/paiement.yaml"
ANNUAIRE = "cartographie/objets/application/annuaire.yaml"
F1 = "cartographie/objets/flux/f1.yaml"


def fiche(stem: str, gabarit: str = "indexation", type_slug: str = "application") -> str:
    return f"cartographie/generated/{type_slug}/{stem}.{gabarit}.gab.md"


def _obj(key: str, name: str, type_slug: str = "application", extra: str = "") -> str:
    return f"cle: {key}\ntype: {type_slug}\nnom: {name}\n{extra}"


def _flux(key: str, source: str, target: str) -> str:
    return _obj(key, key, "flux", f"source: application/{source}\ncible: application/{target}\n")


BASE: dict[str, str] = {
    APP: (
        "title: Application\nx-archimate: ApplicationComponent\n"
        "properties:\n  criticite:\n    type: string\n    title: Criticité\n"
    ),
    FLUX: "title: Flux\nx-archimate: Flow\n",
    PORTAIL: _obj("PORTAIL-CLIENT", "Portail client", extra="proprietes:\n  criticite: haute\n"),
    PAIEMENT: _obj("PAIEMENT", "Paiement"),
    ANNUAIRE: _obj("ANNUAIRE", "Annuaire"),
    "cartographie/objets/application/isole.yaml": _obj("ISOLE", "Isolé"),
    F1: _flux("F1", "PORTAIL-CLIENT", "PAIEMENT"),
    "cartographie/objets/flux/f2.yaml": _flux("F2", "ANNUAIRE", "PORTAIL-CLIENT"),
}
GABARIT = "gabarits:\n- nom: indexation\n"
ALL = {fiche(s) for s in ("portail-client", "paiement", "annuaire", "isole")}


def _link(obj: CartoObject) -> str:
    return f"https://ossie.example/cartographie/objets/{obj.type}/{obj.key}?espace=essai"


class Branch:
    """Un arbre de travail et les fiches de la branche, publication après publication."""

    def __init__(self, root: Path, files: dict[str, str]) -> None:
        self.root = root
        self.head: dict[str, str] = {}
        for path, text in files.items():
            self._put(path, text.encode())

    def _put(self, path: str, data: bytes | None) -> None:
        target = self.root / path
        if data is None:
            target.unlink(missing_ok=True)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def read(self, path: str) -> str | None:
        target = self.root / path
        return target.read_text(encoding="utf-8") if target.exists() else None

    def publish(self, edits: dict[str, str | None], **kwargs: object) -> Production:
        """Publie `edits` (chemin → contenu, None : supprimé) : les fiches produites sont
        écrites, comme dans le commit de la publication."""
        changes = []
        for path, text in edits.items():
            before = (self.root / path).read_bytes() if (self.root / path).exists() else None
            after = text.encode() if text is not None else None
            changes.append(Change(path, before, after))
            self._put(path, after)
        out = produce(self.root, changes, dict(self.head), _link, **kwargs)  # type: ignore[arg-type]
        for write in out.writes:
            self._put(write.path, write.content)
            if write.content is None:
                self.head.pop(write.path, None)
            else:
                self.head[write.path] = blob_sha(write.content)
        return out


@pytest.fixture
def branch(tmp_path: Path) -> Branch:
    """La branche après la première publication du gabarit."""
    out = Branch(tmp_path, BASE)
    out.publish({APP_EXTEND: GABARIT})
    return out


# --- Critère 1 : première publication après l'ajout du gabarit ----------------------------


def test_premiere_publication_une_fiche_par_objet(tmp_path: Path) -> None:
    fresh = Branch(tmp_path, BASE)
    out = fresh.publish({APP_EXTEND: GABARIT})
    assert set(out.written) == ALL and out.removed == []
    assert out.computed == 4
    text = fresh.read(fiche("portail-client")) or ""
    assert text.startswith("---\ntype: application\ncle: PORTAIL-CLIENT\ngabarit: indexation\n")
    assert "## Flux : transmet à\n\n- [Paiement](" in text
    # Les relations n'ont pas de gabarit : pas de fiche pour elles.
    assert not (tmp_path / "cartographie/generated/flux").exists()


# --- Critères 2 à 5 : objets et relations ---------------------------------------------------


def test_renommer_un_objet_change_sa_fiche_et_celles_de_ses_voisins(branch: Branch) -> None:
    out = branch.publish({PAIEMENT: _obj("PAIEMENT", "Paiement en ligne")})
    assert out.written == [fiche("paiement"), fiche("portail-client")]
    assert "[Paiement en ligne](" in (branch.read(fiche("portail-client")) or "")


def test_ajouter_un_flux_change_les_fiches_de_ses_deux_bouts(branch: Branch) -> None:
    out = branch.publish(
        {"cartographie/objets/flux/f3.yaml": _flux("F3", "PORTAIL-CLIENT", "ANNUAIRE")}
    )
    assert out.written == [fiche("annuaire"), fiche("portail-client")]


def test_changer_le_bout_d_un_flux_recalcule_ancien_et_nouveau_bout(branch: Branch) -> None:
    out = branch.publish({F1: _flux("F1", "PORTAIL-CLIENT", "ANNUAIRE")})
    assert out.written == [fiche("annuaire"), fiche("paiement"), fiche("portail-client")]
    assert "Portail client" not in (branch.read(fiche("paiement")) or "").split("---\n")[-1]


def test_supprimer_un_objet_et_sa_relation(branch: Branch) -> None:
    out = branch.publish({PAIEMENT: None, F1: None})
    assert out.removed == [fiche("paiement")]
    assert out.written == [fiche("portail-client")]
    assert branch.read(fiche("paiement")) is None
    assert "Paiement" not in (branch.read(fiche("portail-client")) or "")


def test_supprimer_un_objet_dont_la_relation_reste(branch: Branch) -> None:
    """La relation qui désigne encore l'objet supprimé est lue dans l'index des relations :
    l'autre bout est recalculé et ne cite plus l'objet."""
    out = branch.publish({PAIEMENT: None})
    assert out.removed == [fiche("paiement")]
    assert out.written == [fiche("portail-client")]
    assert "Paiement" not in (branch.read(fiche("portail-client")) or "")


# --- Critères 6 à 9 : le fichier d'extension, et rien de changé -----------------------------


def test_une_presentation_ne_produit_aucune_fiche(branch: Branch) -> None:
    out = branch.publish(
        {
            APP_EXTEND: GABARIT
            + "presentations:\n- relation: flux\n  sens: sortantes\n  format: liste\n"
        }
    )
    assert (out.computed, out.written, out.removed, out.writes) == (0, [], [], [])


def test_decocher_une_case_recalcule_tout_le_type_et_n_ecrit_que_ce_qui_change(
    branch: Branch,
) -> None:
    out = branch.publish(
        {
            APP_EXTEND: (
                "gabarits:\n- nom: indexation\n"
                "  relations_decochees:\n  - relation: flux\n    sens: entrantes\n"
            )
        }
    )
    assert out.computed == 4
    # Seuls les objets qui reçoivent un flux perdent une section.
    assert out.written == [fiche("paiement"), fiche("portail-client")]


def test_supprimer_le_gabarit_supprime_ses_fiches(branch: Branch) -> None:
    out = branch.publish({APP_EXTEND: "gabarits:\n- nom: resume\n"})
    assert sorted(out.removed) == sorted(ALL)
    assert {w.path for w in out.writes if w.content is not None} == {
        fiche(s, "resume") for s in ("portail-client", "paiement", "annuaire", "isole")
    }


def test_publier_sans_rien_changer_ne_produit_rien(branch: Branch) -> None:
    out = branch.publish({"sources/ailleurs.txt": "autre chose"})
    assert (out.computed, out.writes) == (0, [])
    # Recalculer une fiche identique ne l'écrit pas.
    out = branch.publish({PAIEMENT: _obj("PAIEMENT", "Paiement") + "\n"})
    assert out.computed > 0 and out.writes == []


# --- Les types ------------------------------------------------------------------------------


def test_renommer_un_type_de_relation_change_les_titres_calcules(branch: Branch) -> None:
    out = branch.publish({FLUX: "title: Échange\nx-archimate: Flow\n"})
    # Les quatre fiches sont recalculées (l'arbre a changé) ; Isolé n'a aucune section.
    assert out.written == sorted(ALL - {fiche("isole")})
    assert "## Échange : transmet à" in (branch.read(fiche("portail-client")) or "")


def test_libelle_d_une_propriete_recalcule_le_type(branch: Branch) -> None:
    out = branch.publish({APP: BASE[APP].replace("Criticité", "Niveau de criticité")})
    assert out.computed == 4
    assert out.written == [fiche("portail-client")]  # le seul à avoir une valeur


def test_supprimer_un_type_supprime_ses_fiches(branch: Branch) -> None:
    out = branch.publish(
        {APP: None, APP_EXTEND: None, **{p: None for p in BASE if "/objets/application/" in p}}
    )
    assert sorted(out.removed) == sorted(ALL)


def test_la_fiche_d_une_relation_suit_ses_bouts(branch: Branch) -> None:
    branch.publish({"cartographie/types/flux.extend.yaml": GABARIT})
    assert branch.read(fiche("f1", type_slug="flux")) is not None
    out = branch.publish({PAIEMENT: _obj("PAIEMENT", "Paie")})
    assert fiche("f1", type_slug="flux") in out.written
    assert "- Cible : [Paie](" in (branch.read(fiche("f1", type_slug="flux")) or "")


# --- Une fiche du brouillon -----------------------------------------------------------------


def test_une_fiche_du_brouillon_est_recalculee_sur_l_etat_publie(branch: Branch) -> None:
    """Sa version du brouillon ne compte pas (conflit compris) : la fiche reprend celle de
    l'état publié ; une fiche dont l'objet n'existe pas est retirée."""
    expected = branch.read(fiche("annuaire"))
    out = branch.publish(
        {fiche("annuaire"): "écrite à la main\n", fiche("disparu"): "plus d'objet\n"}
    )
    assert out.written == [] and out.removed == []
    assert branch.read(fiche("annuaire")) == expected
    assert branch.read(fiche("disparu")) is None


# --- Critère 11 : une erreur de calcul ------------------------------------------------------


def test_une_erreur_de_calcul_nomme_l_objet_et_le_gabarit(
    branch: Branch, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(space, obj, gabarit, tree, link):  # type: ignore[no-untyped-def]
        if obj.key == "PAIEMENT":
            raise ValueError("valeur illisible")
        return render_fiche(space, obj, gabarit, tree, link)

    monkeypatch.setattr(production_module, "render_fiche", broken)
    with pytest.raises(FicheFailed) as exc:
        branch.publish({PAIEMENT: _obj("PAIEMENT", "Paiement en ligne")})
    assert (exc.value.ref, exc.value.name, exc.value.gabarit, exc.value.cause) == (
        "application/PAIEMENT",
        "Paiement en ligne",
        "indexation",
        "valeur illisible",
    )


# --- Le coût suit ce qui a changé ; avancement ----------------------------------------------


def _big(tmp_path: Path, count: int) -> Branch:
    files = dict(BASE)
    for index in range(count):
        files[f"cartographie/objets/application/a{index:04d}.yaml"] = _obj(
            f"A{index:04d}", f"Application {index:04d}"
        )
        if index:
            files[f"cartographie/objets/flux/x{index:04d}.yaml"] = _flux(
                f"X{index:04d}", f"A{index - 1:04d}", f"A{index:04d}"
            )
    out = Branch(tmp_path, files)
    out.publish({APP_EXTEND: GABARIT})
    return out


def test_un_objet_change_ne_calcule_que_son_voisinage(tmp_path: Path) -> None:
    branch = _big(tmp_path, 300)
    out = branch.publish(
        {"cartographie/objets/application/a0150.yaml": _obj("A0150", "Application centrale")}
    )
    assert out.computed == 3  # l'objet, et ses deux voisins de chaîne
    assert len(out.written) == 3


def test_avancement(branch: Branch) -> None:
    seen: list[tuple[int, int]] = []
    branch.publish(
        {APP_EXTEND: "gabarits:\n- nom: indexation\n  proprietes_decochees: [criticite]\n"},
        progress=lambda done, total: seen.append((done, total)),
    )
    assert seen == [(0, 4), (1, 4), (2, 4), (3, 4), (4, 4)]


def test_mesure_gabarit_modifie_sur_1000_objets(tmp_path: Path) -> None:
    """Critère 13 : la durée du calcul pour un gabarit modifié sur un type de 1 000 objets
    (relevée dans le compte rendu du ticket). La borne n'est qu'un garde-fou très large."""
    branch = _big(tmp_path, 1000)
    started = time.perf_counter()
    out = branch.publish(
        {APP_EXTEND: "gabarits:\n- nom: indexation\n  proprietes_decochees: [criticite]\n"}
    )
    elapsed = time.perf_counter() - started
    print(f"\nmesure : {out.computed} fiches calculées en {elapsed:.2f} s")
    assert out.computed == 1004
    assert elapsed < 60


def test_extension_restee_sans_son_schema_ne_produit_rien(tmp_path: Path) -> None:
    """Un fichier d'extension resté sans son schéma (type supprimé à la main) ne produit
    aucune fiche et n'arrête pas la publication, même si des objets portent ce type."""
    files = dict(BASE)
    files["cartographie/objets/fantome/x.yaml"] = _obj("X", "X", "fantome")
    out = Branch(tmp_path, files).publish({"cartographie/types/fantome.extend.yaml": GABARIT})
    assert (out.computed, out.writes) == (0, [])
