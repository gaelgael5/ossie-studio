// Trigramme d'un objet de la cartographie (`_key`, ticket 77a0c330, epic 2908ef8e) : trois
// lettres A-Z, facultatif dans ce lot, unique dans toute la cartographie (objets et
// relations, quel que soit le type). Le serveur fait foi (`cartographie/trigram.py`) ; ce
// contrôle à l'écran prévient la personne avant l'envoi, sur la liste qu'elle a déjà.

const TRIGRAM = /^[A-Z]{3}$/
// La forme se vérifie AVANT la mise en majuscules : « ß ».toUpperCase() vaut « SS », et
// « mß » deviendrait le trigramme valide « MSS ». Même règle que `normalized_trigram`.
const TRIGRAM_INPUT = /^[A-Za-z]{3}$/

/** Ce qu'il faut pour nommer l'objet qui porte déjà un trigramme (type, clé, nom). */
export interface TrigramHolder {
  ref: string
  key: string
  name: string
  type_title: string
  trigram?: string
}

export type TrigramProblem = { kind: 'format' } | { kind: 'taken'; holder: TrigramHolder }

/** La saisie telle qu'elle sera écrite : rognée, puis en majuscules si c'est trois lettres A-Z. */
export function normalizeTrigram(value: string): string {
  const stripped = value.trim()
  return TRIGRAM_INPUT.test(stripped) ? stripped.toUpperCase() : stripped
}

/** Un autre objet que `ownRef` qui porte déjà ce trigramme. */
export function trigramHolder<T extends TrigramHolder>(value: string, objects: T[], ownRef: string | null): T | undefined {
  const wanted = normalizeTrigram(value)
  return objects.find((o) => o.ref !== ownRef && (o.trigram ?? '') === wanted)
}

/** Le problème d'une saisie (null : rien à dire, champ vide compris). Remettre le sien n'en est pas un. */
export function trigramProblem(value: string, objects: TrigramHolder[], ownRef: string | null): TrigramProblem | null {
  const wanted = normalizeTrigram(value)
  if (wanted === '') return null
  if (!TRIGRAM.test(wanted)) return { kind: 'format' }
  const holder = trigramHolder(wanted, objects, ownRef)
  return holder ? { kind: 'taken', holder } : null
}

// --- Trigramme des types (`x-trigram`, ticket 68e9dbd1) ---------------------------------------
// Même forme que celui des objets, mais unique parmi les TYPES (relations comprises) et distinct
// de celui des objets. Obligatoire à la création ; un type qui en a un ne le perd pas ; un type
// d’avant le ticket peut ne pas en avoir (Gael le saisit dans sa fiche). Le serveur fait foi.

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
