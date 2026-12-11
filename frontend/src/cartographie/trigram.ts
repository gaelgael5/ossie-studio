// Trigramme d'un TYPE de la cartographie (`x-trigram`, ticket 68e9dbd1, epic 2908ef8e) : trois
// lettres A-Z, unique parmi les types (relations comprises). Les objets n'en portent plus (ticket
// cbd86bc0, phase 3). Le serveur fait foi (`cartographie/trigram.py`) ; ce contrôle à l'écran
// prévient la personne avant l'envoi, sur la liste qu'elle a déjà.

const TRIGRAM = /^[A-Z]{3}$/
// La forme se vérifie AVANT la mise en majuscules : « ß ».toUpperCase() vaut « SS », et
// « mß » deviendrait le trigramme valide « MSS ». Même règle que `normalized_trigram`.
const TRIGRAM_INPUT = /^[A-Za-z]{3}$/

/** La saisie telle qu'elle sera écrite : rognée, puis en majuscules si c'est trois lettres A-Z. */
export function normalizeTrigram(value: string): string {
  const stripped = value.trim()
  return TRIGRAM_INPUT.test(stripped) ? stripped.toUpperCase() : stripped
}

// Obligatoire à la création ; un type qui en a un ne le perd pas ; un type d’avant le ticket peut
// ne pas en avoir (Gael le saisit dans sa fiche), et un trigramme enregistré est figé (590b2342).

/** Ce qu’il faut pour nommer le type qui porte déjà un trigramme. */
export interface TypeTrigramHolder {
  slug: string
  title: string
  trigram?: string
}

export type TypeTrigramProblem =
  | { kind: 'required' }
  | { kind: 'format' }
  | { kind: 'taken'; holder: TypeTrigramHolder }
  | { kind: 'frozen'; saved: string }

/** Le trigramme enregistré du type `ownSlug` est figé (ticket 590b2342, phase 2 : il ne change
 * plus une fois enregistré) : présent, bien formé et porté par ce seul type. Un trigramme
 * enregistré en erreur (mal formé, doublon écrit à la main) se corrige encore. */
export function settledTypeTrigram(saved: string, types: TypeTrigramHolder[], ownSlug: string | null): boolean {
  if (ownSlug === null || saved === '' || !TRIGRAM.test(saved)) return false
  return !types.some((ty) => ty.slug !== ownSlug && (ty.trigram ?? '') === saved)
}

/** Le problème d’une saisie pour le type `ownSlug` (null : rien à dire). `required` : le champ ne
 * peut pas rester vide (création, ou type qui avait déjà un trigramme). Un trigramme enregistré et
 * figé ne change plus (`frozen`). Un doublon déjà là n’est refusé que si le trigramme change
 * (`saved`) : le type qui le porte se modifie encore. */
export function typeTrigramProblem(
  value: string,
  types: TypeTrigramHolder[],
  ownSlug: string | null,
  { required, saved = '' }: { required: boolean; saved?: string },
): TypeTrigramProblem | null {
  const wanted = normalizeTrigram(value)
  if (wanted === '') return required ? { kind: 'required' } : null
  if (wanted !== saved && settledTypeTrigram(saved, types, ownSlug)) return { kind: 'frozen', saved }
  if (!TRIGRAM.test(wanted)) return { kind: 'format' }
  if (saved !== '' && wanted === saved) return null
  const holder = types.find((ty) => ty.slug !== ownSlug && (ty.trigram ?? '') === wanted)
  return holder ? { kind: 'taken', holder } : null
}
