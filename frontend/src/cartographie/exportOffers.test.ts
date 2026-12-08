import { describe, expect, it } from 'vitest'
import { HOST_OPTION_DEFAULTS, hostDefault, mergeOffers } from './exportOffers'
import type { ExportCapabilities, ExportFormat } from './urbanExport'

// L'union de ce qu'annonce le composant et de ce qu'Ossie sait produire (ticket 13c856d1).

const OSSIE_SEQUENCE = {
  formats: {
    mermaid: { genres: ['sequenceDiagram'], versions: ['11', '10'] },
    plantuml: { genres: ['sequence'], versions: ['1.2023+'] },
    svg: { genres: ['drawing'], versions: ['1.1'], client: true },
  },
}

function format(id: string, genres: string[], versions: string[], extra: Partial<ExportFormat> = {}): ExportFormat {
  return {
    id,
    label: id.toUpperCase(),
    mediaType: 'text/plain',
    extension: id,
    output: 'text',
    scope: 'document',
    options: [],
    genres: genres.map((g) => ({ id: g, label: `genre ${g}` })),
    versions: versions.map((v) => ({ id: v, label: `version ${v}` })),
    ...extra,
  }
}

function caps(...formats: ExportFormat[]): ExportCapabilities {
  return { standard: '1', component: { name: 'urban-sequence', version: '1.2.0' }, formats }
}

/** Les triplets d'une offre, avec qui les produit. */
function triplets(offers: ReturnType<typeof mergeOffers>): string[] {
  return offers.formats.flatMap((f) => f.genres.flatMap((g) => g.versions.map((v) => `${f.id}/${g.id}/${v.id} ${v.by}`)))
}

describe('mergeOffers', () => {
  it('sans composant au standard : exactement ce qu’Ossie annonce, dans son ordre', () => {
    const offers = mergeOffers(OSSIE_SEQUENCE, null, { drawing: 'diagram' })
    expect(offers.component).toBe('')
    expect(triplets(offers)).toEqual([
      'mermaid/sequenceDiagram/11 ossie',
      'mermaid/sequenceDiagram/10 ossie',
      'plantuml/sequence/1.2023+ ossie',
      'svg/diagram/1.1 ossie',
    ])
    // Le genre garde le nom d'Ossie pour son libellé et pour l'appel au serveur.
    expect(offers.formats[2].genres[0]).toMatchObject({ id: 'diagram', ossie: 'drawing', named: 'drawing' })
    expect(offers.formats.every((f) => !f.binary && f.options.length === 0)).toBe(true)
  })

  it('composant au standard : union sans doublon, ce qu’il annonce est produit par lui', () => {
    const scale = { id: 'scale', label: 'Densité', type: 'number' as const, default: 2, min: 1, max: 4 }
    const offers = mergeOffers(
      OSSIE_SEQUENCE,
      caps(
        format('svg', ['diagram'], ['1.1']),
        format('png', ['diagram'], ['1.2'], { output: 'binary', options: [scale] }),
        format('mermaid', ['sequenceDiagram'], ['11', '10']),
        format('plantuml', ['sequence'], ['1.2023+']),
      ),
      { drawing: 'diagram' },
    )
    expect(offers.component).toBe('urban-sequence')
    // Les formats d'Ossie gardent leur place, le PNG (que seul le composant sait faire) suit.
    expect(triplets(offers)).toEqual([
      'mermaid/sequenceDiagram/11 component',
      'mermaid/sequenceDiagram/10 component',
      'plantuml/sequence/1.2023+ component',
      'svg/diagram/1.1 component',
      'png/diagram/1.2 component',
    ])
    const png = offers.formats[3]
    expect(png).toMatchObject({ id: 'png', binary: true, options: [scale], label: 'PNG' })
    // Le même dessin en PNG reprend le libellé qu'Ossie donne au SVG.
    expect(png.genres[0]).toMatchObject({ id: 'diagram', named: 'drawing', label: 'genre diagram' })
    expect(png.genres[0].ossie).toBeUndefined()
  })

  it('un triplet que le composant n’annonce pas reste produit par Ossie', () => {
    const ossie = { formats: { mermaid: { genres: ['flowchart_bpmn'], versions: ['11', '10'] } } }
    const offers = mergeOffers(ossie, caps(format('mermaid', ['flowchart'], ['11'])), { flowchart_bpmn: 'flowchart' })
    expect(triplets(offers)).toEqual(['mermaid/flowchart/11 component', 'mermaid/flowchart/10 ossie'])
    expect(offers.formats[0].genres[0].ossie).toBe('flowchart_bpmn')
  })

  it('un format qu’Ossie garde pour lui reste produit par Ossie (Mermaid d’un modèle, 08/12/2026)', () => {
    const ossie = { formats: { mermaid: { genres: ['flowchart'], versions: ['11', '10'] } } }
    const offers = mergeOffers(
      ossie,
      caps(format('mermaid', ['flowchart'], ['11', '10']), format('svg', ['view'], ['1.1'])),
      {},
      ['mermaid'],
    )
    expect(triplets(offers)).toEqual(['mermaid/flowchart/11 ossie', 'mermaid/flowchart/10 ossie', 'svg/view/1.1 component'])
  })

  it('un genre que seul le composant connaît s’ajoute, sans libellé d’Ossie', () => {
    const ossie = { formats: { mermaid: { genres: ['flowchart'], versions: ['11'] } } }
    const offers = mergeOffers(ossie, caps(format('mermaid', ['classDiagram'], ['11'])))
    expect(triplets(offers)).toEqual(['mermaid/flowchart/11 ossie', 'mermaid/classDiagram/11 component'])
    expect(offers.formats[0].genres[1].named).toBeUndefined()
  })

  it('sans export propre à Ossie (décisions) : les formats du composant, dans son ordre', () => {
    const offers = mergeOffers({ formats: {} }, caps(format('svg', ['drd'], ['1.1']), format('dmn', ['decision'], ['1.6'])))
    expect(triplets(offers)).toEqual(['svg/drd/1.1 component', 'dmn/decision/1.6 component'])
  })
})

describe('hostDefault', () => {
  const theme = (ids: string[]) => ({
    id: 'theme',
    label: 'Couleurs',
    type: 'enum' as const,
    default: 'light',
    values: ids.map((id) => ({ id, label: id })),
  })

  it('les couleurs d’Ossie sont présélectionnées quand le composant les propose (Gael, 05/12/2026)', () => {
    expect(HOST_OPTION_DEFAULTS).toEqual({ theme: 'current' })
    expect(hostDefault(theme(['light', 'current']))).toBe('current')
  })

  it('une valeur que le composant n’accepte pas laisse son défaut', () => {
    expect(hostDefault(theme(['light', 'dark']))).toBe('light')
  })

  it('une option sans préférence d’Ossie garde le défaut du composant', () => {
    expect(hostDefault({ id: 'margin', label: 'Marge', type: 'number', default: 20, min: 0, max: 200 })).toBe(20)
    expect(hostDefault({ id: 'background', label: 'Fond', type: 'string', default: '#ffffff' })).toBe('#ffffff')
  })
})
