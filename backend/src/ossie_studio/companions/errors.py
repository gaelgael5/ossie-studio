"""Refus nommés du démarrage ou de la conduite d'une session de compagnon."""

from __future__ import annotations

# Un code par cause, pour que l'écran dise à la personne quoi faire (critère du
# ticket d990a3d2 : jeton absent, expiré, révoqué, sans licence → codes distincts).
COMPANION_UNKNOWN = "companion_unknown"
COMPANION_NOT_ACCEPTED = "companion_not_accepted"
COMPANION_TOKEN_MISSING = "companion_token_missing"  # noqa: S105 — un code, pas un secret
COMPANION_TOKEN_EXPIRED = "companion_token_expired"  # noqa: S105 — un code, pas un secret
COMPANION_TOKEN_REVOKED = "companion_token_revoked"  # noqa: S105 — un code, pas un secret
COMPANION_NO_LICENSE = "companion_no_license"
# Le fournisseur n'a pas pu être joint ou a répondu de façon inattendue : ni la
# faute de la personne, ni celle de son jeton.
COMPANION_PROVIDER_UNAVAILABLE = "companion_provider_unavailable"
# Un tour tourne déjà sous ce verrou. Depuis la file d'attente (ticket b44dd67c), un
# message envoyé pendant un tour attend son tour au lieu d'être refusé : ce code ne garde
# plus que les contrôles de défense de la session et du lancement d'un tour.
COMPANION_BUSY = "companion_busy"
# File d'attente des messages (ticket b44dd67c) : trois messages attendent déjà leur tour,
# en plus du tour en cours ; et message retiré de la file par « Nouvelle conversation » ou
# un changement de moteur avant que son tour ne commence.
COMPANION_QUEUE_FULL = "companion_queue_full"
COMPANION_QUEUE_DROPPED = "companion_queue_dropped"
# Liaison du compte : la personne a refusé ou abandonné chez le fournisseur, ou
# l'échange du code de retour a échoué (code expiré, application mal réglée).
COMPANION_OAUTH_DENIED = "companion_oauth_denied"
COMPANION_OAUTH_FAILED = "companion_oauth_failed"
# Le moteur a échoué pendant un tour (modèle indisponible, quota…) : la session reste.
COMPANION_TURN_FAILED = "companion_turn_failed"
# Le tour n'a plus reçu aucune activité (fragment, appel ou résultat d'outil, outil d'Ossie
# en cours) pendant le délai réglé dans le back-office du compagnon (ticket b44dd67c,
# retours de Gael du 11/12/2026) : il est terminé, rangé, et la file d'attente repart. Sa
# session, peut-être figée, est fermée ; la suivante reprend le fil stocké.
COMPANION_TURN_STALLED = "companion_turn_stalled"
# Moteurs sur une connexion de modèles (ticket 9ab86ed6). Le choix enregistré (connexion,
# modèle) n'est plus utilisable — connexion supprimée, modèle retiré, clé disparue — ou
# n'a jamais été fait : le volet demande de choisir, la session ne s'ouvre pas.
COMPANION_CHOICE_REQUIRED = "companion_choice_required"
# Refus du service derrière la connexion, pendant un tour, lus sur son statut HTTP : la clé
# (401), le modèle pour cette clé (403, 404), un plafond ou un quota (429, 402, budget
# d'une passerelle). Distincts pour que le volet dise quoi faire ; la session reste.
COMPANION_KEY_REFUSED = "companion_key_refused"
COMPANION_MODEL_REFUSED = "companion_model_refused"
COMPANION_LIMIT_REACHED = "companion_limit_reached"
# Le modèle choisi ne sait pas appeler d'outils (certains modèles locaux) : le service le dit
# en refusant une requête qui en porte (ticket a9f3cfea). Sans outils, le compagnon ne peut
# rien lire d'Ossie-studio ; le volet dit de choisir un autre modèle.
COMPANION_MODEL_NO_TOOLS = "companion_model_no_tools"
# La liste des modèles que le moteur propose à la personne n'a pas pu être lue (ticket
# 6f84fe9f : moteur indisponible, jeton refusé par le moteur) : le volet le dit, la
# conversation reste utilisable avec le modèle en cours, le choix n'est pas changé.
COMPANION_MODELS_UNAVAILABLE = "companion_models_unavailable"
# L'espace de la conversation (ticket b8198b6f) n'existe pas, n'existe plus, ou la personne
# ne le voit pas : un seul code pour les trois, celui de toute l'application (déjà déclaré
# dans `ossie_studio.errors`, donc absent de la liste ci-dessous), qui ne révèle rien.
SPACE_NOT_FOUND = "space_not_found"

ERROR_CODES: tuple[str, ...] = (
    COMPANION_UNKNOWN,
    COMPANION_NOT_ACCEPTED,
    COMPANION_TOKEN_MISSING,
    COMPANION_TOKEN_EXPIRED,
    COMPANION_TOKEN_REVOKED,
    COMPANION_NO_LICENSE,
    COMPANION_PROVIDER_UNAVAILABLE,
    COMPANION_BUSY,
    COMPANION_QUEUE_FULL,
    COMPANION_QUEUE_DROPPED,
    COMPANION_TURN_FAILED,
    COMPANION_TURN_STALLED,
    COMPANION_CHOICE_REQUIRED,
    COMPANION_KEY_REFUSED,
    COMPANION_MODEL_REFUSED,
    COMPANION_LIMIT_REACHED,
    COMPANION_MODEL_NO_TOOLS,
    COMPANION_MODELS_UNAVAILABLE,
    COMPANION_OAUTH_DENIED,
    COMPANION_OAUTH_FAILED,
)


class CompanionError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
