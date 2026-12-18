import { useEffect, useRef, useState } from 'react'
import { isMac } from '../imports/jsltKeys'

// Les raccourcis clavier d'un écran de dessin (ticket fe227f74). Gael (16/12/2026) : « chaque
// bouton doit avoir son raccourci ». Tout le clavier de l'écran passe par ici, pour ne pas
// semer des écouteurs `keydown` qui se doublonnent (piège 5).
//
// Pourquoi Alt + une touche, lue par `event.code` :
// - Ctrl/⌘ + lettre est déjà pris : par le navigateur (E, P, D, L, R, K, W, T, N, Q, H, M…), et
//   par le composant de dessin (diagram-js : Z, Y, C, V, X, D, A, 0, +, −, Suppr, Retour
//   arrière ; Ossie ne doit capturer aucun de ces raccourcis). Seuls ⌘S et ⌘F, déjà en place,
//   restent sur Ctrl/⌘.
// - Alt + lettre produit sur Mac un caractère spécial (⌥X = « ≈ ») : `event.key` ne vaut plus
//   la lettre, d'où `event.code` (piège 4). Alt + E et Alt + F ouvrent le menu du navigateur
//   sous Windows et Linux : ces deux lettres ne sont jamais choisies.
// - Le code désigne la position physique : sur un clavier AZERTY, `KeyQ` est la touche A. Les
//   lettres retenues (C, G, I, K, L, O, P, R, X) sont à la même place sur QWERTY, AZERTY et
//   QWERTZ ; l'infobulle montre en plus la touche que le clavier du moment met à cette
//   position (`navigator.keyboard.getLayoutMap`, là où le navigateur la donne).
// - AltGr, sous Windows, arrive comme Ctrl + Alt : il sert à taper des caractères, jamais un
//   raccourci (ctrlKey exclu).
// - Aucun raccourci à une seule touche sans modificateur : il serait tapé dans le texte.

export interface Shortcut {
  /** La position physique de la touche (`event.code`) : « KeyX », « Enter ». */
  code: string
  /** Ce qui s'affiche quand le clavier ne dit pas mieux : « X », « ↵ ». */
  label: string
  /** Une touche de fonction seule, sans Alt (F3, F4) : elle ne tape aucun caractère, la
   * règle « jamais une touche seule » ne la concerne pas. */
  plain?: boolean
}

export const alt = (code: string, label = code.replace(/^Key/, '')): Shortcut => ({ code, label })
/** Une touche de fonction seule (« F3 »). */
export const fn = (code: string): Shortcut => ({ code, label: code, plain: true })

/** Les raccourcis de la page d'un modèle (et de son cadre de dessin pour « Recentrer »). */
export const SHORTCUTS = {
  properties: alt('KeyP'),
  export: alt('KeyX'),
  expose: alt('KeyO'),
  snapshots: alt('KeyC'),
  help: alt('KeyI'),
  keys: alt('KeyK'),
  stretch: alt('Enter', '↵'),
  back: alt('KeyL'),
  fit: alt('KeyR'),
  // « Légende » du cadre d'un modèle (ticket 87a8eec1) : G de « léGende », L étant pris par
  // le retour à la liste.
  legend: alt('KeyG'),
  // Gael, 17/12/2026 : « touche F3 pour afficher cacher la boite à outils de gauche et F4 pour
  // afficher / cacher la propertygrid de droite ». Touches seules, comme il les a demandées.
  toolbox: fn('F3'),
  inspector: fn('F4'),
  // « Rattacher… » d'un processus, d'une décision, d'une séquence (Gael, 18/12/2026 : boutons
  // harmonisés avec ceux d'un modèle) : T de « raTTacher », à la même place sur QWERTY,
  // AZERTY et QWERTZ ; A n'y est pas.
  attach: alt('KeyT'),
} as const

// La disposition du clavier, lue une fois (Chrome, Edge) : `KeyX` → la lettre réellement
// gravée à cette position. Ailleurs, la lettre de la touche QWERTY.
let layout: { get: (code: string) => string | undefined } | null = null
let layoutAsked = false
const watchers = new Set<() => void>()
function askLayout() {
  if (layoutAsked) return
  layoutAsked = true
  const keyboard = (
    navigator as unknown as { keyboard?: { getLayoutMap?: () => Promise<{ get: (c: string) => string | undefined }> } }
  ).keyboard
  keyboard
    ?.getLayoutMap?.()
    .then((map) => {
      layout = map
      watchers.forEach((w) => w())
    })
    .catch(() => undefined)
}

/** Le texte d'un raccourci pour une infobulle : « ⌥X » sur Mac, « Alt+X » ailleurs. */
export function useShortcutText(): (shortcut: Shortcut) => string {
  const [, rerender] = useState(0)
  useEffect(() => {
    const watcher = () => rerender((n) => n + 1)
    watchers.add(watcher)
    askLayout()
    return () => void watchers.delete(watcher)
  }, [])
  return (shortcut) => {
    if (shortcut.plain) return shortcut.label
    const physical = layout?.get(shortcut.code)
    const key = physical && physical.length === 1 ? physical.toUpperCase() : shortcut.label
    return isMac() ? `⌥${key}` : `Alt+${key}`
  }
}

/** Le raccourci de sauvegarde et de recherche, déjà en place sur Ctrl/⌘ (affichage seul). */
export const modText = (letter: string) => (isMac() ? `⌘${letter}` : `Ctrl+${letter}`)

/** Une infobulle : le nom du bouton, puis son raccourci entre parenthèses. */
export const withShortcut = (name: string, text: string | undefined) => (text ? `${name} (${text})` : name)

/** Une saisie de texte a le clavier : champ, zone de texte, liste, texte éditable (un libellé
 * édité dans le dessin, diagram-js ouvre un `contenteditable`) ou éditeur de code. */
export function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.isContentEditable || target.getAttribute('contenteditable') === 'true') return true
  if (target.closest('.monaco-editor, .CodeMirror, .cm-editor')) return true
  return ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)
}

/** Une fenêtre d'Ossie est ouverte par-dessus la page : le clavier est à elle. */
export function dialogOpen(): boolean {
  return document.querySelector('[role="dialog"], dialog[open]') !== null
}

/** La cible réelle d'une frappe : les composants gardent leur clavier dans une racine d'ombre,
 * où `event.target` est ramené à leur élément hôte. */
function realTarget(e: KeyboardEvent): EventTarget | null {
  return e.composedPath()[0] ?? e.target
}

export const isAlt = (e: KeyboardEvent, shortcut: Shortcut) =>
  (shortcut.plain ? !e.altKey : e.altKey) && !e.ctrlKey && !e.metaKey && !e.shiftKey && e.code === shortcut.code

export interface ShortcutBinding {
  shortcut: Shortcut
  run: () => void
  /** Faux : le raccourci est reconnu (et retenu, pour que le navigateur ne fasse rien d'autre)
   * mais ne fait rien (bouton grisé). Un bouton absent (sans droit) n'a pas de liaison. */
  enabled?: boolean
}

/**
 * L'écouteur unique des raccourcis Alt d'un écran. Il est retiré au démontage (une fois la page
 * quittée, rien ne doit plus réagir), lit toujours les dernières liaisons sans se réinscrire, et
 * se tait quand une saisie de texte ou une fenêtre a le clavier.
 */
export function useShortcuts(bindings: ShortcutBinding[]) {
  const latest = useRef(bindings)
  latest.current = bindings
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const binding = latest.current.find((b) => isAlt(e, b.shortcut))
      if (!binding) return
      // Une touche de fonction ne tape rien : elle agit aussi depuis un champ (la grille des
      // propriétés a souvent le clavier quand on veut la masquer).
      if ((!binding.shortcut.plain && isTyping(realTarget(e))) || dialogOpen()) return
      e.preventDefault()
      // La touche tenue répète l'appui : pas un nouvel appui (comme Ctrl+S, ticket 1d534d68).
      if (e.repeat || binding.enabled === false) return
      binding.run()
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [])
}

/**
 * Échap, pour sortir d'un mode. Écouté en phase montante : ce qui a déjà pris Échap (menu du
 * dessin, recherche, libellé en cours d'édition, fenêtre) l'a retenu ou y a la main, et ce
 * Échap-là ne sort pas du mode (piège 6).
 */
export function useEscape(active: boolean, onEscape: () => void) {
  const latest = useRef(onEscape)
  latest.current = onEscape
  useEffect(() => {
    if (!active) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return
      if (isTyping(realTarget(e)) || dialogOpen()) return
      latest.current()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [active])
}
