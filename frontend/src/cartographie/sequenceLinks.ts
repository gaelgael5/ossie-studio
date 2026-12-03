import type { TFunction } from 'i18next'
import type { CartoSequenceReference, CartoSequenceToolbox } from '../apiClient'

// Le marqueur de lien sur le dessin (ticket 481c0dc1). Le composant urban-sequence (0.2.0)
// montre un pictogramme sur chaque participant ou message dont l'entrée d'annexe porte
// `link: { ref, label }` (décision de Gael du 3 décembre 2026 côté composant : pas de
// délégué `attach`, le lien se choisit dans la grille de l'hôte).
//
// Ossie garde ses propres clés dans le fichier : `objet` sur un participant, `flux` sur un
// message (validées par le serveur). `link` n'en est qu'une **vue** : calculée à
// l'ouverture avec le nom à jour, tenue à jour quand la grille change `objet` ou `flux`,
// et retirée avant l'enregistrement. Le fichier ne change pas de format, et le libellé du
// marqueur ne vieillit pas quand un objet est renommé.

/** Ce que l'hôte connaît d'un objet ou d'une relation Flux, pour son libellé. */
export interface LinkTarget {
  name: string
  /** Libellé du type d'un objet. */
  typeLabel?: string | null
  /** Extrémités d'une relation Flux. */
  source?: string | null
  target?: string | null
}

export type LinkTargets = Map<string, LinkTarget>

/** Les clés d'annexe d'Ossie qui portent un lien. */
const LINK_KEYS = ['objet', 'flux'] as const

function refOf(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null
}

function entryLinkRef(entry: Record<string, unknown>): string | null {
  for (const key of LINK_KEYS) {
    const ref = refOf(entry[key])
    if (ref) return ref
  }
  return null
}

/** Les objets et relations connus : ceux que cite la séquence (à l'ouverture, aussi en
 * lecture seule) puis, s'ils sont chargés, tous ceux de la boîte à outils. */
export function linkTargets(
  references: CartoSequenceReference[] | undefined,
  tools?: CartoSequenceToolbox | null,
): LinkTargets {
  const out: LinkTargets = new Map()
  for (const r of references ?? []) {
    out.set(r.ref, {
      name: r.nom || r.cle,
      typeLabel: r.type_label ?? r.type,
      source: r.source_name ?? null,
      target: r.target_name ?? null,
    })
  }
  for (const o of tools?.objets ?? []) out.set(o.ref, { name: o.name || o.key, typeLabel: o.type_label })
  for (const f of tools?.flux ?? []) {
    out.set(f.ref, { name: f.name || f.key, source: f.source_name ?? f.source, target: f.target_name ?? f.target })
  }
  return out
}

/** Le libellé du marqueur : le nom et le type d'un objet, le nom et les deux extrémités
 * d'une relation Flux, écrits comme dans la grille (mêmes clés de traduction). */
export function linkLabel(t: TFunction, target: LinkTarget): string {
  if (target.source || target.target) {
    return t('cartoSeqFlowChoice', { name: target.name, source: target.source ?? '?', target: target.target ?? '?' })
  }
  if (target.typeLabel) return t('cartoSeqObjectChoice', { name: target.name, type: target.typeLabel })
  return target.name
}

/** Le `link` d'une référence, ou `null` si elle est introuvable (objet supprimé : pas de
 * marqueur, le serveur le signale à la lecture). */
export function linkOf(t: TFunction, ref: string | null, targets: LinkTargets): { ref: string; label: string } | null {
  if (!ref) return null
  const target = targets.get(ref)
  return target ? { ref, label: linkLabel(t, target) } : null
}

/** L'annexe donnée au composant à l'ouverture : chaque entrée qui porte `objet` ou `flux`
 * reçoit son `link`. L'annexe d'origine n'est pas modifiée. */
export function withDerivedLinks(
  t: TFunction,
  extend: Record<string, unknown> | null,
  targets: LinkTargets,
): Record<string, unknown> | null {
  if (!extend || typeof extend.items !== 'object' || extend.items === null) return extend
  const items: Record<string, unknown> = {}
  for (const [id, value] of Object.entries(extend.items as Record<string, unknown>)) {
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      const entry = value as Record<string, unknown>
      const link = linkOf(t, entryLinkRef(entry), targets)
      items[id] = link && !('link' in entry) ? { ...entry, link } : entry
    } else {
      items[id] = value
    }
  }
  return { ...extend, items }
}

/** L'annexe à enregistrer : retire les `link` qu'Ossie a calculés (même `ref` que
 * `objet` ou `flux`). Un `link` posé par un autre outil est gardé tel quel. */
export function withoutDerivedLinks(extend: Record<string, unknown>): Record<string, unknown> {
  if (typeof extend.items !== 'object' || extend.items === null) return extend
  const items: Record<string, unknown> = {}
  for (const [id, value] of Object.entries(extend.items as Record<string, unknown>)) {
    if (value && typeof value === 'object' && !Array.isArray(value) && 'link' in value) {
      const { link, ...rest } = value as Record<string, unknown>
      const linkRef = link && typeof link === 'object' ? refOf((link as Record<string, unknown>).ref) : null
      const derived = link === null || (linkRef !== null && linkRef === entryLinkRef(rest))
      items[id] = derived ? rest : value
    } else {
      items[id] = value
    }
  }
  return { ...extend, items }
}

/** Complète une modification d'annexe qui change `objet` ou `flux` avec le `link`
 * correspondant (ou `link: null` quand le lien est retiré), pour que le marqueur suive
 * la grille sans recharger la page. */
export function withLinkPatch(
  t: TFunction,
  extend: Record<string, unknown> | undefined,
  targets: LinkTargets,
): Record<string, unknown> | undefined {
  if (!extend) return extend
  const key = LINK_KEYS.find((k) => k in extend)
  if (!key) return extend
  return { ...extend, link: linkOf(t, refOf(extend[key]), targets) }
}
