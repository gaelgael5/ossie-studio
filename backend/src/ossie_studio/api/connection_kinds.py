"""Description des formulaires « Ajouter une forge » et « Ajouter une base ».

Une seule écriture pour les connexions personnelles (`/api/connections/forges`,
`/api/db-connections/engines`) et pour celles d'un espace
(`/api/spaces/{id}/connections/kinds`) : l'administrateur d'un espace n'a pas toujours la
capacité globale `connections:read`, et les deux écrans doivent proposer les mêmes forges
et les mêmes champs. Les textes (nom, précision, portées) sont rendus par l'interface.
"""

from __future__ import annotations

from collections.abc import Mapping

from ossie_studio.databases.registry import list_engine_specs
from ossie_studio.forges.registry import feed_secret_category, list_form_specs


def forge_kinds() -> list[dict[str, object]]:
    """Une entrée par stratégie de forge enregistrée."""
    return [
        {
            "forge": spec.forge,
            "default_url": spec.default_url,
            "url_required": spec.url_required,
            "secret_category": spec.forge,
            # GitLab : la surveillance de branche lit avec un second secret, le jeton de
            # flux, posé sur une connexion d'espace (ticket fd8c350e).
            "needs_feed_token": feed_secret_category(spec.forge) is not None,
        }
        for spec in list_form_specs()
    ]


def engine_kinds(
    withheld: Mapping[tuple[str, str], frozenset[str]] | None = None,
) -> list[dict[str, object]]:
    """Une entrée par moteur de base enregistré, avec la description de son formulaire.

    `withheld` : par (moteur, champ), les options d'une liste qui ne sont pas proposées
    (dans un espace, la connexion utilisateur Salesforce)."""
    withheld = withheld or {}
    return [
        {
            "engine": spec.engine,
            "secret_category": spec.secret_category,
            "secret_kind": spec.secret_kind,
            "target_field": spec.target_field,
            "fields": [
                {
                    "name": f.name,
                    "kind": f.kind,
                    "default": f.default,
                    "required": f.required,
                    "options": [
                        o for o in f.options if o not in withheld.get((spec.engine, f.name), ())
                    ],
                }
                for f in spec.fields
            ],
        }
        for spec in list_engine_specs()
    ]
