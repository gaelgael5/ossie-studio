// La propriété sélectionnée dans l'éditeur visuel (jsonjoy-builder) : la bibliothèque
// ne signale pas de sélection et n'offre aucun point d'extension qui connaisse le nom
// d'une propriété (ses « slots » ne reçoivent que leur contenu). L'Inspecteur d'un type
// (ticket 053d7451) la déduit donc du geste : un clic ou un focus dans la carte d'une
// propriété la sélectionne. La liste elle-même n'est pas modifiée.
//
// Repères du rendu de jsonjoy-builder (1.0.x) : chaque carte de propriété a pour
// premier enfant son en-tête `[data-jsonjoy-slot="field-header"]`, qui porte le nom
// dans `.json-field-label` ; une propriété imbriquée a sa carte dans celle de son parent.

const HEADER = 'field-header'
/** Repère posé sur la carte de la propriété sélectionnée (trait de sélection). */
export const PICKED_ATTRIBUTE = 'data-pg-picked'

function headerOf(frame: Element): Element | undefined {
  return Array.from(frame.children).find((child) => child.getAttribute('data-jsonjoy-slot') === HEADER)
}

/** Le nom d'une carte ; `editing` : pendant la saisie du nom (un clic sur le nom
 *  l'ouvre), le champ de saisie le porte encore. */
function nameOf(frame: Element, editing = false): string | null {
  const header = headerOf(frame)
  const label = header?.querySelector('.json-field-label')
  const text = label?.textContent?.trim() || (editing ? header?.querySelector('input')?.value.trim() : '')
  return text ? text : null
}

/** La carte de propriété de premier niveau qui contient `target` (sous `root`). */
function outerFrame(target: Element, root: Element): Element | null {
  let frame: Element | null = null
  for (let el: Element | null = target; el && el !== root; el = el.parentElement) {
    if (headerOf(el)) frame = el
  }
  return frame
}

/** Le nom de la propriété de premier niveau désignée par un geste dans la liste ;
 *  null hors d'une carte, ou pendant la saisie de son nom. */
export function pickedField(target: EventTarget | null, root: Element): string | null {
  if (!(target instanceof Element) || !root.contains(target)) return null
  const frame = outerFrame(target, root)
  return frame ? nameOf(frame) : null
}

/** Pose le repère de sélection sur la carte de premier niveau nommée `name`. */
export function markPicked(root: Element, name: string | null): void {
  for (const el of Array.from(root.querySelectorAll(`[${PICKED_ATTRIBUTE}]`))) el.removeAttribute(PICKED_ATTRIBUTE)
  if (!name) return
  for (const header of Array.from(root.querySelectorAll(`[data-jsonjoy-slot="${HEADER}"]`))) {
    const frame = header.parentElement
    if (!frame || outerFrame(frame, root) !== frame) continue
    if (nameOf(frame, true) === name) {
      frame.setAttribute(PICKED_ATTRIBUTE, '')
      return
    }
  }
}

// Ticket f3363062 : la contrainte d'un champ se règle à toute profondeur (Clients ›
// Subscriptions › Plan, dans les éléments d'une liste). Le geste désigne alors la suite des
// cartes qui contiennent la cible, de la plus extérieure à la plus intérieure ; la
// sélection de premier niveau ci-dessus reste celle des autres réglages de l'Inspecteur.

/** Les noms des cartes qui contiennent `target`, de la plus extérieure à la plus
 *  intérieure ; null hors d'une carte, ou pendant la saisie d'un nom (sauf `editing` :
 *  le champ de saisie porte encore le nom, pour le trait de sélection). */
export function pickedPath(target: EventTarget | null, root: Element, editing = false): string[] | null {
  if (!(target instanceof Element) || !root.contains(target)) return null
  const names: string[] = []
  for (let el: Element | null = target; el && el !== root; el = el.parentElement) {
    if (!headerOf(el)) continue
    const name = nameOf(el, editing)
    if (!name) return null
    names.unshift(name)
  }
  return names.length > 0 ? names : null
}

/** Pose le repère de sélection sur la carte désignée par la suite de noms `path`. */
export function markPickedPath(root: Element, path: string[]): void {
  for (const el of Array.from(root.querySelectorAll(`[${PICKED_ATTRIBUTE}]`))) el.removeAttribute(PICKED_ATTRIBUTE)
  const wanted = path.join('\u0000')
  for (const header of Array.from(root.querySelectorAll(`[data-jsonjoy-slot="${HEADER}"]`))) {
    const frame = header.parentElement
    if (frame && pickedPath(header, root, true)?.join('\u0000') === wanted) {
      frame.setAttribute(PICKED_ATTRIBUTE, '')
      return
    }
  }
}
