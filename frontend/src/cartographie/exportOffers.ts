// Ce que la fenêtre d'export propose (ticket 13c856d1) : l'union, sans doublon, de ce que le
// composant annonce (standard d'export urban-*) et de ce qu'Ossie sait produire lui-même. Un
// triplet (format, genre, version) annoncé par le composant est produit par lui ; un triplet
// qu'Ossie est seul à savoir faire reste produit par Ossie (repli). Rien n'est figé par
// composant : dès qu'un composant annonce un triplet, il le prend, sans changement ici.

import type { DiagramExportFormats } from '../apiClient'
import type { ExportCapabilities, ExportOptionSpec, ExportOptionValue } from './urbanExport'

/** Qui produit un triplet : le composant, ou Ossie (générateur du serveur, ancien SVG). */
export type ExportProducer = 'component' | 'ossie'

export interface OfferVersion {
  id: string
  /** Libellé du composant. */
  label?: string
  by: ExportProducer
}

export interface OfferGenre {
  /** Identifiant du composant ; à défaut, celui d'Ossie. */
  id: string
  /** Libellé du composant. */
  label?: string
  /** Le même genre chez Ossie, quand il sait le produire (demandé au serveur sous ce nom). */
  ossie?: string
  /** Genre d'Ossie dont la fenêtre reprend le libellé (le même dessin, en SVG comme en PNG). */
  named?: string
  versions: OfferVersion[]
}

export interface OfferFormat {
  id: string
  /** Libellé du composant. */
  label?: string
  genres: OfferGenre[]
  /** Contenu binaire (PNG) : téléchargé, jamais copié ni montré en texte. */
  binary: boolean
  /** Options du format, telles que le composant les décrit. */
  options: ExportOptionSpec[]
}

export interface ExportOffers {
  /** Nom du composant qui a répondu ; vide s'il ne suit pas le standard. */
  component: string
  formats: OfferFormat[]
}

/** Ce qu'Ossie préfère au défaut annoncé par le composant, par option réservée du standard.
 * SEUL endroit où ce choix est fait. `theme: 'current'` — Gael, 05/12/2026 : « on s'aligne
 * sur les couleurs de ossie ». La valeur n'est retenue que si le composant l'accepte. */
export const HOST_OPTION_DEFAULTS: Record<string, ExportOptionValue> = { theme: 'current' }

/** La valeur présélectionnée d'une option : celle d'Ossie si le composant l'accepte, sinon
 * le défaut du composant. */
export function hostDefault(spec: ExportOptionSpec): ExportOptionValue {
  const wanted = HOST_OPTION_DEFAULTS[spec.id]
  if (wanted === undefined) return spec.default
  if (spec.type === 'enum') return (spec.values ?? []).some((v) => v.id === wanted) ? wanted : spec.default
  if (spec.type === 'number') {
    const inRange = typeof wanted === 'number' && wanted >= (spec.min ?? -Infinity) && wanted <= (spec.max ?? Infinity)
    return inRange ? wanted : spec.default
  }
  return typeof wanted === (spec.type === 'boolean' ? 'boolean' : 'string') ? wanted : spec.default
}

/** L'union des offres. `fallback` : ce qu'Ossie sait produire (route `…/export/formats`) ;
 * `caps` : ce qu'annonce le composant, `null` s'il ne suit pas le standard ; `aliases` : genre
 * d'Ossie → genre du vocabulaire du standard, quand Ossie l'a nommé autrement ; `keep` :
 * formats qu'Ossie produit lui-même même si le composant les annonce.
 *
 * Ordre : les formats qu'Ossie proposait déjà gardent leur place (le défaut de la fenêtre ne
 * change pas), ceux que seul le composant annonce viennent ensuite, dans son ordre. */
export function mergeOffers(
  fallback: DiagramExportFormats,
  caps: ExportCapabilities | null,
  aliases: Record<string, string> = {},
  keep: string[] = [],
): ExportOffers {
  const formats: OfferFormat[] = Object.entries(fallback.formats).map(([id, offer]) => ({
    id,
    binary: false,
    options: [],
    genres: offer.genres.map((genre) => ({
      id: aliases[genre] ?? genre,
      ossie: genre,
      named: genre,
      versions: offer.versions.map((version) => ({ id: version, by: 'ossie' as const })),
    })),
  }))
  // Un genre d'Ossie nomme aussi le même genre dans un format qu'il ne produit pas (PNG).
  const names = new Map(formats.flatMap((f) => f.genres.map((g) => [g.id, g.ossie as string] as const)))
  for (const announced of caps?.formats ?? []) {
    // Un format qu'Ossie garde pour lui (`keep`) et sait produire : l'offre du composant
    // est ignorée, Ossie le produit.
    if (keep.includes(announced.id) && formats.some((f) => f.id === announced.id)) continue
    let format = formats.find((f) => f.id === announced.id)
    if (!format) {
      format = { id: announced.id, genres: [], binary: false, options: [] }
      formats.push(format)
    }
    format.label = announced.label
    format.binary = announced.output === 'binary'
    format.options = announced.options
    for (const g of announced.genres) {
      let genre = format.genres.find((known) => known.id === g.id)
      if (!genre) {
        genre = { id: g.id, named: names.get(g.id), versions: [] }
        format.genres.push(genre)
      }
      genre.label = g.label
      for (const v of announced.versions) {
        const version = genre.versions.find((known) => known.id === v.id)
        if (version) Object.assign(version, { label: v.label, by: 'component' })
        else genre.versions.push({ id: v.id, label: v.label, by: 'component' })
      }
    }
  }
  return { component: caps?.component.name ?? '', formats }
}
