import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { PlantUmlDiagram } from './PlantUmlDiagram'
import { renderPlantUml } from '../plantuml/render'
import type { PlantUmlInclude } from '../plantuml/types'

// Ticket docflow 035c5fe0 : le dessin avec ses avertissements au-dessus ; sans dessin, un
// message court puis le texte source. Le moteur (Web Worker) est doublé.
vi.mock('../plantuml/render', () => ({ renderPlantUml: vi.fn() }))

const TEXT = '@startuml\n!include <awslib/AWSCommon>\nAlice -> Bob\n@enduml\n'
const NONE: PlantUmlInclude[] = []

function show(missing: string[] = []) {
  return render(<PlantUmlDiagram text={TEXT} origin="docs/flux.puml" includes={NONE} missingIncludes={missing} label="Flux" />)
}

beforeEach(() => {
  vi.mocked(renderPlantUml).mockReset()
})

describe('PlantUmlDiagram', () => {
  it('le dessin, et les avertissements de lecture au-dessus', async () => {
    vi.mocked(renderPlantUml).mockResolvedValue({
      svg: '<svg data-testid="dessin"><text>Alice</text></svg>',
      warnings: [
        { code: 'url_include_replaced', line: 2, params: { include: '<C4/C4_Container>', library: 'C4-PlantUML 2.13.0' } },
        { code: 'remote_content_removed', line: 0, params: { count: 2 } },
      ],
    })
    show(['docs/commun/styles.puml'])
    expect(await screen.findByTestId('dessin')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Flux' })).toBeInTheDocument()
    const items = screen.getAllByRole('listitem').map((li) => li.textContent)
    expect(items).toEqual([
      'fichier inclus absent de la collecte : docs/commun/styles.puml',
      'ligne 2 : include d’une adresse web remplacé par la bibliothèque embarquée <C4/C4_Container> (C4-PlantUML 2.13.0) : le dessin peut différer si le dépôt visait une autre version',
      '2 référence(s) à une ressource extérieure retirée(s) du dessin (image, style)',
    ])
    expect(screen.getByText('3 avertissements de lecture :')).toBeInTheDocument()
    expect(renderPlantUml).toHaveBeenCalledTimes(1)
    expect(renderPlantUml).toHaveBeenCalledWith({ text: TEXT, origin: 'docs/flux.puml', includes: NONE })
  })

  it('bibliothèque non embarquée : un message clair, puis le texte source', async () => {
    vi.mocked(renderPlantUml).mockResolvedValue({
      error: { code: 'library_not_embedded', line: 2, params: { library: 'awslib' } },
      warnings: [],
    })
    show()
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Diagramme non dessiné : ligne 2 : bibliothèque non embarquée « awslib » : licence des icônes non libre ou non vérifiée. Voici son texte source.',
    )
    expect(screen.getByText(/Alice -> Bob/)).toBeInTheDocument()
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('genre non pris en charge : le message, puis le texte source', async () => {
    vi.mocked(renderPlantUml).mockResolvedValue({ error: { code: 'unsupported_kind', line: 0, params: {} }, warnings: [] })
    show()
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Diagramme non dessiné : genre non pris en charge par le moteur PlantUML embarqué. Voici son texte source.',
    )
    expect(screen.getByText(/awslib/)).toBeInTheDocument()
  })
})
