"""Pluriels calculés des définitions (ticket docflow 071aa423, epic « Définitions
d'entreprise » b4ec4298) : règles françaises et anglaises, sigles laissés tels quels,
case qui les coupe, pluriel ignoré quand il est le nom d'une autre définition."""

from __future__ import annotations

import pytest

from ossie_studio.definitions.format import Definition
from ossie_studio.definitions.plurals import definition_plurals, glossary_plurals, plural_of


@pytest.mark.parametrize(
    ("term", "plural"),
    [
        # Critères d'acceptation.
        ("Client actif", "Clients actifs"),
        ("chiffre d'affaires", "chiffres d'affaires"),
        ("chiffre d\u2019affaires", "chiffres d\u2019affaires"),  # apostrophe typographique
        ("bon de commande", "bons de commande"),
        ("journal", "journaux"),
        ("prix", "prix"),
        ("CA", "CA"),
        ("client en activité", "clients en activité"),
        # -s, -x, -z invariables.
        ("taux", "taux"),
        ("nez", "nez"),
        # -al → -aux, sauf les exceptions courantes.
        ("festival", "festivals"),
        ("Canal", "Canaux"),
        # -eau, -au, -eu → +x, sauf landau, sarrau, bleu, pneu, émeu.
        ("bateau", "bateaux"),
        ("niveau", "niveaux"),
        ("pneu", "pneus"),
        ("landau", "landaus"),
        # -ail → -ails, sauf la liste courante.
        ("détail", "détails"),
        ("travail", "travaux"),
        ("bail", "baux"),
        # -ou → -ous, sauf les sept en -oux.
        ("trou", "trous"),
        ("bijou", "bijoux"),
        # Irréguliers.
        ("œil", "yeux"),
        ("Œil", "Yeux"),
        # Plusieurs mots : ce qui suit la préposition reste tel quel.
        ("mise à jour", "mises à jour"),
        ("prise en charge", "prises en charge"),
        ("frais pour transport", "frais pour transport"),
        ("fusion et acquisition", "fusions et acquisitions"),
        # Sigles et mots avec un chiffre, mot par mot.
        ("Client B2B", "Clients B2B"),
        ("TVA 20", "TVA 20"),
        ("KPIs", "KPIs"),
        # Article en tête (vu à l'intégration : « La facture » donnait « Las factures ») :
        # l'article prend sa forme plurielle, le nom et ses adjectifs la marque.
        ("La facture", "Les factures"),
        ("le client actif", "les clients actifs"),
        ("L'entreprise", "Les entreprises"),
        ("l\u2019offre de service", "les offres de service"),
        ("Une commande", "Des commandes"),
        ("un bon de commande", "des bons de commande"),
        ("Les ventes", "Les ventes"),
    ],
)
def test_pluriel_francais(term: str, plural: str) -> None:
    assert plural_of(term, "fr") == plural


@pytest.mark.parametrize(
    ("term", "plural"),
    [
        # Critères d'acceptation.
        ("Purchase order", "Purchase orders"),
        ("company", "companies"),
        ("bill of materials", "bills of materials"),
        # -es après s, x, z, ch, sh.
        ("box", "boxes"),
        ("batch", "batches"),
        ("wish", "wishes"),
        ("address", "addresses"),
        ("status", "statuses"),
        ("analysis", "analyses"),
        # Déjà au pluriel : inchangé.
        ("sales", "sales"),
        # Voyelle + y.
        ("day", "days"),
        # -f / -fe → -ves pour la liste courante.
        ("shelf", "shelves"),
        ("life", "lives"),
        ("chief", "chiefs"),
        # -o.
        ("hero", "heroes"),
        ("photo", "photos"),
        # Irréguliers et composés.
        ("person", "people"),
        ("Salesperson", "Salespeople"),
        ("child", "children"),
        ("Salesman", "Salesmen"),
        ("human", "humans"),
        ("criterion", "criteria"),
        # Invariables.
        ("data", "data"),
        ("Master data", "Master data"),
        ("software", "software"),
        # Plusieurs mots : le dernier, sauf devant une préposition.
        ("cost per unit", "costs per unit"),
        ("KPI dashboard", "KPI dashboards"),
        ("KPI", "KPI"),
    ],
)
def test_pluriel_anglais(term: str, plural: str) -> None:
    assert plural_of(term, "en") == plural


def test_pluriels_du_terme_et_des_synonymes_sans_doublon() -> None:
    actif = Definition(
        "client-actif", "Client actif", "x", ("client en activité", "CA client", "prix")
    )
    # « prix » est son propre pluriel : rien à ajouter ; le sigle « CA » garde sa forme.
    assert definition_plurals(actif) == ("Clients actifs", "clients en activité", "CA clients")


def test_langue_choisie_change_le_pluriel() -> None:
    journal = Definition("journal", "journal", "x")
    assert definition_plurals(journal) == ("journaux",)
    assert definition_plurals(Definition("journal", "journal", "x", language="en")) == ("journals",)


def test_langue_detectee_sans_langue_enregistree() -> None:
    assert definition_plurals(Definition("po", "Purchase order", "x")) == ("Purchase orders",)
    assert definition_plurals(Definition("bom", "bill of materials", "x")) == (
        "bills of materials",
    )


def test_case_coupee_aucun_pluriel() -> None:
    off = Definition("client-actif", "Client actif", "x", ("client en activité",), plurals=False)
    assert definition_plurals(off) == ()


def test_pluriel_egal_au_nom_d_une_autre_definition_ignore() -> None:
    commande = Definition("commande", "Commande", "x", ("ordre",))
    commandes = Definition("commandes", "Commandes", "x")
    ordres = Definition("ordres-marche", "Ordre de marché", "x", ("ordres",))
    found = glossary_plurals([commande, commandes, ordres])
    # « Commandes » est le terme d'une autre, « ordres » un synonyme d'une autre : ignorés.
    assert found["commande"] == ()
    assert found["commandes"] == ()
    assert found["ordres-marche"] == ("Ordres de marché",)


def test_glossaire_vide() -> None:
    assert glossary_plurals([]) == {}
