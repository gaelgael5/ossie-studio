/** Types de source que le serveur sait collecter (`sources/manifest.py`, `SOURCE_TYPES`).
 *  Une seule liste à l'écran (ticket bfd576fb) : le lien « Collecter » des sources et les
 *  types qu'une règle de tags peut viser en découlent. Le test serveur
 *  `test_tag_rules_source_types.py` vérifie qu'elle reste égale à celle du serveur. */
export const SOURCE_TYPES: readonly string[] = ['git', 'postgres', 'sqlserver', 'snowflake', 'salesforce']
