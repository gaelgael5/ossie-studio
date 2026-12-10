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
