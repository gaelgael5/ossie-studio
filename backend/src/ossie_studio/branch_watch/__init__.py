"""Surveillance des branches distantes (ticket docflow ccb505f1).

Un **flux** est une branche suivie d'un dépôt : celle d'une source Git (le code descendu
sur le volume des sources) ou la branche de base d'un espace. Un minuteur interne lit la
tête de chaque flux chez sa forge, à l'intervalle du flux, et la compare au commit que
connaît Ossie-studio. La surveillance **signale** : elle ne lance jamais de collecte ni
de mise à jour d'espace, qui restent des gestes volontaires.
"""
