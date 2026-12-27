import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../apiClient'
import type { CartoSequenceContent, DomainDiagram } from '../apiClient'
import { classDiagramKey, classDiagramTarget, documentDrawing } from './snapshotSources'

// Le dessin d'une séquence (ticket f67dbc4b), d'un processus BPMN (ticket 59ac0d8d) ou du graphe
// d'une décision DMN (ticket acbc47fe) pour un cliché : le composant est chargé en lecture seule avec la vue imposée (publiée pour prendre,
// brouillon pour recalculer) et rend son SVG par le standard d'export.

const TAG = 'x-sequence-cliche'
const loaded: {
  readonly: boolean
  source: unknown
  requests: unknown[]
  steps: string[]
  styles: unknown[]
  icons: unknown
  participantGap: unknown
}[] = []

// Le vrai module, sauf le chargement du composant : `applySequenceDrawing` (epic 35d47731)
// pose les icônes et l'écart sur l'élément simulé.
vi.mock('../cartographie/urbanSequence', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../cartographie/urbanSequence')>()),
  SEQUENCE_TAG: 'x-sequence-cliche',
  loadUrbanSequence: async () => {
    if (customElements.get(TAG)) return
    customElements.define(
      TAG,
      class extends HTMLElement {
        state = {
          readonly: false,
          source: null as unknown,
          requests: [] as unknown[],
          steps: [] as string[],
          styles: [] as unknown[],
          icons: undefined as unknown,
          participantGap: undefined as unknown,
        }
        set readonly(value: boolean) {
          this.state.readonly = value
        }
        // urban-sequence 2.2.4 : catalogue d'icônes et écart entre participants.
        set icons(value: unknown) {
          this.state.steps.push('icons')
          this.state.icons = value
        }
        set participantGap(value: unknown) {
          this.state.steps.push('gap')
          this.state.participantGap = value
        }
        // urban-sequence 2.1.0 (ticket e64d1d6b).
        setReferenceStyles(styles: unknown) {
          this.state.steps.push('styles')
          this.state.styles.push(styles)
        }
        setSource(source: unknown) {
          this.state.steps.push('source')
          this.state.source = source
          loaded.push(this.state)
        }
        async getExportCapabilities() {
          return { standard: '1', formats: [] }
        }
        async exportDiagram(request: unknown) {
          this.state.requests.push(request)
          return { content: '<svg xmlns="http://www.w3.org/2000/svg"/>', mediaType: 'image/svg+xml', filename: 'x.svg' }
        }
      },
    )
  },
}))

const BPMN = 'x-bpmn-cliche'
const bpmnLoaded: { readOnly: boolean; xml: string; options: unknown; requests: unknown[] }[] = []

vi.mock('../cartographie/urbanBpmn', () => ({
  BPMN_TAG: 'x-bpmn-cliche',
  loadUrbanBpmn: async () => {
    if (customElements.get(BPMN)) return
    customElements.define(
      BPMN,
      class extends HTMLElement {
        state = { readOnly: false, xml: '', options: null as unknown, requests: [] as unknown[] }
        set readOnly(value: boolean) {
          this.state.readOnly = value
        }
        async loadXml(xml: string, options: unknown) {
          this.state.xml = xml
          this.state.options = options
          bpmnLoaded.push(this.state)
          return { warnings: [] }
        }
        async getExportCapabilities() {
          return { standard: '1', formats: [] }
        }
        async exportDiagram(request: unknown) {
          this.state.requests.push(request)
          return { content: '<svg xmlns="http://www.w3.org/2000/svg"/>', mediaType: 'image/svg+xml', filename: 'x.svg' }
        }
      },
    )
  },
}))

const DMN = 'x-dmn-cliche'
interface DmnStyled {
  elementId: string
  style: unknown
  /** Le nombre d'exports déjà demandés quand le style est posé. */
  exported: number
}
const dmnLoaded: { readOnly: boolean; xml: string; options: unknown; requests: unknown[]; styled: DmnStyled[] }[] = []
let dmnError: string | undefined
let dmnReferences: { elementId: string; cle: string; type?: string; nom: string }[] = []
/** Les éléments rattachés sans forme dessinée : le composant refuse de les styler. */
let dmnNoShape = new Set<string>()

vi.mock('../cartographie/urbanDmn', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../cartographie/urbanDmn')>()),
  DMN_TAG: 'x-dmn-cliche',
  loadUrbanDmn: async () => {
    if (customElements.get(DMN)) return
    customElements.define(
      DMN,
      class extends HTMLElement {
        state = { readOnly: false, xml: '', options: null as unknown, requests: [] as unknown[], styled: [] as DmnStyled[] }
        set readOnly(value: boolean) {
          this.state.readOnly = value
        }
        get lastError() {
          return dmnError
        }
        setXml(xml: string, options: unknown) {
          this.state.xml = xml
          this.state.options = options
          dmnLoaded.push(this.state)
        }
        references() {
          return dmnReferences
        }
        setNodeStyle(elementId: string, style: unknown) {
          if (dmnNoShape.has(elementId)) throw new Error('element_sans_forme')
          this.state.styled.push({ elementId, style, exported: this.state.requests.length })
        }
        async getExportCapabilities() {
          return { standard: '1', formats: [] }
        }
        async exportDiagram(request: unknown) {
          this.state.requests.push(request)
          return { content: '<svg xmlns="http://www.w3.org/2000/svg"/>', mediaType: 'image/svg+xml', filename: 'x.svg' }
        }
      },
    )
  },
}))

const CLASS = 'x-class-cliche'
interface ClassState {
  readonly: boolean
  structure: string
  toolbox: string
  /** Les réglages dans l'ordre où ils sont posés. */
  setUp: string[]
  source: unknown
  resolver: ((reference: unknown) => Promise<unknown>) | null
  resolved: unknown[]
  requests: unknown[]
  /** Le nombre de boîtes résolues quand l'export est demandé. */
  resolvedAtExport: number[]
}
const classLoaded: ClassState[] = []

vi.mock('../urbanClass', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../urbanClass')>()),
  CLASS_TAG: 'x-class-cliche',
  loadUrbanClass: async () => {
    if (customElements.get(CLASS)) return
    customElements.define(
      CLASS,
      class extends HTMLElement {
        state: ClassState = {
          readonly: false,
          structure: 'component',
          toolbox: 'default',
          setUp: [],
          source: null,
          resolver: null,
          resolved: [],
          requests: [],
          resolvedAtExport: [],
        }
        set readonly(value: boolean) {
          this.state.readonly = value
          this.state.setUp.push('readonly')
        }
        set structure(value: string) {
          this.state.structure = value
          this.state.setUp.push('structure')
        }
        set toolbox(value: string) {
          this.state.toolbox = value
          this.state.setUp.push('toolbox')
        }
        set schemaResolver(value: (reference: unknown) => Promise<unknown>) {
          this.state.resolver = value
        }
        setSource(source: { mermaid: string; extend?: { items: Record<string, { contenu?: string; reference?: unknown }> } }) {
          this.state.source = source
          classLoaded.push(this.state)
          // Comme le composant : les boîtes « par référence » se résolvent après coup, puis
          // `urban-class-resolved` dit lesquelles ont échoué.
          const pending = Object.entries(source.extend?.items ?? {}).filter(([, entry]) => entry.contenu === 'reference')
          if (pending.length === 0) return
          void (async () => {
            const failed: string[] = []
            for (const [id, entry] of pending) {
              try {
                this.state.resolved.push(await this.state.resolver?.(entry.reference))
              } catch (error) {
                failed.push(id)
                this.dispatchEvent(new CustomEvent('urban-class-error', { detail: { code: 'REFERENCE_UNRESOLVED', message: String(error), id } }))
              }
            }
            this.dispatchEvent(new CustomEvent('urban-class-resolved', { detail: { failed } }))
          })()
        }
        async getExportCapabilities() {
          return { standard: '1', formats: [] }
        }
        async exportDiagram(request: unknown) {
          this.state.requests.push(request)
          this.state.resolvedAtExport.push(this.state.resolved.length)
          return { content: '<svg xmlns="http://www.w3.org/2000/svg"/>', mediaType: 'image/svg+xml', filename: 'x.svg' }
        }
      },
    )
  },
}))

// Ticket 1b3f33e3 : un modèle ArchiMate exposé, dessiné avec le style du trait par type.
const ARCHIMATE = 'x-archimate-cliche'
// Clés de racine que le faux composant accepte (les autres sont refusées, contrat fermé).
const ARCHIMATE_ROOT_KEYS = new Set(['id', 'nom', 'vues', 'documents', 'relations'])
const archimateLoaded: { readOnly: boolean; steps: string[]; styles: unknown[]; model: unknown; requests: unknown[] }[] = []

vi.mock('../cartographie/urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../cartographie/urbanArchimate')>()),
  ARCHIMATE_TAG: 'x-archimate-cliche',
  loadUrbanArchimate: async () => {
    if (customElements.get(ARCHIMATE)) return
    customElements.define(
      ARCHIMATE,
      class extends HTMLElement {
        state = { readOnly: false, steps: [] as string[], styles: [] as unknown[], model: null as unknown, requests: [] as unknown[] }
        set readOnly(value: boolean) {
          this.state.readOnly = value
        }
        setRelationStyles(styles: unknown) {
          this.state.steps.push('styles')
          this.state.styles.push(styles)
        }
        async loadModel(model: unknown) {
          this.state.steps.push('load')
          this.state.model = model
          archimateLoaded.push(this.state)
          // Comme le vrai composant, dont le contrat ferme la racine : une clé qu'il ne
          // connaît pas (`disparus`, ou toute autre) fait refuser le modèle.
          const unknown = Object.keys(model as object).filter((k) => !ARCHIMATE_ROOT_KEYS.has(k))
          if (unknown.length > 0) throw new Error(`clé inconnue : ${unknown.join(', ')}`)
          return { warnings: [] }
        }
        async getExportCapabilities() {
          return { standard: '1', formats: [] }
        }
        async exportDiagram(request: unknown) {
          this.state.requests.push(request)
          return { content: '<svg xmlns="http://www.w3.org/2000/svg"/>', mediaType: 'image/svg+xml', filename: 'x.svg' }
        }
      },
    )
  },
}))

afterEach(() => {
  vi.restoreAllMocks()
  archimateLoaded.length = 0
  classLoaded.length = 0
  loaded.length = 0
  bpmnLoaded.length = 0
  dmnLoaded.length = 0
  dmnError = undefined
  dmnReferences = []
  dmnNoShape = new Set()
})

const SERVEUR = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="24" height="24"/></svg>'
const CONTENT = {
  key: 'SEQ-A',
  mermaid: 'sequenceDiagram\n  A->>B: m\n',
  extend: { version: 1, participant_gap: 80, items: { A: { icon: 'serveur' } } },
  icons: { serveur: SERVEUR },
  participant_gap: { value: 80, source: 'sequence', own: 80, space: null, default: 42, max: 400 },
}

describe('documentDrawing — modèles ArchiMate (ticket 1b3f33e3)', () => {
  it.each(['published', 'merged'] as const)(
    'lit le modèle et les styles des types dans la vue %s, et donne la table avant le chargement',
    async (source) => {
      const model = { id: 'MOD-LIB', vues: [{ id: 'V1' }] }
      const hydrate = vi.spyOn(api, 'getCartoModelHydrated').mockResolvedValue(model)
      const types = vi.spyOn(api, 'listCartoTypes').mockResolvedValue({
        readonly: false,
        types: [
          { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', style: null, path: 'a', properties: 0, objects: 1, state: null },
          { slug: 'flux', title: 'Flux', archimate: 'Flow', style: { motif: 'plein' }, path: 'f', properties: 0, objects: 1, state: null },
        ],
      })
      const drawing = await documentDrawing('modeles', { spaceId: 's1', branchId: 'b1', key: 'librairie' }, source)()
      expect(hydrate).toHaveBeenCalledWith('s1', 'b1', 'librairie', source)
      // Les styles de la même version que le modèle : un réglage pas publié n'atteint pas le cliché.
      expect(types).toHaveBeenCalledWith('s1', 'b1', source)
      expect(drawing.svg).toContain('<svg')
      expect(archimateLoaded).toHaveLength(1)
      expect(archimateLoaded[0]).toMatchObject({ readOnly: true, model, styles: [{ flux: { motif: 'plein' } }], steps: ['styles', 'load'] })
    },
  )
})

describe('documentDrawing — modèle qui cite un objet disparu (ticket D12)', () => {
  const caisse = { cle: 'APP-CAISSE', type: 'application', relation: false, dessine: true }
  const lien = { cle: 'APP-CAISSE--sert--APP-STOCK', type: 'sert', relation: true, dessine: false }
  const stock = { cle: 'APP-STOCK', type: 'application', relation: false, dessine: true }

  it.each([
    ['un objet disparu', [caisse]],
    ['une relation disparue qu’aucune vue ne dessine', [lien]],
    ['plusieurs disparus', [caisse, stock, lien]],
  ])('dessine le modèle avec %s, sans `disparus` ni marque « ⚠ Disparu »', async (_cas, disparus) => {
    const documents = disparus.map((d) => ({ data: { cle: d.cle, type: d.type, nom: d.cle } }))
    vi.spyOn(api, 'getCartoModelHydrated').mockResolvedValue({ id: 'MOD-BOUTIQUE', documents, disparus })
    vi.spyOn(api, 'listCartoTypes').mockResolvedValue({ readonly: false, types: [] })
    const drawing = await documentDrawing('modeles', { spaceId: 's1', branchId: 'b1', key: 'boutique' }, 'merged')()
    expect(drawing.svg).toContain('<svg')
    expect(archimateLoaded).toHaveLength(1)
    const model = archimateLoaded[0].model as Record<string, unknown>
    expect(model).not.toHaveProperty('disparus')
    // La boîte de remplacement garde sa clé pour nom : aucune marque pour un lecteur extérieur.
    expect(model.documents).toEqual(documents)
    expect(JSON.stringify(model)).not.toContain('⚠')
  })

  it('sans disparu, le modèle est donné tel quel', async () => {
    const model = { id: 'MOD-BOUTIQUE', documents: [{ data: { cle: 'APP-STOCK', nom: 'Stock' } }] }
    vi.spyOn(api, 'getCartoModelHydrated').mockResolvedValue(model)
    vi.spyOn(api, 'listCartoTypes').mockResolvedValue({ readonly: false, types: [] })
    await documentDrawing('modeles', { spaceId: 's1', branchId: 'b1', key: 'boutique' }, 'merged')()
    expect(archimateLoaded[0].model).toBe(model)
  })

  it('un modèle refusé pour une autre raison fait toujours échouer le dessin', async () => {
    vi.spyOn(api, 'getCartoModelHydrated').mockResolvedValue({ id: 'MOD-BOUTIQUE', inconnue: 1, disparus: [caisse] })
    vi.spyOn(api, 'listCartoTypes').mockResolvedValue({ readonly: false, types: [] })
    const draw = documentDrawing('modeles', { spaceId: 's1', branchId: 'b1', key: 'boutique' }, 'merged')
    await expect(draw()).rejects.toThrow()
    expect(archimateLoaded[0].model).toEqual({ id: 'MOD-BOUTIQUE', inconnue: 1 })
  })
})

describe('documentDrawing — séquences', () => {
  it.each(['published', 'merged'] as const)('lit la vue %s et charge le composant en lecture seule', async (source) => {
    const read = vi
      .spyOn(api, 'cartoSequenceContent')
      .mockResolvedValue(CONTENT as unknown as CartoSequenceContent)
    const types = vi.spyOn(api, 'listCartoTypes').mockResolvedValue({
      readonly: false,
      types: [{ slug: 'flux', title: 'Flux', archimate: 'Flow', style: { motif: 'plein', couleur: '#c0392b' }, path: 'f', properties: 0, objects: 1, state: null }],
    })
    const drawing = await documentDrawing('sequences', { spaceId: 's1', branchId: 'b1', key: 'SEQ-A' }, source)()
    expect(read).toHaveBeenCalledWith('s1', 'b1', 'SEQ-A', source)
    // Ticket e64d1d6b : le style du trait des messages par type, de la même version, avant la source.
    expect(types).toHaveBeenCalledWith('s1', 'b1', source)
    expect(drawing.svg).toContain('<svg')
    expect(drawing.views).toEqual([])
    expect(loaded).toHaveLength(1)
    expect(loaded[0].readonly).toBe(true)
    expect(loaded[0].source).toEqual({ mermaid: CONTENT.mermaid, extend: CONTENT.extend })
    expect(loaded[0].styles).toEqual([{ flux: { motif: 'plein', couleur: '#c0392b' } }])
    // Les icônes et l'écart de la même version, avant la source (epic 35d47731).
    expect(loaded[0].icons).toEqual({ serveur: SERVEUR })
    expect(loaded[0].participantGap).toBe(80)
    expect(loaded[0].steps).toEqual(['styles', 'icons', 'gap', 'source'])
    // Une seule vue : aucune n'est demandée au composant.
    expect(loaded[0].requests).toEqual([{ format: 'svg' }])
  })
})

describe('documentDrawing — processus BPMN', () => {
  it.each(['published', 'merged'] as const)('lit la vue %s, avec les objets référencés, en lecture seule', async (source) => {
    const references = [{ cle: 'ROL-A', nom: 'Rôle A', type: 'role' }]
    const read = vi
      .spyOn(api, 'getCartoProcessContent')
      .mockResolvedValue({ key: 'PRC-A', content: '<definitions/>', references })
    const drawing = await documentDrawing('processus', { spaceId: 's1', branchId: 'b1', key: 'PRC-A' }, source)()
    expect(read).toHaveBeenCalledWith('s1', 'b1', 'PRC-A', source)
    expect(drawing.svg).toContain('<svg')
    expect(bpmnLoaded).toHaveLength(1)
    expect(bpmnLoaded[0]).toMatchObject({ readOnly: true, xml: '<definitions/>', options: { references } })
    expect(bpmnLoaded[0].requests).toEqual([{ format: 'svg' }])
  })
})

describe('documentDrawing — décisions DMN', () => {
  const references = [{ cle: 'DEC-A', nom: 'Décision A', type: 'decision' }]

  it.each(['published', 'merged'] as const)('lit la vue %s et rend le graphe des décisions, en lecture seule', async (source) => {
    const read = vi
      .spyOn(api, 'getCartoDecisionContent')
      .mockResolvedValue({ key: 'DMN-A', content: '<definitions/>', references })
    const drawing = await documentDrawing('decisions', { spaceId: 's1', branchId: 'b1', key: 'DMN-A' }, source)()
    expect(read).toHaveBeenCalledWith('s1', 'b1', 'DMN-A', source)
    expect(drawing.svg).toContain('<svg')
    expect(dmnLoaded).toHaveLength(1)
    expect(dmnLoaded[0]).toMatchObject({ readOnly: true, xml: '<definitions/>', options: { referencedObjects: references } })
    // Le premier genre de l'export SVG : le graphe (DRD).
    expect(dmnLoaded[0].requests).toEqual([{ format: 'svg' }])
  })

  // Ticket a4e837bb : l'image montre ce que montre l'écran. Les couleurs réglées par type
  // voyagent dans le fichier (DMNDI) et l'export les dessine déjà ; le motif de trait, non
  // enregistré, est réappliqué comme à l'écran, avant l'export. Jamais de couleur posée ici :
  // le composant les refuse en lecture seule, et l'image ne doit pas différer de l'écran.
  it('reprend le motif de trait réglé par type, comme l’écran, avant l’export', async () => {
    dmnReferences = [
      { elementId: 'n1', cle: 'ROL-A', type: 'role', nom: 'Rôle A' },
      { elementId: 'n2', cle: 'PRI-B', type: 'principe', nom: 'Principe B' },
      { elementId: 'n3', cle: 'OBJ-C', type: 'objet', nom: 'Objet C' },
      { elementId: 'n4', cle: 'ROL-D', type: 'role', nom: 'Rôle sans forme' },
      { elementId: 'n5', cle: 'XYZ-E', nom: 'Sans type' },
    ]
    dmnNoShape = new Set(['n4'])
    vi.spyOn(api, 'getCartoDecisionContent').mockResolvedValue({
      key: 'DMN-A',
      content: '<definitions/>',
      references,
      styles: {
        role: { fond: '#ffeecc', trait: '#aa5500', motif: 'dashed' },
        principe: { motif: 'dotted' },
        objet: { fond: '#ddeeff', police: '#112233' },
      },
    })
    const drawing = await documentDrawing('decisions', { spaceId: 's1', branchId: 'b1', key: 'DMN-A' }, 'merged')()
    expect(drawing.svg).toContain('<svg')
    expect(dmnLoaded[0].styled).toEqual([
      { elementId: 'n1', style: { traitStyle: 'dashed' }, exported: 0 },
      { elementId: 'n2', style: { traitStyle: 'dotted' }, exported: 0 },
    ])
    expect(dmnLoaded[0].requests).toEqual([{ format: 'svg' }])
  })

  it('un DMN que le composant refuse : pas d’image', async () => {
    vi.spyOn(api, 'getCartoDecisionContent').mockResolvedValue({ key: 'DMN-B', content: '<x/>', references: [] })
    dmnError = 'xml_illisible'
    await expect(documentDrawing('decisions', { spaceId: 's1', branchId: 'b1', key: 'DMN-B' }, 'published')()).rejects.toThrow()
  })
})

// Ticket 91a40b5e : un diagramme de datasets s'expose comme les autres diagrammes. Sa clé dit
// lequel (domaine, dataset et voisins, diagramme ajouté) ; le dessin vient de la vue imposée,
// les boîtes « par référence » sont résolues dans la même vue avant l'export.
describe('documentDrawing — diagrammes de datasets', () => {
  const DIAGRAM: DomainDiagram = {
    mermaid: 'erDiagram\n  A ||--o{ B : ref\n',
    extend: {
      version: 1,
      items: {
        A: { position: { x: 0, y: 0 }, contenu: 'reference', reference: { cle: 'dom/a', type: 'dataset' } },
        B: { position: { x: 200, y: 0 }, contenu: 'reference', reference: { cle: 'autre/b', type: 'dataset' } },
      },
    },
    entities: [],
    relations: [],
    skipped: [],
    revision: 'r1',
  }
  const EMPTY: DomainDiagram = { ...DIAGRAM, extend: { version: 1, items: {} } }

  it.each([
    [{ kind: 'domain', domain: 'dom' }, 'dom'],
    [{ kind: 'dataset', domain: 'dom', dataset: 'a' }, 'dom/a'],
    [{ kind: 'added', domain: 'dom', slug: 'vue-1' }, 'dom:vue-1'],
  ] as const)('la clé %j est %s, et se relit', (target, key) => {
    expect(classDiagramKey(target)).toBe(key)
    expect(classDiagramTarget(key)).toEqual(target)
  })

  it.each(['published', 'merged'] as const)('lit la vue %s, résout les boîtes par référence dans cette vue, puis exporte', async (source) => {
    const read = vi.spyOn(api, 'getDomainDiagram').mockResolvedValue(DIAGRAM)
    const schema = vi.spyOn(api, 'getDomainDiagramSchema').mockImplementation(async (_s, _b, _d, key) => ({ title: key.split('/')[1] }))
    const drawing = await documentDrawing('classes', { spaceId: 's1', branchId: 'b1', key: 'dom' }, source)()
    expect(read).toHaveBeenCalledWith('s1', 'b1', 'dom', source)
    expect(schema).toHaveBeenCalledWith('s1', 'b1', 'dom', 'dom/a', source)
    expect(schema).toHaveBeenCalledWith('s1', 'b1', 'autre', 'autre/b', source)
    expect(drawing.svg).toContain('<svg')
    expect(drawing.views).toEqual([])
    const state = classLoaded[0]
    expect(state).toMatchObject({ readonly: true, structure: 'host', toolbox: 'none' })
    // La structure à l'hôte avant la lecture seule, comme à l'écran.
    expect(state.setUp).toEqual(['structure', 'toolbox', 'readonly'])
    expect(state.source).toEqual({ mermaid: DIAGRAM.mermaid, extend: DIAGRAM.extend })
    // Un dataset d'un autre domaine porte le nom de son domaine, comme à l'écran.
    expect(state.resolved).toEqual([{ title: 'a' }, { title: 'autre / b' }])
    // L'export attend que les deux boîtes aient leur contenu.
    expect(state.resolvedAtExport).toEqual([2])
    expect(state.requests).toEqual([{ format: 'svg' }])
  })

  it('un dataset et ses voisins, un diagramme ajouté : chacun lu par sa route', async () => {
    const dataset = vi.spyOn(api, 'getDatasetDiagram').mockResolvedValue(EMPTY)
    await documentDrawing('classes', { spaceId: 's1', branchId: 'b1', key: 'dom/a' }, 'published')()
    expect(dataset).toHaveBeenCalledWith('s1', 'b1', 'dom', 'a', 'published')
    const added = vi
      .spyOn(api, 'getClassDiagram')
      .mockResolvedValue({ diagram: EMPTY } as unknown as Awaited<ReturnType<typeof api.getClassDiagram>>)
    await documentDrawing('classes', { spaceId: 's1', branchId: 'b1', key: 'dom:vue-1' }, 'merged')()
    expect(added).toHaveBeenCalledWith('s1', 'b1', 'dom', 'vue-1', 'merged')
  })

  it('une boîte dont le contenu ne se résout pas : pas d’image incomplète', async () => {
    vi.spyOn(api, 'getDomainDiagram').mockResolvedValue(DIAGRAM)
    vi.spyOn(api, 'getDomainDiagramSchema').mockRejectedValue(new Error('dataset_introuvable'))
    await expect(documentDrawing('classes', { spaceId: 's1', branchId: 'b1', key: 'dom' }, 'published')()).rejects.toThrow()
    expect(classLoaded[0].requests).toEqual([])
  })
})
