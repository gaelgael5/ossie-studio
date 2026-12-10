import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../apiClient'
import type { CartoSequenceContent } from '../apiClient'
import { documentDrawing } from './snapshotSources'

// Le dessin d'une séquence (ticket f67dbc4b), d'un processus BPMN (ticket 59ac0d8d) ou du graphe
// d'une décision DMN (ticket acbc47fe) pour un cliché : le composant est chargé en lecture seule avec la vue imposée (publiée pour prendre,
// brouillon pour recalculer) et rend son SVG par le standard d'export.

const TAG = 'x-sequence-cliche'
const loaded: { readonly: boolean; source: unknown; requests: unknown[] }[] = []

vi.mock('../cartographie/urbanSequence', () => ({
  SEQUENCE_TAG: 'x-sequence-cliche',
  loadUrbanSequence: async () => {
    if (customElements.get(TAG)) return
    customElements.define(
      TAG,
      class extends HTMLElement {
        state = { readonly: false, source: null as unknown, requests: [] as unknown[] }
        set readonly(value: boolean) {
          this.state.readonly = value
        }
        setSource(source: unknown) {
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

afterEach(() => {
  vi.restoreAllMocks()
  loaded.length = 0
  bpmnLoaded.length = 0
  dmnLoaded.length = 0
  dmnError = undefined
  dmnReferences = []
  dmnNoShape = new Set()
})

const CONTENT = { key: 'SEQ-A', mermaid: 'sequenceDiagram\n  A->>B: m\n', extend: { version: 1, items: {} } }

describe('documentDrawing — séquences', () => {
  it.each(['published', 'merged'] as const)('lit la vue %s et charge le composant en lecture seule', async (source) => {
    const read = vi
      .spyOn(api, 'cartoSequenceContent')
      .mockResolvedValue(CONTENT as unknown as CartoSequenceContent)
    const drawing = await documentDrawing('sequences', { spaceId: 's1', branchId: 'b1', key: 'SEQ-A' }, source)()
    expect(read).toHaveBeenCalledWith('s1', 'b1', 'SEQ-A', source)
    expect(drawing.svg).toContain('<svg')
    expect(drawing.views).toEqual([])
    expect(loaded).toHaveLength(1)
    expect(loaded[0].readonly).toBe(true)
    expect(loaded[0].source).toEqual({ mermaid: CONTENT.mermaid, extend: CONTENT.extend })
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
