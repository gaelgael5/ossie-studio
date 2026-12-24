/** Types de source que le serveur sait collecter (`sources/manifest.py`, `SOURCE_TYPES`).
 *  Une seule liste à l'écran (ticket bfd576fb) : le lien « Collecter » des sources et les
 *  types qu'une règle de tags peut viser en découlent. Le test serveur
 *  `test_tag_rules_source_types.py` vérifie qu'elle reste égale à celle du serveur. */
export const SOURCE_TYPES: readonly string[] = ['git', 'postgres', 'sqlserver', 'snowflake', 'salesforce', 'dbt-cloud']

/** La source cite une connexion qui n'est pas une connexion de son espace (ticket 7fb154f5) :
 *  un manifeste poussé hors d'Ossie, une connexion supprimée ou un slug inconnu. Le serveur
 *  le dit par `connection.kind === 'missing'` (`sources/source_actions.py`, `entry_payload`)
 *  et refuse de la collecter (`source_connection_not_in_space`) : l'écran la montre en
 *  erreur, sans « Collecter », la liste comme la page de la source. */
export function connectionOutOfSpace(source: { ok: boolean; connection?: { kind: string } }): boolean {
  return source.ok && source.connection?.kind === 'missing'
}
