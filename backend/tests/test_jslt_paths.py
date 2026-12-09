"""Propriétés lues par une expression JSLT et leur renommage par l'arbre du moteur
(ticket a8162553, décision de Gael du 9 décembre 2026)."""

from __future__ import annotations

import pytest

from ossie_studio.jslt_paths import property_reads, read_properties, renamed_reads

ROOT = ((),)
OWN = (("proprietes",),)


@pytest.mark.parametrize(
    ("source", "prefixes", "expected"),
    [
        ('$.statut == "obsolete"', ROOT, '$.etat == "obsolete"'),
        ("$.proprietes.statut", OWN, "$.proprietes.etat"),
        ('$.proprietes["statut"]', OWN, '$.proprietes["etat"]'),
        ("$.proprietes.statut.code", OWN, "$.proprietes.etat.code"),
        ("$.statut ?? $.autre", ROOT, "$.etat ?? $.autre"),
        # Branches d'`ifelse` et repli de `trydefault` : évaluées contre l'entrée.
        ('ifelse($.a, $.statut, "x")', ROOT, 'ifelse($.a, $.etat, "x")'),
        ('trydefault($.statut, "x")', ROOT, 'trydefault($.etat, "x")'),
    ],
)
def test_renamed_reads_lecture_du_type_reecrite(
    source: str, prefixes: tuple[tuple[str, ...], ...], expected: str
) -> None:
    assert renamed_reads(source, prefixes, {"statut": "etat"}) == (expected, set())


@pytest.mark.parametrize(
    ("source", "prefixes"),
    [
        # Un nom qui en prolonge un autre, et un texte entre guillemets.
        ('$.statut_precedent == "$.statut"', ROOT),
        # Un autre préfixe (les voisins) : propriétés d'un autre type.
        ("$.relations[0].proprietes.statut", OWN),
        ("$.source.proprietes.statut", OWN),
        # `$` désigne l'élément courant : corps d'une boucle, argument paresseux.
        ('[{"$source": $.relations, "s": $.proprietes.statut}]', OWN),
        ('{"$source": $.cible, "s": $.proprietes.statut}', OWN),
        ('filter($.relations, $.proprietes.statut == "x")', OWN),
        # Lecture récursive : impossible à attribuer au type.
        ("$..statut", ROOT),
        # Expression illisible : rien n'est lu ici (refusée par ailleurs).
        ("$.statut +", ROOT),
    ],
)
def test_renamed_reads_hors_du_type_ou_illisible_inchange(
    source: str, prefixes: tuple[tuple[str, ...], ...]
) -> None:
    assert renamed_reads(source, prefixes, {"statut": "etat"}) == (source, set())


def test_renamed_reads_source_d_une_boucle_lue_contre_l_entree() -> None:
    """La source d'une boucle est évaluée dehors : elle lit bien l'entrée."""
    source = '[{"$source": $.proprietes.statut, "s": $.proprietes.statut}]'
    moved, _ = renamed_reads(source, OWN, {"statut": "etat"})
    assert moved == '[{"$source": $.proprietes.etat, "s": $.proprietes.statut}]'


def test_renamed_reads_plusieurs_renommages_appliques_ensemble() -> None:
    """Des noms de longueurs différentes, réécrits sur les positions d'origine."""
    source = "concat($.proprietes.a, $.proprietes.bb, $.proprietes.a)"
    moved, _ = renamed_reads(source, OWN, {"a": "alpha", "bb": "b"})
    assert moved == "concat($.proprietes.alpha, $.proprietes.b, $.proprietes.alpha)"


def test_read_properties_par_prefixe() -> None:
    source = "$.source.proprietes.x + $.proprietes.y + $.cible.proprietes.z + $.nom"
    assert read_properties(source, (("source", "proprietes"), ("cible", "proprietes"))) == {
        "x",
        "z",
    }
    assert read_properties(source, ROOT) == {"source", "proprietes", "cible", "nom"}


def test_property_reads_position_du_nom_dans_le_texte() -> None:
    source = "  $.proprietes['statut']"
    (read,) = property_reads(source, OWN)
    assert read.span is not None
    assert source[slice(*read.span)] == "statut"
