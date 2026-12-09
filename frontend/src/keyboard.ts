/**
 * Une touche frappée pendant une composition (japonais, chinois, coréen ; parfois les
 * touches mortes sous macOS) : Entrée y valide la proposition de caractères, pas le champ.
 * Le gestionnaire sort alors sans rien faire et SANS empêcher l'action par défaut, dont la
 * méthode de saisie a besoin (tickets 223f2395, 61153ea5). `isComposing` seul ne suffit
 * pas : Safari le rend faux sur l'Entrée qui valide, mais garde le code 229.
 */
export function isComposing(event: { nativeEvent: { isComposing: boolean }; keyCode: number }): boolean {
  return event.nativeEvent.isComposing || event.keyCode === 229
}
