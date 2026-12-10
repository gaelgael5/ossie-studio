import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../apiClient'
import type { CartoSequenceContent } from '../apiClient'
import { documentDrawing } from './snapshotSources'

// Le dessin d'une séquence (ticket f67dbc4b) ou d'un processus BPMN (ticket 59ac0d8d) pour un
// cliché : le composant est chargé en lecture seule avec la vue imposée (publiée pour prendre,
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

afterEach(() => {
  vi.restoreAllMocks()
  loaded.length = 0
  bpmnLoaded.length = 0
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
