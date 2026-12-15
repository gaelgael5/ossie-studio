import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { DiagramExportDialog, NeighbourhoodExportDialog, renderSequenceSvg } from './DiagramExport'
import type { DiagramExportKind } from './DiagramExport'
import type { ExportCapabilities, ExportFormat, ExportRequest, ExportResult } from './urbanExport'

// La fenêtre d'export quand le composant suit le standard d'export urban-* (ticket 13c856d1) :
// ce qu'il annonce est produit par lui, le reste par Ossie. Les composants sont simulés (les
// vrais sont servis par le backend) ; un composant d'avant le standard est couvert par
// CartoModels / CartoSequences / CartoProcesses.test.tsx, dont les attentes n'ont pas changé.

vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  loadUrbanArchimate: () => Promise.resolve(),
}))
vi.mock('./urbanBpmn', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanBpmn')>()),
  loadUrbanBpmn: () => Promise.resolve(),
}))
vi.mock('./urbanDmn', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanDmn')>()),
  loadUrbanDmn: () => Promise.resolve(),
}))
vi.mock('./urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanSequence')>()),
  loadUrbanSequence: () => Promise.resolve({ fromPlantUml: () => ({ mermaid: '', warnings: [] }) }),
}))

/** Ce que fait le composant simulé d'une balise, pour le test en cours. */
interface Behaviour {
  /** Absent : composant d'avant le standard (ni capacités, ni `exportDiagram`). */
  caps?: unknown
  /** Ce que rend `exportDiagram` ; lève pour un refus. */
  produce?: (request: ExportRequest) => ExportResult
}
const behaviour: Record<string, Behaviour> = {}
/** Ce qu'a vécu le dernier élément créé puis chargé, par balise. */
interface Trace {
  loaded: unknown[]
  requests: ExportRequest[]
  /** L'élément était-il dans la page à chaque export ? */
  inPage: boolean[]
  /** Appels de l'ancien chemin : `exportSvg()`, ou lecture de l'éditeur interne. */
  legacy: string[]
  everConnected: boolean
  /** Ce qui a été donné, dans l'ordre : `styles` (setRelationStyles) et `load` (ticket 1b3f33e3). */
  steps: string[]
  styles: unknown[]
}
const traces: Record<string, Trace> = {}

function fake(tag: string) {
  return class extends HTMLElement {
    readOnly = false
    readonly = false
    lastError: string | undefined = undefined
    getExportCapabilities?: () => Promise<unknown>
    exportDiagram?: (request: ExportRequest) => Promise<ExportResult>
    trace(): Trace {
      traces[tag] ??= { loaded: [], requests: [], inPage: [], legacy: [], everConnected: false, steps: [], styles: [] }
      return traces[tag]
    }
    constructor() {
      super()
      const b = behaviour[tag]
      if (b?.caps === undefined) return
      this.getExportCapabilities = () => Promise.resolve(b.caps)
      this.exportDiagram = (request) => {
        this.trace().requests.push(request)
        this.trace().inPage.push(this.isConnected)
        try {
          return Promise.resolve((behaviour[tag].produce ?? defaultResult)(request))
        } catch (error) {
          return Promise.reject(error)
        }
      }
    }
    connectedCallback() {
      this.trace().everConnected = true
    }
    // Les chargements des quatre composants.
    loadModel(model: unknown) {
      this.trace().loaded.push(model)
      this.trace().steps.push('load')
      return Promise.resolve({ warnings: [] })
    }
    // urban-archimate 0.16.0 : le style du trait des relations par type (ticket 1b3f33e3).
    setRelationStyles(styles: unknown) {
      this.trace().styles.push(styles)
      this.trace().steps.push('styles')
    }
    setSource(source: unknown) {
      this.trace().loaded.push(source)
      this.trace().steps.push('load')
    }
    // urban-sequence 2.1.0 : le style du trait des messages par type (ticket e64d1d6b).
    setReferenceStyles(styles: unknown) {
      this.trace().styles.push(styles)
      this.trace().steps.push('styles')
    }
    loadXml(xml: string, options: unknown) {
      this.trace().loaded.push({ xml, options })
      return Promise.resolve({ warnings: [] })
    }
    setXml(xml: string, options: unknown) {
      this.trace().loaded.push({ xml, options })
    }
    // L'ancien chemin d'Ossie : ne doit plus servir quand le composant annonce le format.
    exportSvg() {
      this.trace().legacy.push('exportSvg')
      return Promise.resolve('<svg xmlns="http://www.w3.org/2000/svg"><!-- ancien --></svg>')
    }
    getModel() {
      return { autonumber: false, participants: [], items: [], extend: {} }
    }
    get editor() {
      this.trace().legacy.push('editor')
      return null
    }
  }
}

// Les types de l'espace (ticket 1b3f33e3) : seul le flux a un style de trait.
const STYLED_TYPES = [
  { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', style: null, path: 'a', properties: 0, objects: 1, state: null },
  { slug: 'flux', title: 'Flux', archimate: 'Flow', style: { motif: 'plein', couleur: '#1f6feb' }, path: 'f', properties: 0, objects: 1, state: null },
]

beforeAll(() => {
  for (const tag of ['urban-archimate', 'urban-bpmn', 'urban-dmn', 'urban-sequence']) customElements.define(tag, fake(tag))
})

const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
const MEDIA: Record<string, string> = { svg: 'image/svg+xml', png: 'image/png', dmn: 'application/xml' }
/** L'extension des fichiers du composant, quand elle n'est pas l'identifiant du format. */
const EXTENSION: Record<string, string> = { mermaid: 'mmd', plantuml: 'puml', 'archimate-exchange': 'xml' }

function defaultResult(request: ExportRequest): ExportResult {
  return {
    format: request.format,
    genre: request.genre ?? '',
    version: request.version ?? '',
    mediaType: MEDIA[request.format] ?? 'text/plain',
    // Le composant propose un nom d'après le titre du diagramme : Ossie n'en garde que l'extension.
    filename: `du-composant.${EXTENSION[request.format] ?? request.format}`,
    content:
      request.format === 'png'
        ? PNG
        : request.format === 'svg'
          ? '<svg xmlns="http://www.w3.org/2000/svg"/>'
          : `du composant : ${request.format} ${request.version}`,
    counts: { exported: { participant: 2, message: 1 }, skipped: {} },
    warnings: [],
  }
}

function format(id: string, genre: [string, string], versions: string[], extra: Partial<ExportFormat> = {}): ExportFormat {
  return {
    id,
    label: `${id} (composant)`,
    mediaType: MEDIA[id] ?? 'text/plain',
    extension: id,
    output: 'text',
    scope: 'document',
    options: [],
    genres: [{ id: genre[0], label: genre[1] }],
    versions: versions.map((v) => ({ id: v, label: `${id} ${v} (composant)` })),
    ...extra,
  }
}

const MARGIN = { id: 'margin', label: 'Marge autour du dessin (px)', type: 'number' as const, default: 20, min: 0, max: 200 }
const BACKGROUND = { id: 'background', label: 'Couleur de fond', type: 'string' as const, default: '#ffffff' }
const SCALE = { id: 'scale', label: 'Densité', type: 'number' as const, default: 2, min: 1, max: 4 }
const THEME = {
  id: 'theme',
  label: 'Couleurs',
  type: 'enum' as const,
  default: 'light',
  values: [
    { id: 'light', label: 'Claires' },
    { id: 'current', label: 'Thème de l’hôte' },
  ],
}
const WITH_IDS = { id: 'withIds', label: 'Garder les identifiants en commentaires', type: 'boolean' as const, default: false }

/** Ce qu'annonce urban-sequence 1.2.0 (`export-capabilities.json`), réduit aux champs lus. */
const SEQUENCE_CAPS: ExportCapabilities = {
  standard: '1',
  component: { name: 'urban-sequence', version: '1.2.0' },
  formats: [
    format('svg', ['diagram', 'Diagramme de séquence'], ['1.1'], { options: [MARGIN, BACKGROUND, THEME] }),
    format('png', ['diagram', 'Diagramme de séquence'], ['1.2'], { output: 'binary', options: [SCALE, MARGIN, BACKGROUND, THEME] }),
    format('mermaid', ['sequenceDiagram', 'Diagramme de séquence'], ['11', '10'], { options: [WITH_IDS] }),
    format('plantuml', ['sequence', 'Diagramme de séquence'], ['1.2023+'], { options: [WITH_IDS] }),
  ],
}

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const OSSIE_FORMATS: Record<string, unknown> = {
  modeles: {
    mermaid: { genres: ['flowchart'], versions: ['11', '10'] },
    plantuml: { genres: ['archimate'], versions: ['1.2023+'] },
    svg: { genres: ['view'], versions: ['1.1'], client: true },
  },
  sequences: {
    mermaid: { genres: ['sequenceDiagram'], versions: ['11', '10'] },
    plantuml: { genres: ['sequence'], versions: ['1.2023+'] },
    svg: { genres: ['drawing'], versions: ['1.1'], client: true },
  },
  processus: {
    mermaid: { genres: ['flowchart_bpmn'], versions: ['11', '10'] },
    plantuml: { genres: ['activity'], versions: ['1.2023+'] },
    svg: { genres: ['bpmn'], versions: ['1.1'], client: true },
  },
}

function setup(
  kind: DiagramExportKind,
  key: string,
  // Sans nouvel essai, pour qu'un refus se voie tout de suite ; un test passe le client
  // de l'application (nouveaux essais par défaut) pour vérifier ce que fait la fenêtre.
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      calls.push(path)
      let body: unknown = {}
      const formats = /\/cartographie\/(\w+)\/export\/formats$/.exec(path)
      if (formats) body = { formats: OSSIE_FORMATS[formats[1]] }
      else if (path.includes('/export?')) {
        const q = new URL(path, 'http://t').searchParams
        body = { text: `du serveur : ${q.get('format')} ${q.get('version')}`, filename: `du-serveur.${q.get('format')}`, nodes: 3, connections: 2, skipped: {} }
      } else if (path === `${BASE}/sequences/${key}/contenu`) body = { key, mermaid: 'sequenceDiagram\n', extend: { version: 1, items: {} } }
      else if (path === `${BASE}/processus/${key}/contenu`) body = { key, content: '<definitions/>', references: [{ cle: 'OBJ-A', nom: 'A', type: 't' }] }
      else if (path === `${BASE}/decisions/${key}/contenu`) body = { key, content: '<definitions id="DMN"/>', references: [{ cle: 'OBJ-B', nom: 'B', type: 't' }] }
      else if (path === `${BASE}/modeles/${key}/hydrate`) body = { id: 'MOD', vues: [{ id: 'V1' }, { id: 'V2' }] }
      else if (path === `${BASE}/types`) body = { readonly: false, types: STYLED_TYPES }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const onClose = vi.fn()
  const { unmount } = render(
    <QueryClientProvider client={client}>
      <DiagramExportDialog spaceId="s1" branchId="b1" kind={kind} diagramKey={key} name="Paiement" onClose={onClose} />
    </QueryClientProvider>,
  )
  return { calls, onClose, unmount, exports: () => calls.filter((c) => c.includes('/export?')) }
}

function optionsOf(select: HTMLElement): string[] {
  return within(select).getAllByRole('option').map((o) => o.textContent ?? '')
}

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => 'blob:image')
  URL.revokeObjectURL = vi.fn()
})

afterEach(() => {
  for (const tag of Object.keys(behaviour)) delete behaviour[tag]
  for (const tag of Object.keys(traces)) delete traces[tag]
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  document.body.replaceChildren()
})

describe('Fenêtre d’export — composant au standard (ticket 13c856d1)', () => {
  it('séquence : union sans doublon ; chaque triplet annoncé est produit par le composant', async () => {
    behaviour['urban-sequence'] = { caps: SEQUENCE_CAPS }
    const { calls, exports } = setup('sequences', 'SEQ-PAIEMENT')
    const dialog = await screen.findByRole('dialog', { name: 'Exporter la séquence « Paiement »' })
    // Les formats d'Ossie à leur place (le défaut ne change pas), puis le PNG du composant.
    await waitFor(() => expect(optionsOf(within(dialog).getByLabelText('Format'))).toEqual(['Mermaid', 'PlantUML', 'SVG', 'PNG']))
    expect(optionsOf(within(dialog).getByLabelText('Type'))).toEqual(['sequenceDiagram'])
    expect(optionsOf(within(dialog).getByLabelText('Version'))).toEqual(['Mermaid 11', 'Mermaid 10'])
    // Mermaid 11 : par le composant, avec ses options et leurs défauts.
    expect(await within(dialog).findByText('du composant : mermaid 11')).toBeInTheDocument()
    expect(within(dialog).getByRole('status')).toHaveTextContent('Exporté : 2 participants, 1 message.')
    // Le nom d'Ossie (la clé de la séquence) avec l'extension du fichier du composant.
    expect(within(dialog).getByRole('button', { name: 'Télécharger seq-paiement.mmd' })).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'copier' })).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Garder les identifiants en commentaires')).not.toBeChecked()
    expect(traces['urban-sequence'].requests[0]).toEqual({ format: 'mermaid', genre: 'sequenceDiagram', version: '11', options: { withIds: false } })

    const user = userEvent.setup()
    await user.click(within(dialog).getByLabelText('Garder les identifiants en commentaires'))
    await waitFor(() => expect(traces['urban-sequence'].requests.at(-1)?.options).toEqual({ withIds: true }))
    await user.selectOptions(within(dialog).getByLabelText('Version'), '10')
    expect(await within(dialog).findByText('du composant : mermaid 10')).toBeInTheDocument()

    // SVG : un seul genre (« drawing » d'Ossie = « diagram » du composant), libellé d'Ossie ;
    // couleurs d'Ossie présélectionnées, donc élément posé dans la page le temps de l'export.
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'svg')
    expect(optionsOf(within(dialog).getByLabelText('Type'))).toEqual(['Dessin du diagramme'])
    expect(await within(dialog).findByRole('img', { name: 'Aperçu du dessin exporté' })).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Couleurs')).toHaveDisplayValue('Celles d’Ossie')
    expect(within(dialog).getByLabelText('Marge (px)')).toHaveValue(20)
    expect(within(dialog).getByLabelText('Fond (couleur CSS, ou « transparent »)')).toHaveValue('#ffffff')
    expect(traces['urban-sequence'].requests.at(-1)).toEqual({
      format: 'svg',
      genre: 'diagram',
      version: '1.1',
      options: { margin: 20, background: '#ffffff', theme: 'current' },
    })
    expect(traces['urban-sequence'].inPage.at(-1)).toBe(true)
    expect(document.querySelector('urban-sequence')).toBeNull()

    // Rien n'est passé par Ossie : ni le serveur, ni l'ancien `exportSvg()`.
    expect(exports()).toEqual([])
    expect(traces['urban-sequence'].legacy).toEqual([])
    // Le document enregistré n'est chargé qu'une fois pour toute la fenêtre.
    expect(calls.filter((c) => c.endsWith('/sequences/SEQ-PAIEMENT/contenu'))).toHaveLength(1)
    expect(traces['urban-sequence'].loaded).toEqual([{ mermaid: 'sequenceDiagram\n', extend: { version: 1, items: {} } }])
    // Ticket e64d1d6b : le trait des messages réglé par type, donné avant la source.
    expect(traces['urban-sequence'].styles).toEqual([{ flux: { motif: 'plein', couleur: '#1f6feb' } }])
    expect(traces['urban-sequence'].steps).toEqual(['styles', 'load'])
  })

  it('PNG : proposé parce que le composant l’annonce ; téléchargé sous le nom d’Ossie, jamais copié ; densité et fond', async () => {
    behaviour['urban-sequence'] = { caps: SEQUENCE_CAPS }
    setup('sequences', 'SEQ-PAIEMENT')
    const dialog = await screen.findByRole('dialog')
    const user = userEvent.setup()
    await waitFor(() => expect(optionsOf(within(dialog).getByLabelText('Format'))).toContain('PNG'))
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'png')
    expect(optionsOf(within(dialog).getByLabelText('Type'))).toEqual(['Dessin du diagramme'])
    expect(optionsOf(within(dialog).getByLabelText('Version'))).toEqual(['PNG 1.2'])
    const download = await within(dialog).findByRole('button', { name: 'Télécharger seq-paiement.png' })
    // Une image : aperçu, pas de texte ni de « copier ».
    expect(within(dialog).getByRole('img', { name: 'Aperçu du dessin exporté' })).toHaveAttribute('src', 'blob:image')
    expect(within(dialog).queryByRole('button', { name: 'copier' })).not.toBeInTheDocument()
    expect(dialog.querySelector('pre')).toBeNull()
    expect(traces['urban-sequence'].requests.at(-1)).toEqual({
      format: 'png',
      genre: 'diagram',
      version: '1.2',
      options: { scale: 2, margin: 20, background: '#ffffff', theme: 'current' },
    })

    // Le fichier téléchargé : les octets du composant, sous le nom de la séquence.
    const saved: { name: string; blob: Blob }[] = []
    let last: Blob | null = null
    URL.createObjectURL = vi.fn((blob: Blob) => {
      last = blob
      return 'blob:fichier'
    })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      if (last) saved.push({ name: this.download, blob: last })
    })
    await user.click(download)
    expect(saved.map((s) => [s.name, s.blob.type, s.blob.size])).toEqual([['seq-paiement.png', 'image/png', PNG.length]])

    // Densité et fond : décrits par le composant, envoyés tels que choisis.
    const scale = within(dialog).getByLabelText('Densité (× les dimensions du dessin)')
    expect(scale).toHaveAttribute('min', '1')
    expect(scale).toHaveAttribute('max', '4')
    await user.clear(scale)
    await user.type(scale, '3')
    await waitFor(() => expect(traces['urban-sequence'].requests.at(-1)?.options).toMatchObject({ scale: 3, background: '#ffffff' }))
    const background = within(dialog).getByLabelText('Fond (couleur CSS, ou « transparent »)')
    await user.clear(background)
    await user.type(background, 'transparent')
    await waitFor(() => expect(traces['urban-sequence'].requests.at(-1)?.options).toMatchObject({ scale: 3, background: 'transparent' }))
    // Couleurs du composant : l'élément n'a plus besoin de la page.
    await user.selectOptions(within(dialog).getByLabelText('Couleurs'), 'light')
    await waitFor(() => expect(traces['urban-sequence'].requests.at(-1)?.options).toMatchObject({ theme: 'light' }))
    expect(traces['urban-sequence'].inPage.at(-1)).toBe(false)
  })

  it('une autre version du standard : composant ignoré, mêmes choix et mêmes fichiers qu’avant, aucune erreur', async () => {
    behaviour['urban-sequence'] = { caps: { ...SEQUENCE_CAPS, standard: '2' } }
    const { exports } = setup('sequences', 'SEQ-PAIEMENT')
    const dialog = await screen.findByRole('dialog')
    await waitFor(() => expect(optionsOf(within(dialog).getByLabelText('Format'))).toEqual(['Mermaid', 'PlantUML', 'SVG']))
    expect(await within(dialog).findByText('du serveur : mermaid 11')).toBeInTheDocument()
    expect(within(dialog).getByRole('status')).toHaveTextContent('3 élément(s), 2 relation(s).')
    expect(within(dialog).getByRole('button', { name: 'Télécharger du-serveur.mermaid' })).toBeInTheDocument()
    expect(exports()).toEqual([`${BASE}/sequences/SEQ-PAIEMENT/export?format=mermaid&genre=sequenceDiagram&version=11`])
    // Le SVG reste celui de l'ancien chemin (`exportSvg()` du composant).
    await userEvent.setup().selectOptions(within(dialog).getByLabelText('Format'), 'svg')
    expect(optionsOf(within(dialog).getByLabelText('Type'))).toEqual(['Dessin du diagramme'])
    expect(await within(dialog).findByRole('button', { name: 'Télécharger seq-paiement.svg' })).toBeInTheDocument()
    expect(traces['urban-sequence'].legacy).toEqual(['exportSvg'])
    expect(traces['urban-sequence'].requests).toEqual([])
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument()
  })

  it('erreur du composant : message traduit selon son code, aucun repli vers le serveur, aucun nouvel essai', async () => {
    let asked = 0
    behaviour['urban-sequence'] = {
      caps: SEQUENCE_CAPS,
      produce: () => {
        asked += 1
        throw Object.assign(new Error('option « withIds » : refusée'), {
          name: 'ExportError',
          code: 'EXPORT_OPTION_INVALID',
          detail: { requested: 'withIds', accepted: [] },
        })
      },
    }
    // Le client de l'application relance trois fois une requête en échec : pas celle-ci.
    const { exports } = setup('sequences', 'SEQ-PAIEMENT', new QueryClient())
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('Option d’export refusée par le composant : « withIds ».')).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: /Télécharger/ })).not.toBeInTheDocument()
    expect(exports()).toEqual([])
    expect(asked).toBe(1)
  })

  it('processus : un triplet que le composant n’annonce pas reste produit par Ossie', async () => {
    behaviour['urban-bpmn'] = {
      caps: {
        standard: '1',
        component: { name: 'urban-bpmn', version: '0.2.0' },
        formats: [format('mermaid', ['flowchart', 'Flowchart (composant)'], ['11'])],
      },
    }
    const { exports } = setup('processus', 'PRC-RETOURS')
    const dialog = await screen.findByRole('dialog', { name: 'Exporter le processus « Paiement »' })
    // Un seul genre : « flowchart_bpmn » d'Ossie est le « flowchart » du composant.
    await waitFor(() => expect(optionsOf(within(dialog).getByLabelText('Version'))).toEqual(['Mermaid 11', 'Mermaid 10']))
    expect(optionsOf(within(dialog).getByLabelText('Type'))).toEqual(['Flowchart (BPMN)'])
    expect(await within(dialog).findByText('du composant : mermaid 11')).toBeInTheDocument()
    expect(traces['urban-bpmn'].requests).toEqual([{ format: 'mermaid', genre: 'flowchart', version: '11', options: {} }])
    expect(traces['urban-bpmn'].loaded).toEqual([{ xml: '<definitions/>', options: { references: [{ cle: 'OBJ-A', nom: 'A', type: 't' }] } }])
    expect(exports()).toEqual([])
    // Mermaid 10 : le composant ne l'annonce pas, le serveur le produit, sous le nom d'Ossie.
    await userEvent.setup().selectOptions(within(dialog).getByLabelText('Version'), '10')
    expect(await within(dialog).findByText('du serveur : mermaid 10')).toBeInTheDocument()
    expect(exports()).toEqual([`${BASE}/processus/PRC-RETOURS/export?format=mermaid&genre=flowchart_bpmn&version=10`])
    expect(traces['urban-bpmn'].requests).toHaveLength(1)
  })

  it('modèle : la vue choisie est demandée au composant, jamais affiché ; le contournement n’est pas appelé', async () => {
    const views = [
      { id: 'V1', label: 'Coopération' },
      { id: 'V2', label: 'Détail' },
    ]
    behaviour['urban-archimate'] = {
      caps: {
        standard: '1',
        component: { name: 'urban-archimate', version: '0.3.0' },
        formats: [
          format('svg', ['view', 'Vue ArchiMate'], ['1.1'], { scope: 'view', options: [MARGIN, BACKGROUND] }),
          format('png', ['view', 'Vue ArchiMate'], ['1.2'], { scope: 'view', output: 'binary', options: [MARGIN, BACKGROUND, SCALE] }),
          format('archimate-exchange', ['model', 'Modèle'], ['3.1']),
          format('mermaid', ['flowchart', 'Organigramme'], ['11', '10'], { scope: 'view' }),
          format('plantuml', ['archimate', 'ArchiMate'], ['1.2023+'], { scope: 'view' }),
        ],
      },
      produce: (request) => {
        const view = views.find((v) => v.id === request.view) ?? views[0]
        const whole = request.format === 'archimate-exchange'
        return {
          ...defaultResult(request),
          filename: whole ? 'boutique.xml' : `boutique-${view.label.toLowerCase()}.${request.format}`,
          ...(whole ? {} : { view, views }),
          counts: { exported: { element: 3, relation: 1 }, skipped: { note: 1 } },
          warnings: [
            { code: 'EXPORT_NOTE_SKIPPED', message: 'note « Source » laissée de côté' },
            { code: 'EXPORT_FONT_FALLBACK', message: 'police de repli' },
          ],
        }
      },
    }
    const { exports } = setup('modeles', 'boutique-applicatif')
    const dialog = await screen.findByRole('dialog', { name: 'Exporter le modèle « Paiement »' })
    await waitFor(() =>
      expect(optionsOf(within(dialog).getByLabelText('Format'))).toEqual(['Mermaid', 'PlantUML', 'SVG', 'PNG', 'Échange ArchiMate (Open Group)']),
    )
    expect(optionsOf(within(dialog).getByLabelText('Type'))).toEqual(['Flowchart (ArchiMate)'])
    // Mermaid d'un modèle : produit par Ossie (type de l'espace, couleurs réglées — Gael,
    // 08/12/2026), même si le composant l'annonce.
    await waitFor(() => expect(exports().some((c) => c.includes('format=mermaid'))).toBe(true))
    expect((traces['urban-archimate']?.requests ?? []).some((r) => r.format === 'mermaid')).toBe(false)

    const user = userEvent.setup()
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'svg')
    expect(optionsOf(within(dialog).getByLabelText('Type'))).toEqual(['Dessin de la vue'])
    // Le nom d'Ossie, comme avant le ticket : le slug du modèle, puis la vue (il en a deux).
    expect(await within(dialog).findByRole('button', { name: 'Télécharger boutique-applicatif-cooperation.svg' })).toBeInTheDocument()
    // Compteurs et avertissements du composant : traduits par code quand Ossie le connaît.
    expect(await within(dialog).findByRole('status')).toHaveTextContent(
      'Exporté : 3 éléments, 1 relation. Non exporté ou rendu au plus proche : 1 note.',
    )
    expect(within(dialog).getByText('note « Source » laissée de côté')).toBeInTheDocument()
    expect(within(dialog).getByText(/le texte y est rendu avec une police de repli/)).toBeInTheDocument()
    await user.selectOptions(within(dialog).getByLabelText('Vue'), 'V2')
    expect(await within(dialog).findByRole('button', { name: 'Télécharger boutique-applicatif-detail.svg' })).toBeInTheDocument()
    expect(traces['urban-archimate'].requests.at(-1)).toEqual({
      format: 'svg',
      genre: 'view',
      version: '1.1',
      view: 'V2',
      options: { margin: 20, background: '#ffffff' },
    })
    // Le PNG de la même vue porte le libellé du dessin ; l'échange exporte le modèle entier.
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'png')
    expect(optionsOf(within(dialog).getByLabelText('Type'))).toEqual(['Dessin de la vue'])
    expect(await within(dialog).findByRole('button', { name: 'Télécharger boutique-applicatif-detail.png' })).toBeInTheDocument()
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'archimate-exchange')
    expect(optionsOf(within(dialog).getByLabelText('Type'))).toEqual(['Modèle entier'])
    expect(optionsOf(within(dialog).getByLabelText('Version'))).toEqual(['Model Exchange File 3.1'])
    // Le modèle entier : aucune vue dans le nom, l'extension du fichier du composant.
    expect(await within(dialog).findByRole('button', { name: 'Télécharger boutique-applicatif.xml' })).toBeInTheDocument()
    expect(within(dialog).queryByLabelText('Vue')).not.toBeInTheDocument()

    // Le modèle enregistré, chargé dans un élément qui n'a jamais été dans la page ; ni le
    // serveur, ni le contournement (`svgExport.ts` lit `element.editor`) n'ont servi.
    expect(traces['urban-archimate'].loaded).toEqual([{ id: 'MOD', vues: [{ id: 'V1' }, { id: 'V2' }] }])
    expect(traces['urban-archimate'].everConnected).toBe(false)
    expect(traces['urban-archimate'].inPage.every((connected) => !connected)).toBe(true)
    expect(traces['urban-archimate'].legacy).toEqual([])
    expect(exports().every((c) => c.includes('format=mermaid'))).toBe(true)
    // Ticket 1b3f33e3 : le trait des relations réglé par type, donné avant le chargement.
    expect(traces['urban-archimate'].styles).toEqual([{ flux: { motif: 'plein', couleur: '#1f6feb' } }])
    expect(traces['urban-archimate'].steps).toEqual(['styles', 'load'])
  })

  it('décision : les formats du seul composant (Ossie n’a aucun export à lui)', async () => {
    behaviour['urban-dmn'] = {
      caps: {
        standard: '1',
        component: { name: 'urban-dmn', version: '0.3.0' },
        formats: [
          format('svg', ['drd', 'Schéma des exigences de décision'], ['1.1'], { options: [MARGIN, BACKGROUND] }),
          format('png', ['drd', 'Schéma des exigences de décision'], ['1.2'], { output: 'binary', options: [MARGIN, BACKGROUND, SCALE] }),
          format('dmn', ['decision', 'Decision model (DMN with DMNDI)'], ['1.6']),
        ],
      },
    }
    const { calls } = setup('decisions', 'DMN-REMISE')
    const dialog = await screen.findByRole('dialog', { name: 'Exporter la décision « Paiement »' })
    await waitFor(() => expect(optionsOf(within(dialog).getByLabelText('Format'))).toEqual(['SVG', 'PNG', 'DMN (XML)']))
    expect(optionsOf(within(dialog).getByLabelText('Type'))).toEqual(['Schéma de la décision (DRD)'])
    expect(await within(dialog).findByRole('button', { name: 'Télécharger dmn-remise.svg' })).toBeInTheDocument()
    await userEvent.setup().selectOptions(within(dialog).getByLabelText('Format'), 'dmn')
    expect(optionsOf(within(dialog).getByLabelText('Type'))).toEqual(['Modèle de décision (fichier DMN)'])
    expect(optionsOf(within(dialog).getByLabelText('Version'))).toEqual(['DMN 1.6'])
    expect(await within(dialog).findByText('du composant : dmn 1.6')).toBeInTheDocument()
    expect(traces['urban-dmn'].loaded).toEqual([{ xml: '<definitions id="DMN"/>', options: { referencedObjects: [{ cle: 'OBJ-B', nom: 'B', type: 't' }] } }])
    expect(traces['urban-dmn'].everConnected).toBe(false)
    // Aucune route d'export d'Ossie pour les décisions.
    expect(calls.filter((c) => c.includes('/export'))).toEqual([])
  })

  it('nom du fichier : celui de l’objet, jamais celui du composant ; deux séquences sans titre ne portent pas le même nom', async () => {
    // Gael, 05/12/2026 : Ossie impose son nom. urban-sequence nomme d'après le titre du
    // diagramme : « sequence » pour toute séquence qui n'en a pas.
    behaviour['urban-sequence'] = {
      caps: SEQUENCE_CAPS,
      produce: (request) => ({ ...defaultResult(request), filename: `sequence.${EXTENSION[request.format] ?? request.format}` }),
    }
    const user = userEvent.setup()
    const first = setup('sequences', 'SEQ-PAIEMENT')
    let dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByRole('button', { name: 'Télécharger seq-paiement.mmd' })).toBeInTheDocument()
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'plantuml')
    expect(await within(dialog).findByRole('button', { name: 'Télécharger seq-paiement.puml' })).toBeInTheDocument()
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'png')
    expect(await within(dialog).findByRole('button', { name: 'Télécharger seq-paiement.png' })).toBeInTheDocument()
    first.unmount()

    setup('sequences', 'SEQ-RETOUR')
    dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByRole('button', { name: 'Télécharger seq-retour.mmd' })).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: /sequence\./ })).not.toBeInTheDocument()
  })

  it('nom du fichier d’un modèle : le slug seul quand il n’a qu’une vue ; la clé d’un processus', async () => {
    const only = { id: 'V1', label: 'Coopération' }
    behaviour['urban-archimate'] = {
      caps: {
        standard: '1',
        component: { name: 'urban-archimate', version: '0.3.0' },
        formats: [format('svg', ['view', 'Vue ArchiMate'], ['1.1'], { scope: 'view' })],
      },
      produce: (request) => ({ ...defaultResult(request), filename: 'boutique.svg', view: only, views: [only] }),
    }
    const user = userEvent.setup()
    const model = setup('modeles', 'boutique-applicatif')
    let dialog = await screen.findByRole('dialog')
    await waitFor(() => expect(optionsOf(within(dialog).getByLabelText('Format'))).toEqual(['Mermaid', 'PlantUML', 'SVG']))
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'svg')
    expect(await within(dialog).findByRole('button', { name: 'Télécharger boutique-applicatif.svg' })).toBeInTheDocument()
    expect(traces['urban-archimate'].requests).toHaveLength(1)
    model.unmount()

    behaviour['urban-bpmn'] = {
      caps: {
        standard: '1',
        component: { name: 'urban-bpmn', version: '0.2.0' },
        formats: [format('bpmn', ['process', 'Processus'], ['2.0'])],
      },
      // Sans extension dans le nom proposé : celle du format demandé.
      produce: (request) => ({ ...defaultResult(request), filename: 'Prise de commande' }),
    }
    setup('processus', 'PRC-COMMANDE')
    dialog = await screen.findByRole('dialog')
    await waitFor(() => expect(optionsOf(within(dialog).getByLabelText('Format'))).toEqual(['Mermaid', 'PlantUML', 'SVG', 'BPMN (XML)']))
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'bpmn')
    expect(await within(dialog).findByRole('button', { name: 'Télécharger prc-commande.bpmn' })).toBeInTheDocument()
    expect(traces['urban-bpmn'].requests).toHaveLength(1)
  })

  it('décision, composant d’avant le standard : aucun format, la fenêtre le dit', async () => {
    setup('decisions', 'DMN-REMISE')
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('Aucun format d’export n’est disponible pour ce diagramme.')).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: /Télécharger/ })).not.toBeInTheDocument()
    // Pas de listes vides à l'écran.
    expect(within(dialog).queryByRole('combobox')).not.toBeInTheDocument()
  })
})

// Ticket f4422779 : l'export gardé en cache après la fermeture était remontré à la
// réouverture, boutons actifs, pendant le recalcul — le fichier d'avant l'enregistrement.
describe('Fenêtre d’export : rouvrir après un enregistrement (ticket f4422779)', () => {
  /** Le serveur : l'export rend la révision enregistrée ; `hold` retient sa réponse. */
  function server() {
    const state = { revision: 1, hold: false, release: () => undefined as void, exports: [] as string[] }
    const answer = (body: unknown) => ({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string) => {
        if (path.endsWith('/export/formats')) return Promise.resolve(answer({ formats: OSSIE_FORMATS.processus }))
        if (path.includes('/export?')) {
          state.exports.push(path)
          const q = new URL(path, 'http://t').searchParams
          const body = { text: `révision ${state.revision} en ${q.get('version')}`, filename: 'prc.mmd', nodes: 3, connections: 2, skipped: {} }
          if (!state.hold) return Promise.resolve(answer(body))
          return new Promise((resolve) => {
            state.release = () => resolve(answer(body))
          })
        }
        return Promise.resolve(answer({}))
      }),
    )
    return state
  }
  const open = (client: QueryClient) =>
    render(
      <QueryClientProvider client={client}>
        <DiagramExportDialog spaceId="s1" branchId="b1" kind="processus" diagramKey="PRC-A" name="Paiement" onClose={() => undefined} />
      </QueryClientProvider>,
    )

  it('l’export d’avant n’est ni montré, ni téléchargeable, ni copiable avant le nouveau (critère 1)', async () => {
    const state = server()
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const first = open(client)
    expect(await screen.findByText('révision 1 en 11')).toBeInTheDocument()
    first.unmount()
    // Le diagramme est modifié et enregistré ; la fenêtre est rouverte avec les mêmes choix.
    state.revision = 2
    state.hold = true
    open(client)
    await waitFor(() => expect(state.exports).toHaveLength(2))
    expect(screen.queryByText('révision 1 en 11')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Télécharger/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Copier/ })).not.toBeInTheDocument()
    expect(screen.getByText('Préparation de l’export…')).toBeInTheDocument()
    state.release()
    expect(await screen.findByText('révision 2 en 11')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Télécharger prc.mmd' })).toBeInTheDocument()
  })

  it('dans une même ouverture, revenir à un choix déjà calculé le montre aussitôt (critère 2)', async () => {
    const state = server()
    open(new QueryClient({ defaultOptions: { queries: { retry: false } } }))
    expect(await screen.findByText('révision 1 en 11')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.selectOptions(screen.getByLabelText('Version'), '10')
    expect(await screen.findByText('révision 1 en 10')).toBeInTheDocument()
    // Le serveur ne répond plus : ce qui s'affiche vient du calcul fait depuis l'ouverture.
    state.hold = true
    await user.selectOptions(screen.getByLabelText('Version'), '11')
    expect(screen.getByText('révision 1 en 11')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Télécharger prc.mmd' })).toBeInTheDocument()
  })
})

// Ticket 3109d5f0 : la fenêtre « Relations … de <objet> » s'exporte comme un modèle — même
// fenêtre, même composant, mêmes formats — sur un modèle passager que le serveur construit à
// partir des seules relations cochées.
// Ticket e64d1d6b : le SVG d'une séquence par `exportSvg()` (repli, composant d'avant le
// standard) dessine aussi le trait réglé par type ; la table est donnée avant la source.
describe('SVG d’une séquence par exportSvg (repli) : style du trait des messages', () => {
  it('la table des types réglés est donnée au composant avant la source', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string) => {
        let body: unknown = {}
        if (path === `${BASE}/sequences/SEQ-PAIEMENT/contenu`) body = { key: 'SEQ-PAIEMENT', mermaid: 'sequenceDiagram\n', extend: { version: 1, items: {} } }
        else if (path === `${BASE}/types`) body = { readonly: false, types: STYLED_TYPES }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const made = await renderSequenceSvg('s1', 'b1', 'SEQ-PAIEMENT')
    expect(made.filename).toBe('seq-paiement.svg')
    expect(traces['urban-sequence'].styles).toEqual([{ flux: { motif: 'plein', couleur: '#1f6feb' } }])
    expect(traces['urban-sequence'].steps).toEqual(['styles', 'load'])
    expect(traces['urban-sequence'].legacy).toEqual(['exportSvg'])
  })
})

describe('Export du voisinage d’un objet (ticket 3109d5f0)', () => {
  const ARCHIMATE_CAPS = {
    standard: '1',
    component: { name: 'urban-archimate', version: '0.3.0' },
    formats: [
      format('svg', ['view', 'Vue ArchiMate'], ['1.1'], { scope: 'view' }),
      format('png', ['view', 'Vue ArchiMate'], ['1.2'], { scope: 'view', output: 'binary' }),
      format('archimate-exchange', ['model', 'Modèle'], ['3.1']),
      format('mermaid', ['flowchart', 'Organigramme'], ['11', '10'], { scope: 'view' }),
    ],
  }
  const NEIGHBOURHOOD = { objet: 'application/CAISSE', relations: ['flux/R1', 'flux/R4'], nom: 'Relations « Flux » de Caisse' }

  function open() {
    const posted: { path: string; body: unknown }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        let body: unknown = {}
        if (path.endsWith('/modeles/export/formats')) body = { formats: OSSIE_FORMATS.modeles }
        else if (path.endsWith('/voisinage/hydrate')) body = { id: 'MOD-VOISINAGE', vues: [{ id: 'VUE-VOISINAGE' }] }
        else if (path.endsWith('/cartographie/types')) body = { readonly: false, types: STYLED_TYPES }
        else if (path.endsWith('/voisinage/export')) {
          const sent = JSON.parse(String(init?.body)) as { format: string; relations: string[] }
          body = { text: `du serveur : ${sent.format} ${sent.relations.join(',')}`, filename: 'caisse-relations.mmd', nodes: 3, connections: 2, skipped: {} }
        }
        if (init?.method === 'POST') posted.push({ path, body: JSON.parse(String(init.body)) })
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <NeighbourhoodExportDialog spaceId="s1" branchId="b1" neighbourhood={NEIGHBOURHOOD} centerKey="CAISSE" onClose={vi.fn()} />
      </QueryClientProvider>,
    )
    return posted
  }

  it('les formats d’un modèle ; Mermaid par Ossie sur les relations cochées ; le composant reçoit le voisinage', async () => {
    behaviour['urban-archimate'] = { caps: ARCHIMATE_CAPS }
    const posted = open()
    const dialog = await screen.findByRole('dialog', { name: 'Exporter : Relations « Flux » de Caisse' })
    // Les mêmes choix que l'export d'un modèle ArchiMate (voir le test « modèle » plus haut).
    await waitFor(() =>
      expect(optionsOf(within(dialog).getByLabelText('Format'))).toEqual(['Mermaid', 'PlantUML', 'SVG', 'PNG', 'Échange ArchiMate (Open Group)']),
    )
    // Mermaid : par le serveur, comme pour un modèle, sur les seules relations cochées.
    expect(await within(dialog).findByText('du serveur : mermaid flux/R1,flux/R4')).toBeInTheDocument()
    expect(posted.find((p) => p.path.endsWith('/voisinage/export'))?.body).toEqual({
      ...NEIGHBOURHOOD,
      format: 'mermaid',
      genre: 'flowchart',
      version: '11',
    })
    // Un format du composant : le voisinage hydraté par le serveur, chargé une fois.
    const user = userEvent.setup()
    await user.selectOptions(within(dialog).getByLabelText('Format'), 'archimate-exchange')
    expect(await within(dialog).findByRole('button', { name: /Télécharger caisse-relations\./ })).toBeInTheDocument()
    expect(traces['urban-archimate'].loaded).toEqual([{ id: 'MOD-VOISINAGE', vues: [{ id: 'VUE-VOISINAGE' }] }])
    expect(posted.filter((p) => p.path.endsWith('/voisinage/hydrate')).map((p) => p.body)).toEqual([NEIGHBOURHOOD])
    // Ticket 1b3f33e3 : le voisinage aussi, avec le trait réglé par type.
    expect(traces['urban-archimate'].styles).toEqual([{ flux: { motif: 'plein', couleur: '#1f6feb' } }])
    expect(traces['urban-archimate'].steps).toEqual(['styles', 'load'])
  })
})
