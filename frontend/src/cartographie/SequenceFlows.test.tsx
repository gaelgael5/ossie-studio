import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CartoSequenceDiagramReference, CartoSequenceFlowTool } from '../apiClient'
import { SequenceInspector, flowsBetween } from './SequenceInspector'
import { foundReferences } from './SequenceLinks'
import type { SequenceMessage, SequenceObjectReference, SequenceParticipant } from './urbanSequence'

// BlockNote ne tourne pas dans jsdom.
vi.mock('../components/MarkdownEditor', () => ({ default: () => null }))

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

// Ticket 6604f68c : la grille lisait l'objet d'un participant dans `extend.objet`, clé que
// l'éditeur ne reçoit plus (le lien est dans `extend.reference`) : la liste n'était jamais
// filtrée. Le test passe par la grille, pas seulement par `flowsBetween`.
describe('grille d’un message : la liste « Relation Flux » (ticket 6604f68c)', () => {
  // Une annexe écrite à la main peut porter une référence incomplète : d'où la conversion.
  const participant = (id: string, reference?: unknown): SequenceParticipant => ({
    kind: 'participant', id, type: 'participant', label: id,
    extend: reference === undefined ? {} : { reference: reference as SequenceObjectReference },
  })
  const PARTICIPANTS = [
    participant('A', { cle: 'APP-A', type: 'application', nom: 'A' }),
    participant('B', { cle: 'APP-B', type: 'application', nom: 'B' }),
    participant('C', { cle: 'APP-C', type: 'application', nom: 'C' }),
    participant('N'),
    participant('I', { cle: 'APP-B' }),
    // Écrit avec un type que l'objet n'a pas : le serveur l'a retrouvé par sa clé seule.
    participant('W', { cle: 'APP-B', type: 'logiciel', nom: 'B' }),
  ]
  const FOUND: CartoSequenceDiagramReference[] = [{ cle: 'APP-B', type: 'logiciel', nom: 'B', ref: 'application/APP-B' }]
  const message = (from: string, to: string, reference?: unknown): SequenceMessage => ({
    kind: 'message', id: 'm1', from, to, arrow: 'solid-arrow', label: 'm', number: null,
    extend: reference === undefined ? {} : { reference: reference as SequenceObjectReference },
  })

  const tree = (item: SequenceMessage) => (
    <MemoryRouter>
      <SequenceInspector
        selection={[item]}
        participants={PARTICIPANTS}
        tools={{ objets: [], flux: FLUX }}
        references={[]}
        found={foundReferences(FOUND)}
        readOnly={false}
        summary={null}
        onApply={() => undefined}
        onAddBranch={() => undefined}
        onUnwrap={() => undefined}
        onRemove={() => undefined}
      />
    </MemoryRouter>
  )
  // Peu de choix : la grille les montre en boutons radio, chacun « nom (source → cible) ».
  const radios = () =>
    within(screen.getByRole('radiogroup', { name: 'Relation Flux' }))
      .getAllByRole('radio')
      .map((r) => r.textContent ?? '')
      .filter((label) => label.startsWith('REL-'))
      .map((label) => `flux/${label.split(' ')[0]}`)

  it('changer le destinataire met la liste à jour (critère 5)', async () => {
    const view = render(tree(message('A', 'N')))
    await userEvent.setup().click(screen.getByRole('button', { name: 'Modifier Relation Flux' }))
    expect(radios()).toEqual(FLUX.map((f) => f.ref))
    // Ce que rend le composant après l'écriture du nouveau destinataire : l'item mis à jour.
    view.rerender(tree(message('A', 'C')))
    expect(radios()).toEqual(['flux/REL-AC'])
  })

  async function offered(item: SequenceMessage): Promise<string[]> {
    render(tree(item))
    await userEvent.setup().click(screen.getByRole('button', { name: 'Modifier Relation Flux' }))
    return radios()
  }

  it('deux participants liés chacun à un objet : seules les relations qui les relient (critère 1)', async () => {
    expect(await offered(message('A', 'B'))).toEqual(['flux/REL-AB', 'flux/REL-BA', 'flux/REL-CLE'])
  })

  it('un participant sans objet : toutes les relations (critère 2)', async () => {
    expect(await offered(message('A', 'N'))).toEqual(FLUX.map((f) => f.ref))
  })

  it('un participant à la référence incomplète (sans type) : toutes les relations (critère 2)', async () => {
    expect(await offered(message('A', 'I'))).toEqual(FLUX.map((f) => f.ref))
  })

  it('objet retrouvé par le serveur par sa clé seule : filtre sur l’objet trouvé, pas sur le type écrit (critère 3)', async () => {
    expect(await offered(message('W', 'A'))).toEqual(['flux/REL-AB', 'flux/REL-BA', 'flux/REL-CLE'])
  })

  it('la relation déjà posée reste proposée même si elle ne relie pas les deux objets (critère 4)', async () => {
    const options = await offered(message('B', 'C', { cle: 'REL-AB', type: 'flux' }))
    expect(options).toContain('flux/REL-AB')
    expect(options).not.toContain('flux/REL-AC')
  })
})
