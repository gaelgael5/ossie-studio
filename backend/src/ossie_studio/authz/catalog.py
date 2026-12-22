"""Catalogue des capacités : la source de vérité, déclarée dans le code.

Chaque capacité a un identifiant stable « domaine:action » et appartient à un
domaine. Les libellés sont traduits côté interface (clés i18n `cap.<id>` et
`capDomain.<domaine>`). Les capacités sont des **cases indépendantes**, jamais
une échelle : aucune n'en implique une autre. Pour chaque fonction, « consulter »
(`read`) et « modifier » (`write`) sont deux capacités distinctes.

Certains domaines (sources, curation) sont déclarés d'avance : leurs écrans
viendront, mais le catalogue les porte déjà pour que les profils puissent les
cocher.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Domain:
    key: str
    capabilities: tuple[str, ...]


# L'ordre fixe l'affichage de la grille. Les ids ne changent jamais (ils sont
# vérifiés par le code des routes et stockés dans les profils).
CATALOG: tuple[Domain, ...] = (
    Domain("secrets", ("secrets:read", "secrets:write")),
    Domain("connections", ("connections:read", "connections:write")),
    Domain("oidc", ("oidc:read", "oidc:write")),
    Domain(
        "spaces",
        (
            "spaces:read",
            "spaces:create",
            "spaces:branch",
            "spaces:publish",
            # Publication par branche personnelle (ticket ee6b9813) : ouvrir une pull
            # request vers la base, relire et fusionner sur la base.
            "spaces:pr_open",
            "spaces:pr_merge",
            "spaces:version",
        ),
    ),
    # Référentiels : données de référence tenues dans l'espace (epic « Référentiels »).
    # `internal_read` / `internal_write` (ticket 46a4c5cb) : voir, puis modifier, un
    # référentiel marqué « usage interne de l'application » (`x-interne`). Elles
    # s'ajoutent à `read` / `write` ; Gael : « les droits pour le voir sont à usage
    # restreint et pour le modifier encore plus ».
    Domain(
        "referentiels",
        (
            "referentiels:read",
            "referentiels:write",
            "referentiels:internal_read",
            "referentiels:internal_write",
        ),
    ),
    # Cartographie : types et objets ArchiMate tenus dans l'espace (epic « Cartographie »).
    Domain("cartographie", ("cartographie:read", "cartographie:write")),
    # Contrats : l'espace Contrats, API et leurs versions (epic « Contrats », ticket
    # 68127c0e). `read` voit l'espace et les badges « Exposé » de l'explorateur raw ;
    # `write` crée, dépose, rédige, expose. `share` (« Contrats : diffuser », ticket
    # a5207031) crée et désactive le lien public d'un contrat : ouvrir un lien rend le
    # contrat lisible hors de l'entreprise, ce qui va plus loin que le modifier (Gael).
    Domain("contrats", ("contrats:read", "contrats:write", "contrats:share")),
    # Diagrammes : exposer un diagramme sur un site tiers (epic be2785a7, ticket 713ea657).
    # Un droit à part, sur le modèle de « Contrats : diffuser » : un cliché se lit sans
    # compte, hors de l'entreprise, ce qui va plus loin que lire ou modifier le diagramme.
    Domain("diagrammes", ("diagrammes:expose",)),
    # Définitions d'entreprise : le glossaire métier de l'espace (epic b4ec4298, ticket
    # 2b3be079). `read` voit la section ; `write` crée, modifie, supprime.
    Domain("definitions", ("definitions:read", "definitions:write")),
    # Documentation : l'espace des documents de l'espace de travail (epic 7609b4d5, enabler
    # e51e0eab). `read` voit l'arborescence et les documents ; `write` crée, modifie,
    # déplace, supprime, copie depuis raw.
    Domain("documentation", ("documentation:read", "documentation:write")),
    # Thèmes : des répertoires thématiques de raccourcis vers la cartographie et la
    # documentation (epic « Thèmes », enabler c652580c). `read` voit les thèmes et leur
    # contenu ; `write` crée, renomme, supprime un thème, y ajoute ou en retire des
    # références, écrit ses documents locaux.
    Domain("themes", ("themes:read", "themes:write")),
    # Remarques sur les objets publiés (epic « Remarques », ticket 1) : poser une remarque,
    # y répondre, la lire, et pouvoir être tagué. Un seul droit pour tout cela (décision de
    # Gael, 21/12/2026), tenu dans `remarks/policy.py`.
    Domain("remarks", ("remarks:use",)),
    Domain("governance", ("governance:read", "governance:write", "governance:certify")),
    Domain("sources", ("sources:read", "sources:declare", "sources:collect")),
    Domain("parsing", ("parsing:read", "parsing:manage")),
    Domain("curation", ("curation:read", "curation:write", "curation:review", "curation:rules")),
    Domain("profiles", ("profiles:read", "profiles:write")),
    Domain("users", ("users:read", "users:write")),
    Domain("agent_profiles", ("agent_profiles:read", "agent_profiles:write")),
    Domain("api_keys", ("api_keys:read", "api_keys:write")),
    # Toutes les connexions OAuth d'agents (chacun gère toujours les siennes).
    Domain("agent_connections", ("agent_connections:read", "agent_connections:write")),
    # Journal d'audit et page Historique (ticket cf4434da) : lecture seule, aucune
    # capacité d'écriture — aucune route ne modifie une ligne d'audit.
    Domain("audit", ("audit:read",)),
    # Paramètres généraux de l'application, page « Paramètres » (ticket ae8fc4b6).
    Domain("settings", ("settings:read", "settings:write")),
    # Compagnons acceptés sur l'application et leur réglage (epic « Compagnons »,
    # ticket b4ebfb45) : ouvrir un agent IA sur l'application est une décision
    # d'administration, distincte des autres paramètres.
    Domain("companions", ("companions:read", "companions:write")),
    # Sauvegarde de l'instance (epic 83f763af, ticket 4bd30611) : l'archive contient tous
    # les comptes et les secrets chiffrés. Aucun profil ne la reçoit d'office, sauf
    # l'administrateur, qui tient toutes les capacités.
    Domain("backup", ("backup:admin",)),
)

ALL_CAPABILITIES: frozenset[str] = frozenset(
    cap for domain in CATALOG for cap in domain.capabilities
)

# Capacités « déclinables par espace » : une équipe rattachée à un espace peut
# les donner sur cet espace seulement. Ce sont les gestes faits DANS un espace
# (sa lecture, ses branches, sa publication, ses versions, et le travail qu'il
# porte : référentiels, cartographie, contrats, définitions, documentation, thèmes,
# sources, curation, gouvernance). Toutes
# les autres sont globales : administration (secrets, connexions, OIDC, profils,
# utilisateurs, parseurs, profils agents, clés d'API, connexions d'agents) et
# création d'un espace, qui ne se fait pas depuis l'intérieur d'un espace.
# Une capacité ajoutée au catalogue déclare ici sa portée.
SPACE_SCOPED: frozenset[str] = frozenset(
    {
        "spaces:read",
        "spaces:branch",
        "spaces:publish",
        "spaces:pr_open",
        "spaces:pr_merge",
        "spaces:version",
    }
    | {
        cap
        for domain in CATALOG
        if domain.key
        in (
            "referentiels",
            "cartographie",
            "contrats",
            "diagrammes",
            "definitions",
            "documentation",
            "themes",
            "remarks",
            "sources",
            "curation",
            "governance",
        )
        for cap in domain.capabilities
    }
)


# Droits tenus par personne et par espace (décision de Gael, ticket 19a24032) :
# administrer un espace (accorder ces deux droits sur lui) et le supprimer. Ils sont
# VOLONTAIREMENT hors du catalogue et de `SPACE_SCOPED` : seuls l'administrateur global
# et un administrateur de l'espace les accordent, alors qu'un profil (grille, copie du
# profil administrateur, rattachement d'équipe) se règle avec `profiles:write`. Les
# ajouter au catalogue ouvrirait ces trois chemins. Table `space_user_rights` ;
# l'administrateur global les tient sur tout espace (`profiles/service.load_capabilities`).
SPACE_ADMIN = "spaces:admin"
SPACE_DELETE = "spaces:delete"
SPACE_PERSONAL_RIGHTS: frozenset[str] = frozenset({SPACE_ADMIN, SPACE_DELETE})


def is_known_capability(capability: str) -> bool:
    return capability in ALL_CAPABILITIES


def catalog_payload() -> list[dict[str, object]]:
    return [{"domain": d.key, "capabilities": list(d.capabilities)} for d in CATALOG]


def space_write_capabilities(capabilities: Iterable[str]) -> list[str]:
    """Les capacités d'écriture d'espace d'un profil : celles de `SPACE_SCOPED` qui ne sont
    pas une simple lecture. Pour l'écran seulement (annoncer qu'un profil écrit dans tous
    les espaces) : aucune règle de droits ne s'en sert. Lue ici plutôt que recopiée côté
    interface, pour qu'une capacité ajoutée au catalogue soit comptée sans toucher l'écran."""
    return sorted(
        cap
        for cap in set(capabilities) & SPACE_SCOPED
        if not cap.endswith(("read", "internal_read"))
    )
