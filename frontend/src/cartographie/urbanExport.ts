// Le standard d'export des composants `urban-*` (docflow `globals`, « STANDARD — Export des
// composants web urban-* », version 1 ; ticket 13c856d1). Gael, 05/12/2026 : « je préférerais
// que les exports soient toujours en charge par les composants eux-mêmes ». Deux méthodes sur
// l'élément : `getExportCapabilities()` dit ce qu'il sait exporter, `exportDiagram(request)`
// produit le fichier — y compris sur un élément créé et jamais mis dans la page.
//
// Ossie interroge le composant sans le connaître (§6 du standard) : ce module porte les types
// du standard (repris de `types/contract/exportTypes.d.ts` des paquets), la découverte, et
// une « session » d'export — un élément chargé une fois avec le document enregistré, qui sert
// tous les exports d'une fenêtre. Un composant qui n'a pas les deux méthodes, ou qui annonce
// une autre version du standard, est ignoré sans bruit : Ossie garde alors ses propres exports.

import type { DiagramExport } from '../apiClient'
import { ApiRequestError } from '../errors'

/** Version du standard qu'Ossie comprend. */
export const EXPORT_STANDARD = '1'

export type ExportOptionValue = boolean | number | string

/** Un choix nommé (genre, version, valeur d'option, vue) : `label` est dans la langue du
 * composant, l'hôte peut le traduire par l'`id`. */
export interface ExportNamed {
  id: string
  label: string
}

export interface ExportOptionSpec {
  id: string
  label: string
  type: 'boolean' | 'number' | 'string' | 'enum'
  default: ExportOptionValue
  /** Pour `enum` : valeurs autorisées. */
  values?: ExportNamed[]
  /** Pour `number` : bornes acceptées (incluses). */
  min?: number
  max?: number
}

export interface ExportFormat {
  /** Vocabulaire commun à tous les composants : svg, png, mermaid, plantuml, bpmn, dmn… */
  id: string
  label: string
  mediaType: string
  extension: string
  /** `text` : contenu en chaîne ; `binary` : en `Uint8Array` (PNG). */
  output: 'text' | 'binary'
  /** Au moins un ; le premier est le défaut. */
  genres: ExportNamed[]
  /** Au moins une ; la première est le défaut. */
  versions: ExportNamed[]
  /** `view` : un export par vue (modèle ArchiMate) ; `document` : le document entier. */
  scope: 'view' | 'document'
  options: ExportOptionSpec[]
}

export interface ExportCapabilities {
  standard: string
  component: { name: string; version: string }
  formats: ExportFormat[]
}

export interface ExportRequest {
  format: string
  genre?: string
  version?: string
  /** Formats de portée `view` : la vue ; absente = la vue courante de l'élément. */
  view?: string
  options?: Record<string, ExportOptionValue>
}

export interface ExportWarning {
  code: string
  message: string
  itemId?: string
}

export interface ExportResult {
  format: string
  genre: string
  version: string
  mediaType: string
  /** Nom proposé par le composant : slug du nom du document, extension comprise. */
  filename: string
  content: string | Uint8Array
  view?: ExportNamed
  views?: ExportNamed[]
  counts: { exported: Record<string, number>; skipped: Record<string, number> }
  warnings: ExportWarning[]
}

/** Les deux méthodes du standard, sur l'élément ; absentes d'un composant plus ancien. */
export interface StandardExport {
  getExportCapabilities?: () => Promise<ExportCapabilities>
  exportDiagram?: (request: ExportRequest) => Promise<ExportResult>
}

/** Codes d'erreur du standard : le rejet d'`exportDiagram` en porte un dans `code`. */
const ERROR_CODES = [
  'EXPORT_FORMAT_UNKNOWN',
  'EXPORT_GENRE_UNKNOWN',
  'EXPORT_VERSION_UNKNOWN',
  'EXPORT_OPTION_INVALID',
  'EXPORT_VIEW_UNKNOWN',
  'EXPORT_NO_DOCUMENT',
  'EXPORT_FAILED',
]

/** Le composant expose-t-il les deux méthodes du standard ? */
export function supportsExport(element: unknown): element is Required<StandardExport> {
  const e = element as StandardExport | null
  return typeof e?.getExportCapabilities === 'function' && typeof e?.exportDiagram === 'function'
}

function named(value: unknown): value is ExportNamed[] {
  return Array.isArray(value) && value.length > 0 && value.every((v) => typeof (v as ExportNamed | null)?.id === 'string')
}

/** Ce qu'annonce un élément, ou `null` s'il n'implémente pas le standard que comprend Ossie
 * (méthodes absentes, autre version, réponse illisible). Ne lève jamais : un composant qui ne
 * suit pas le standard n'est pas une erreur, Ossie garde ses propres exports. */
export async function readCapabilities(element: unknown): Promise<ExportCapabilities | null> {
  if (!supportsExport(element)) return null
  let caps: Partial<ExportCapabilities> | null
  try {
    caps = await element.getExportCapabilities()
  } catch {
    return null
  }
  if (!caps || caps.standard !== EXPORT_STANDARD || !Array.isArray(caps.formats)) return null
  // Un format mal décrit est écarté, pas les autres.
  const formats = caps.formats
    .filter((f) => typeof f?.id === 'string' && named(f.genres) && named(f.versions))
    .map((f) => ({ ...f, options: Array.isArray(f.options) ? f.options : [] }))
  return {
    standard: EXPORT_STANDARD,
    component: { name: String(caps.component?.name ?? ''), version: String(caps.component?.version ?? '') },
    formats,
  }
}

/** L'erreur d'un composant, dans la forme que la fenêtre traduit (`errors.export_*`, comme
 * une erreur de l'API). Le standard : l'hôte se fonde sur `code`, jamais sur le message. */
export function exportFailure(error: unknown): ApiRequestError {
  if (error instanceof ApiRequestError) return error
  const e = (error ?? {}) as { code?: unknown; message?: unknown; detail?: { requested?: unknown } | null }
  const code = typeof e.code === 'string' && ERROR_CODES.includes(e.code) ? e.code.toLowerCase() : 'export_failed'
  // `EXPORT_FAILED` et toute erreur hors standard : le message, libre, est le seul détail.
  const detail = code === 'export_failed' ? String(e.message ?? error ?? '') : String(e.detail?.requested ?? '')
  return new ApiRequestError({ error: code, error_args: { detail } }, 0)
}

/** Le nom de fichier qu'Ossie donne à un export produit par un composant (Gael, 05/12/2026 :
 * Ossie impose son nom). La base est celle de l'objet exporté — le composant, lui, nomme
 * d'après le titre du diagramme, et toute séquence sans titre s'appellerait `sequence.png` —,
 * l'extension est celle du fichier que rend le composant ; à défaut (aucune, ou autre chose
 * que des lettres et des chiffres), le format demandé. SEUL endroit où ce nom est composé. */
export function hostFilename(base: string, proposed: string | undefined, format: string): string {
  const extension = /\.([A-Za-z0-9]+)$/.exec((proposed ?? '').trim())?.[1]
  return `${base}.${extension ?? format}`
}

/** Le résultat d'un composant, dans la forme que la fenêtre d'export affiche. Le nom de
 * fichier est ici celui que propose le composant : l'hôte le remplace par le sien
 * (`hostFilename`) et n'en garde que l'extension. */
export function toDiagramExport(result: ExportResult): DiagramExport {
  const binary = typeof result.content !== 'string'
  return {
    text: typeof result.content === 'string' ? result.content : '',
    filename: result.filename,
    view: result.view?.id,
    views: result.views?.map((v) => ({ id: v.id, name: v.label })),
    nodes: 0,
    connections: 0,
    skipped: result.counts?.skipped ?? {},
    component: {
      mediaType: result.mediaType,
      bytes: binary ? (result.content as Uint8Array) : undefined,
      exported: result.counts?.exported ?? {},
      warnings: (result.warnings ?? []).map((w) => ({ code: w.code, message: w.message })),
    },
  }
}

/** Le composant qui dessine un diagramme, et comment y charger le document enregistré. */
export interface ExportTarget {
  tag: string
  /** Charge le module du composant (il définit seul son élément). */
  define: () => Promise<unknown>
  /** Charge le document enregistré dans un élément neuf, jamais mis dans la page. */
  fill: (element: HTMLElement) => Promise<void>
}

export interface ExportSession {
  /** Ce qu'annonce le composant ; `null` s'il ne suit pas le standard (ou ne se charge pas). */
  capabilities: () => Promise<ExportCapabilities | null>
  /** Un export produit par le composant, sur le document enregistré. */
  produce: (request: ExportRequest) => Promise<DiagramExport>
}

/** Le thème « current » est celui de l'hôte : ses variables CSS (`--urban-sequence-*` de
 * styles.css) ne se lisent que sur un élément dans la page. Mesuré avec urban-sequence 1.2.0 :
 * hors de la page, `theme: 'current'` rend les couleurs par défaut du composant ; dans la page,
 * même en `display: none`, celles d'Ossie. L'élément y est donc posé, masqué, le temps de
 * l'export. `theme` est une option réservée du standard (§4), pas un détail d'un composant. */
function needsPage(request: ExportRequest): boolean {
  return request.options?.theme === 'current'
}

/** Une session d'export : l'élément est créé et chargé à la première demande, puis réutilisé
 * (changer de format, de version ou de densité ne recharge pas le document). Jamais affiché :
 * l'éditeur ouvert dans la page n'est pas touché, sa vue courante non plus. */
export function exportSession(target: ExportTarget): ExportSession {
  let loaded: Promise<HTMLElement> | null = null
  // Un export à la fois : deux exports qui se chevauchent ne se retirent pas la page l'un à l'autre.
  let queue: Promise<unknown> = Promise.resolve()

  function element(): Promise<HTMLElement> {
    if (loaded === null) {
      const loading = (async () => {
        try {
          await target.define()
          const created = document.createElement(target.tag)
          await target.fill(created)
          return created
        } catch (error) {
          // Une erreur de l'API (document introuvable…) garde son code ; le reste vient du composant.
          throw exportFailure(error)
        }
      })()
      loaded = loading
      // Un chargement manqué se retente à la demande suivante.
      loading.catch(() => {
        if (loaded === loading) loaded = null
      })
    }
    return loaded
  }

  async function run(request: ExportRequest): Promise<DiagramExport> {
    const created = await element()
    if (!supportsExport(created)) throw exportFailure(new Error(`${target.tag} : exportDiagram absent`))
    const inPage = needsPage(request)
    if (inPage) {
      created.style.display = 'none'
      document.body.append(created)
    }
    try {
      return toDiagramExport(await created.exportDiagram(request))
    } catch (error) {
      // Pas de repli vers les exports d'Ossie : l'erreur du composant est montrée.
      throw exportFailure(error)
    } finally {
      // `Element.prototype.remove` : celui d'urban-sequence retire des items du diagramme.
      if (inPage) Element.prototype.remove.call(created)
    }
  }

  return {
    async capabilities() {
      try {
        await target.define()
        return await readCapabilities(document.createElement(target.tag))
      } catch {
        return null
      }
    },
    produce(request) {
      const next = queue.then(() => run(request))
      queue = next.catch(() => undefined)
      return next
    },
  }
}
