import { describe, expect, it } from 'vitest'
import type { CartoSequenceFlowTool } from '../apiClient'
import { flowsBetween } from './SequenceInspector'

// Une flèche entre deux participants reliés à des objets de la cartographie : seules les
// relations qui relient ces deux objets sont proposées (demande de Gael, 03/12/2026).

const flow = (key: string, source: string, target: string): CartoSequenceFlowTool => ({
  ref: `flux/${key}`, key, type: 'flux', name: key, source, target, source_name: source, target_name: target,
})
const FLUX = [
  flow('REL-AB', 'application/APP-A', 'application/APP-B'),
  flow('REL-BA', 'application/APP-B', 'application/APP-A'),
  flow('REL-AC', 'application/APP-A', 'application/APP-C'),
  flow('REL-CLE', 'APP-A', 'APP-B'),
]

describe('relations proposées pour un message', () => {
  it('entre deux objets : celles qui les relient, dans les deux sens (clé seule comprise)', () => {
    expect(flowsBetween(FLUX, 'application/APP-A', 'application/APP-B').map((f) => f.key)).toEqual(['REL-AB', 'REL-BA', 'REL-CLE'])
  })

  it('un participant sans objet : toutes les relations', () => {
    expect(flowsBetween(FLUX, 'application/APP-A', undefined)).toHaveLength(4)
  })

  it('aucune relation entre les deux objets : liste vide', () => {
    expect(flowsBetween(FLUX, 'application/APP-B', 'application/APP-C')).toEqual([])
  })
})
