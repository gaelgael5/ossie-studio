import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoNeighbourhood, DiagramExport, DiagramExportFormats } from '../apiClient'
import { slugify } from '../slug'
import { ExportDialog } from './ExportDialog'
import type { ExportChoice } from './ExportDialog'
import { mergeOffers } from './exportOffers'
import { modelExportLoader, renderModelSvg } from './svgExport'
import { ARCHIMATE_TAG, loadUrbanArchimate } from './urbanArchimate'
import type { ArchimateElement } from './urbanArchimate'
import { loadForImageExport } from './VanishedItems'
import { applyReferenceStyles, fetchRelationStyles } from './relationStyles'
import type { RelationStyles } from './relationStyles'
import { BPMN_TAG, loadUrbanBpmn } from './urbanBpmn'
import type { BpmnElement } from './urbanBpmn'
import { DMN_TAG, loadUrbanDmn } from './urbanDmn'
import type { DmnElement } from './urbanDmn'
import { exportSession, hostFilename } from './urbanExport'
import { SEQUENCE_TAG, applySequenceDrawing, loadUrbanSequence } from './urbanSequence'
import type { SequenceElement } from './urbanSequence'

// Export d'un diagramme de la cartographie — modèle, séquence, processus BPMN, décision DMN —
// par la même fenêtre (`ExportDialog`, epic fcb186f5). Depuis le ticket 13c856d1, tout ce que
// le composant du diagramme annonce (standard d'export urban-*, `urbanExport.ts`) est produit
// par lui, sur un élément chargé avec le document enregistré et jamais mis dans la page. Ce
// qu'Ossie produisait lui-même — Mermaid et PlantUML par le serveur, SVG par l'ancienne
// méthode du composant (`renderSequenceSvg`, `renderProcessSvg`, `svgExport.ts`) — reste le
// repli des triplets que le composant n'annonce pas.

export const FORMAT_SVG = 'svg'

/** Monte un élément hors écran (mis en page, invisible), le temps de `render`. */
export async function offscreen<E extends HTMLElement, T>(tag: string, render: (element: E) => Promise<T>): Promise<T> {
  const element = document.createElement(tag) as E
  element.style.cssText = 'position:fixed;left:-20000px;top:0;width:1200px;height:800px;visibility:hidden'
  document.body.append(element)
  try {
    return await render(element)
  } finally {
    // `Element.prototype.remove` : celui d'`urban-sequence` retire des items s'il reçoit
    // des identifiants (voir `SequenceElement.remove`), sans argument il quitte la page.
    Element.prototype.remove.call(element)
  }
}

/** Le SVG d'une séquence, par `exportSvg()` du composant (thème d'Ossie, styles intégrés).
 * Repli : n'est appelé que si le composant n'annonce pas `svg` (standard d'export). */
export async function renderSequenceSvg(spaceId: string, branchId: string, key: string): Promise<DiagramExport> {
  // Le style du trait des messages liés à une relation, par type (ticket e64d1d6b) :
  // `exportSvg` le dessine.
  const [content, styles] = await Promise.all([
    api.cartoSequenceContent(spaceId, branchId, key),
    fetchRelationStyles(spaceId, branchId),
  ])
  await loadUrbanSequence()
  return offscreen<SequenceElement, DiagramExport>(SEQUENCE_TAG, async (element) => {
    element.readonly = true
    applyReferenceStyles(element, styles)
    // Icônes et écart de l'éditeur (epic 35d47731) : même dessin dans l'export.
    applySequenceDrawing(element, content)
    element.setSource({ mermaid: content.mermaid, extend: content.extend })
    const text = await element.exportSvg()
    const model = element.getModel()
    return {
      text,
      filename: `${key.toLowerCase()}.svg`,
      nodes: model.participants.length,
      connections: model.items.filter((i) => i.kind === 'message').length,
      skipped: {},
    }
  })
}

/** Le SVG d'un processus : le dessin du fichier (`bpmndi`) par `exportSvg()` d'urban-bpmn.
 * Repli : n'est appelé que si le composant n'annonce pas `svg` (standard d'export). */
export async function renderProcessSvg(spaceId: string, branchId: string, key: string): Promise<DiagramExport> {
  const content = await api.getCartoProcessContent(spaceId, branchId, key)
  await loadUrbanBpmn()
  return offscreen<BpmnElement, DiagramExport>(BPMN_TAG, async (element) => {
    element.readOnly = true
    await element.loadXml(content.content, { references: content.references })
    const text = await element.exportSvg()
    // Les compteurs de la fenêtre, comme pour Mermaid et PlantUML : tâches et passerelles,
    // flux de séquence, lus dans le fichier BPMN.
    const names = Array.from(new DOMParser().parseFromString(content.content, 'application/xml').getElementsByTagName('*')).map(
      (e) => e.localName,
    )
    return {
      text,
      filename: `${key.toLowerCase()}.svg`,
      nodes: names.filter((n) => /Task$|^task$|^callActivity$|^subProcess$|^transaction$|Gateway$/.test(n)).length,
      connections: names.filter((n) => n === 'sequenceFlow').length,
      skipped: {},
    }
  })
}

/** Où se trouve le diagramme exporté. */
interface At {
  spaceId: string
  branchId: string
  /** Clé du diagramme ; pour un modèle, son slug. */
  key: string
}

/** Ce qu'Ossie sait d'un genre de diagramme pour l'exporter : le composant qui le dessine et
 * comment y charger le document enregistré, puis ses propres exports (repli). Aucune liste de
 * formats ici : ceux du composant sont découverts, ceux d'Ossie annoncés par le serveur. */
interface ExportKind {
  title: string
  /** Premier segment de la clé de cache de la fenêtre. */
  cache: string
  tag: string
  define: () => Promise<unknown>
  /** Charge le document enregistré dans un élément neuf, jamais mis dans la page. */
  fill: (element: HTMLElement, at: At) => Promise<void>
  /** Les formats qu'Ossie sait produire lui-même. */
  formats: (at: At) => Promise<DiagramExportFormats>
  /** L'export par Ossie (serveur, ou ancien SVG du navigateur). */
  ossie: (at: At, choice: ExportChoice) => Promise<DiagramExport>
  /** Genre d'Ossie → genre du vocabulaire du standard, quand Ossie l'a nommé autrement. */
  aliases?: Record<string, string>
  /** Formats qu'Ossie garde pour lui même quand le composant les annonce. */
  keep?: string[]
  /** La base du nom de fichier d'un export produit par le composant : celle qu'Ossie donnait
   * avant le ticket 13c856d1 (Gael, 05/12/2026 : Ossie impose son nom, pas le composant). */
  base: (key: string, made: DiagramExport) => string
}

/** Une séquence, un processus, une décision : la clé en minuscules, comme le serveur
 * (`seq-paiement.mmd`). La clé est unique dans sa sorte, le titre du diagramme ne l'est pas. */
function keyBase(key: string): string {
  return key.toLowerCase()
}

/** Un modèle : son slug, suivi de la vue exportée quand il en a plusieurs — ce que faisaient
 * le serveur (Mermaid, PlantUML) et l'ancien SVG. Un export du modèle entier (échange
 * ArchiMate) ne porte pas de vue : le slug seul. */
function modelBase(slug: string, made: DiagramExport): string {
  const views = made.views ?? []
  const view = views.find((v) => v.id === made.view)
  if (!view || views.length < 2) return slug
  const part = slugify(view.name || view.id) || slugify(view.id)
  return part ? `${slug}-${part}` : slug
}

const KINDS = {
  modeles: {
    title: 'exportModelTitle',
    cache: 'carto-model',
    tag: ARCHIMATE_TAG,
    define: loadUrbanArchimate,
    fill: async (element, at) => {
      // Le style du trait des relations par type (ticket 1b3f33e3), comme dans l'éditeur.
      const [model, styles] = await Promise.all([
        api.getCartoModelHydrated(at.spaceId, at.branchId, at.key),
        fetchRelationStyles(at.spaceId, at.branchId),
      ])
      const archimate = element as ArchimateElement
      archimate.readOnly = true
      await loadForImageExport(archimate, model, styles)
    },
    formats: (at) => api.cartoModelExportFormats(at.spaceId, at.branchId),
    ossie: (at, choice) => modelExportLoader(at.spaceId, at.branchId, at.key)(choice),
    // Mermaid par Ossie (Gael, 08/12/2026) : le composant met le type ArchiMate en
    // sous-titre et ses propres couleurs ; Ossie met le type de l'espace et les couleurs
    // réglées dans « Couleurs des exports » (thème d'Ossie par défaut).
    keep: ['mermaid'],
    base: modelBase,
  },
  sequences: {
    title: 'exportSequenceTitle',
    cache: 'carto-sequences',
    tag: SEQUENCE_TAG,
    define: loadUrbanSequence,
    fill: async (element, at) => {
      // Le style du trait des messages par type (ticket e64d1d6b), comme dans l'éditeur ;
      // `exportDiagram` le dessine.
      const [content, styles] = await Promise.all([
        api.cartoSequenceContent(at.spaceId, at.branchId, at.key),
        fetchRelationStyles(at.spaceId, at.branchId),
      ])
      const sequence = element as SequenceElement
      sequence.readonly = true
      applyReferenceStyles(sequence, styles)
      // Icônes et écart de l'éditeur (epic 35d47731) : `exportDiagram` (svg, png) les dessine.
      applySequenceDrawing(sequence, content)
      sequence.setSource({ mermaid: content.mermaid, extend: content.extend })
    },
    formats: (at) => api.cartoDiagramExportFormats(at.spaceId, at.branchId, 'sequences'),
    ossie: (at, choice) =>
      choice.format === FORMAT_SVG
        ? renderSequenceSvg(at.spaceId, at.branchId, at.key)
        : api.exportCartoDiagram(at.spaceId, at.branchId, 'sequences', at.key, choice),
    // Le dessin du diagramme : « drawing » chez Ossie, « diagram » dans le standard.
    aliases: { drawing: 'diagram' },
    base: keyBase,
  },
  processus: {
    title: 'exportProcessTitle',
    cache: 'carto-processus',
    tag: BPMN_TAG,
    define: loadUrbanBpmn,
    fill: async (element, at) => {
      const content = await api.getCartoProcessContent(at.spaceId, at.branchId, at.key)
      const bpmn = element as BpmnElement
      bpmn.readOnly = true
      await bpmn.loadXml(content.content, { references: content.references })
    },
    formats: (at) => api.cartoDiagramExportFormats(at.spaceId, at.branchId, 'processus'),
    ossie: (at, choice) =>
      choice.format === FORMAT_SVG
        ? renderProcessSvg(at.spaceId, at.branchId, at.key)
        : api.exportCartoDiagram(at.spaceId, at.branchId, 'processus', at.key, choice),
    // Le flowchart Mermaid : Ossie l'a suffixé pour son libellé, le standard suit le mot-clé.
    aliases: { flowchart_bpmn: 'flowchart' },
    base: keyBase,
  },
  // Les décisions DMN (Gael, 05/12/2026 : « ok ») : Ossie n'a aucun export à lui, tout vient
  // du composant urban-dmn (SVG, PNG, DMN).
  decisions: {
    title: 'exportDecisionTitle',
    cache: 'carto-decisions',
    tag: DMN_TAG,
    define: loadUrbanDmn,
    fill: async (element, at) => {
      const content = await api.getCartoDecisionContent(at.spaceId, at.branchId, at.key)
      const dmn = element as DmnElement
      dmn.readOnly = true
      dmn.setXml(content.content, { referencedObjects: content.references })
      if (dmn.lastError) throw new Error(dmn.lastError)
    },
    formats: () => Promise.resolve({ formats: {} }),
    ossie: () => Promise.reject(new Error('aucun export propre à Ossie pour une décision')),
    base: keyBase,
  },
} satisfies Record<string, ExportKind>

export type DiagramExportKind = keyof typeof KINDS

export function DiagramExportDialog({
  spaceId,
  branchId,
  kind,
  diagramKey,
  name,
  onClose,
}: {
  spaceId: string
  branchId: string
  kind: DiagramExportKind
  /** Clé du diagramme ; pour un modèle, son slug. */
  diagramKey: string
  name: string
  onClose: () => void
}) {
  const { t } = useTranslation()
  const source: ExportKind = KINDS[kind]
  const at = useMemo(() => ({ spaceId, branchId, key: diagramKey }), [spaceId, branchId, diagramKey])
  // Une session par fenêtre ouverte : le composant est chargé une fois avec le document
  // enregistré, puis sert tous les exports (formats, versions, options).
  const session = useMemo(
    () => exportSession({ tag: source.tag, define: source.define, fill: (element) => source.fill(element, at) }),
    [source, at],
  )
  return (
    <ExportDialog
      title={t(source.title, { name })}
      queryKey={[source.cache, spaceId, branchId, diagramKey]}
      loadFormats={async () => {
        const [own, announced] = await Promise.all([source.formats(at), session.capabilities()])
        return mergeOffers(own, announced, source.aliases, source.keep)
      }}
      loadExport={async (choice: ExportChoice) => {
        if (choice.by !== 'component') return source.ossie(at, choice)
        const made = await session.produce({
          format: choice.format,
          genre: choice.genre,
          version: choice.version,
          // Absente : la première vue du modèle (l'élément vient d'être chargé).
          ...(choice.view ? { view: choice.view } : {}),
          options: choice.options,
        })
        // Le fichier porte le nom de l'objet, pas celui que propose le composant.
        return { ...made, filename: hostFilename(source.base(diagramKey, made), made.filename, choice.format) }
      }}
      onClose={onClose}
    />
  )
}

/** L'export de la fenêtre « Relations … de <objet> » (ticket 3109d5f0). Gael, 14/12/2026 :
 * « un bouton exporter, pour avoir la même fonction que sur les DSL (modèle ArchiMate,
 * séquence…) ». Le voisinage affiché devient un modèle passager côté serveur (jamais écrit) :
 * la même fenêtre, le même composant `urban-archimate` et les mêmes formats qu'un modèle,
 * sans second exporteur. Seules les relations cochées sont envoyées. */
export function NeighbourhoodExportDialog({
  spaceId,
  branchId,
  neighbourhood,
  centerKey,
  onClose,
}: {
  spaceId: string
  branchId: string
  neighbourhood: CartoNeighbourhood
  /** Clé de l'objet du centre : la base du nom des fichiers. */
  centerKey: string
  onClose: () => void
}) {
  const { t } = useTranslation()
  const model = KINDS.modeles
  // Le modèle hydraté est demandé une fois par fenêtre : le composant et le SVG d'Ossie le
  // partagent. Un échec se retente à la demande suivante, comme le chargement du composant.
  const hydrated = useMemo(() => {
    let loading: Promise<Record<string, unknown>> | null = null
    return () => {
      if (loading === null) {
        const started = api.hydrateCartoNeighbourhood(spaceId, branchId, neighbourhood)
        loading = started
        started.catch(() => {
          if (loading === started) loading = null
        })
      }
      return loading
    }
  }, [spaceId, branchId, neighbourhood])
  // Le style du trait des relations par type (ticket 1b3f33e3) : une fois par fenêtre aussi,
  // partagé par le composant et le SVG d'Ossie.
  const styles = useMemo(() => {
    let loading: Promise<RelationStyles> | null = null
    return () => {
      if (loading === null) {
        const started = fetchRelationStyles(spaceId, branchId)
        loading = started
        started.catch(() => {
          if (loading === started) loading = null
        })
      }
      return loading
    }
  }, [spaceId, branchId])
  const session = useMemo(
    () =>
      exportSession({
        tag: model.tag,
        define: model.define,
        fill: async (element) => {
          const archimate = element as ArchimateElement
          archimate.readOnly = true
          const [content, table] = await Promise.all([hydrated(), styles()])
          await loadForImageExport(archimate, content, table)
        },
      }),
    [model, hydrated, styles],
  )
  const base = `${slugify(centerKey) || 'objet'}-relations`
  return (
    <ExportDialog
      title={t('exportNeighbourhoodTitle', { name: neighbourhood.nom })}
      queryKey={['carto-neighbourhood', spaceId, branchId, neighbourhood.objet, neighbourhood.relations.join('|')]}
      loadFormats={async () => {
        const [own, announced] = await Promise.all([api.cartoModelExportFormats(spaceId, branchId), session.capabilities()])
        return mergeOffers(own, announced, undefined, model.keep)
      }}
      loadExport={async (choice: ExportChoice) => {
        if (choice.by === 'component') {
          const made = await session.produce({
            format: choice.format,
            genre: choice.genre,
            version: choice.version,
            ...(choice.view ? { view: choice.view } : {}),
            options: choice.options,
          })
          return { ...made, filename: hostFilename(base, made.filename, choice.format) }
        }
        if (choice.format === FORMAT_SVG) {
          const [content, table] = await Promise.all([hydrated(), styles()])
          return renderModelSvg(base, content, choice.view, table)
        }
        return api.exportCartoNeighbourhood(spaceId, branchId, {
          ...neighbourhood,
          format: choice.format,
          genre: choice.genre,
          version: choice.version,
        })
      }}
      onClose={onClose}
    />
  )
}
