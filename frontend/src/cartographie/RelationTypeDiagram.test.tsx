import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { CartoRelationSide } from '../apiClient'
import { RelationTypeDiagram } from './RelationTypeDiagram'

function rel(key: string, name: string, other: string): CartoRelationSide {
  return {
    key,
    ref: `communique/${key}`,
    name,
    type: 'communique',
    type_title: 'Communique',
    archimate: 'Flow',
    properties: {},
    other: { key: other, ref: `application/${other}`, name: other, type_title: 'Application', exists: true },
  }
}

// Gael (30/11) : « permettre de selectionner / deselectionner les relation en les
// regroupants par cible et source pour aléger le diagram ».
describe('Diagramme d’un type de relation — relations affichées (ticket 7f35a574, troisième reprise)', () => {
  function setup() {
    render(
      <MemoryRouter>
        <RelationTypeDiagram
          center={{ name: 'Caisse', key: 'CAISSE', ref: 'application/CAISSE', typeTitle: 'Application', documentation: '' }}
          typeTitle="Communique"
          incoming={[rel('R1', 'Validation commande', 'PARTNER'), rel('R2', 'Relance', 'PARTNER'), rel('R3', 'Suggestion', 'RECOMMANDATION')]}
          outgoing={[rel('R4', 'Notification', 'NOTIF')]}
          labelOf={(r) => r.name}
          onClose={vi.fn()}
        />
      </MemoryRouter>,
    )
    return {
      user: userEvent.setup(),
      filter: screen.getByRole('complementary', { name: 'Relations affichées' }),
      edge: (name: string) => screen.queryByRole('button', { name: `Afficher la relation ${name}` }),
      box: (name: string) => screen.queryByRole('button', { name: `Afficher ${name}` }),
    }
  }

  it('sources et cibles groupées par objet, tout coché à l’ouverture', () => {
    const { filter } = setup()
    const sources = within(filter).getByRole('region', { name: 'Sources' })
    expect(within(sources).getAllByRole('checkbox').map((c) => c.getAttribute('aria-label'))).toEqual([
      'Afficher les relations avec PARTNER',
      'Afficher les relations avec RECOMMANDATION',
    ])
    expect(within(filter).getAllByRole('checkbox').every((c) => (c as HTMLInputElement).checked)).toBe(true)
    expect(within(sources).getByRole('button', { name: 'Détailler les relations avec PARTNER' })).toHaveTextContent('2/2')
  })

  it('décocher un objet masque sa boîte et ses flèches ; une relation, sa seule flèche', async () => {
    const { user, filter, edge, box } = setup()
    await user.click(within(filter).getByRole('checkbox', { name: 'Afficher les relations avec PARTNER' }))
    expect(box('PARTNER')).toBeNull()
    expect(edge('Validation commande')).toBeNull()
    expect(edge('Relance')).toBeNull()
    expect(edge('Suggestion')).not.toBeNull()
    expect(screen.getByText(/2 relations masquées\./)).toBeInTheDocument()
    // Recochée, puis une seule relation masquée : la case de l'objet est à moitié cochée.
    await user.click(within(filter).getByRole('checkbox', { name: 'Afficher les relations avec PARTNER' }))
    await user.click(within(filter).getByRole('button', { name: 'Détailler les relations avec PARTNER' }))
    await user.click(within(filter).getByRole('checkbox', { name: 'Relance' }))
    expect(edge('Relance')).toBeNull()
    expect(edge('Validation commande')).not.toBeNull()
    expect(box('PARTNER')).not.toBeNull()
    expect((within(filter).getByRole('checkbox', { name: 'Afficher les relations avec PARTNER' }) as HTMLInputElement).indeterminate).toBe(true)
  })

  it('« Tout décocher » des sources ne laisse que les cibles ; la flèche choisie masquée, le panneau revient au centre', async () => {
    const { user, filter, edge, box } = setup()
    await user.click(edge('Suggestion')!)
    expect(screen.getByRole('complementary', { name: 'Description de Suggestion' })).toBeInTheDocument()
    await user.click(within(within(filter).getByRole('region', { name: 'Sources' })).getByRole('button', { name: 'Tout décocher' }))
    expect(box('PARTNER')).toBeNull()
    expect(box('RECOMMANDATION')).toBeNull()
    expect(edge('Notification')).not.toBeNull()
    expect(screen.getByRole('complementary', { name: 'Description de Caisse' })).toBeInTheDocument()
    await user.click(within(within(filter).getByRole('region', { name: 'Sources' })).getByRole('button', { name: 'Tout cocher' }))
    expect(edge('Suggestion')).not.toBeNull()
  })
})
