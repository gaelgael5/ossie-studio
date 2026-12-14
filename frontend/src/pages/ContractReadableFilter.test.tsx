import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { RawContractDetail, RawContractObject, RawContractOperation } from '../apiClient'
import { locateMatch } from './ContractPropertyFilter'
import { ContractReadableView } from './RawContractPage'

// La saisie du filtre « clique » l'objet trouvé dans la chaîne, ouvre son bloc du bas et
// ne garde à droite que les propriétés qui répondent (Gael, 04/12/2026).

const ref = (name: string) => ({ kind: 'ref', name, file: '' }) as RawContractObject['shape']

function obj(name: string, props: [string, RawContractObject['shape'] | null][]): RawContractObject {
  return {
    name, file: '', description: '', shape: { kind: 'object' } as RawContractObject['shape'], extends: [],
    properties: props.map(([n, schema]) => ({ name: n, required: false, description: '', schema: schema ?? ({ kind: 'type', type: 'string' } as RawContractObject['shape']) })),
  }
}

function op(path: string, body: string | null, response: string | null): RawContractOperation {
  return {
    method: 'POST', path, summary: '', description: '', operation_id: '', tags: [], deprecated: false, parameters: [],
    body: body ? { required: true, description: '', schema: ref(body) } : null,
    responses: [{ code: '200', description: '', schema: response ? ref(response) : null }],
  }
}

const VIEW: NonNullable<RawContractDetail['readable']> = {
  openapi: '3.0.3', title: 'API', version: '0.1', description: '', servers: [],
  operations: [op('/anomaly', 'AnomalyEvent', 'ApiResponse'), op('/expedition', 'ExpeditionEvent', null)],
  objects: [{ name: 'AnomalyEvent', file: '' }, { name: 'Parcel', file: '' }, { name: 'ApiResponse', file: '' }, { name: 'ExpeditionEvent', file: '' }],
  schemas: {
    AnomalyEvent: obj('AnomalyEvent', [['uniqueId', null], ['parcel', ref('Parcel')], ['status', null]]),
    Parcel: obj('Parcel', [['parcelNumber', null], ['clientCarrier', null]]),
    ApiResponse: obj('ApiResponse', []),
    ExpeditionEvent: obj('ExpeditionEvent', [['collectPoint', null]]),
  },
}

describe('locateMatch', () => {
  const graphs: Record<number, string[][]> = { 0: [['A'], ['A', 'B']], 1: [['C'], ['C'], ['C', 'D']] }
  const at = (i: number, d: number) => new Set(graphs[i]?.[Math.min(d, (graphs[i]?.length ?? 1) - 1)] ?? [])
  const m = (object: string) => ({ object, property: 'p', description: '' })

  it('action ouverte d’abord, à la plus petite profondeur ; puis une autre action ; puis hors graphe', () => {
    expect(locateMatch([m('B')], 0, 2, at)).toEqual({ object: 'B', opIndex: 0, depth: 1 })
    expect(locateMatch([m('D'), m('A')], 0, 2, at)).toEqual({ object: 'A', opIndex: 0, depth: 0 })
    expect(locateMatch([m('D')], 0, 2, at)).toEqual({ object: 'D', opIndex: 1, depth: 2 })
    expect(locateMatch([m('Z')], 0, 2, at)).toEqual({ object: 'Z', opIndex: null, depth: 0 })
    expect(locateMatch([], 0, 2, at)).toBeNull()
  })
})

describe('Filtre dans la lecture facile', () => {
  it('saisie : l’objet est sélectionné, son bloc du bas ouvert, les propriétés filtrées', async () => {
    render(<ContractReadableView view={VIEW} onOpenObject={vi.fn()} />)
    await userEvent.type(screen.getByLabelText('Filtrer les propriétés'), 'parcelnum')
    const panel = screen.getByRole('complementary', { name: /propriétés/i })
    expect(within(panel).getByRole('heading', { name: 'Parcel' })).toBeInTheDocument()
    expect(within(panel).getByText('parcelNumber')).toBeInTheDocument()
    expect(within(panel).queryByText('clientCarrier')).not.toBeInTheDocument()
    expect(within(panel).getByText('1 autre propriété masquée par le filtre.')).toBeInTheDocument()
    // Le bloc « modèle » de l'objet (la partie du bas) est ouvert.
    expect(screen.getAllByText('Modèle : Parcel').length).toBeGreaterThan(0)
  })

  it('objet d’une autre action : l’action s’ouvre', async () => {
    render(<ContractReadableView view={VIEW} onOpenObject={vi.fn()} />)
    await userEvent.type(screen.getByLabelText('Filtrer les propriétés'), 'collect')
    expect(screen.getByRole('button', { name: /\/expedition/, pressed: true })).toBeInTheDocument()
    const panel = screen.getByRole('complementary', { name: /propriétés/i })
    expect(within(panel).getByRole('heading', { name: 'ExpeditionEvent' })).toBeInTheDocument()
  })
})
