import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import '../i18n'
import type { CartoCatalog, CartoObjectDetail, CartoRelationSide } from '../apiClient'
import { RelationsSection } from './CartoObjectPage'

// Ticket 14847b11 : filtre texte et filtre par type dans le panneau des relations.

function side(key: string, type: string, typeTitle: string, other: string): CartoRelationSide {
  return {
    key,
    ref: `${type}/${key}`,
    name: key,
    type,
    type_title: typeTitle,
    archimate: 'Flow',
    properties: {},
    other: { key: other.toUpperCase(), ref: `etape/${other.toUpperCase()}`, name: other, type_title: 'Étape', exists: true },
  } as CartoRelationSide
}

const DETAIL = {
  key: 'CH',
  ref: 'chaine/CH',
  name: 'Chaîne',
  type_title: 'Chaîne',
  relations: {
    outgoing: [side('R1', 'flux', 'Flux', 'Catalogue'), side('R2', 'flux', 'Flux', 'Commande'), side('R3', 'sert', 'Sert', 'Remboursement')],
    incoming: [side('R4', 'sert', 'Sert', 'Catalogue central')],
  },
} as unknown as CartoObjectDetail

function renderPanel(detail: CartoObjectDetail = DETAIL, onPick: (ref: string) => void = () => {}) {
  render(
    <MemoryRouter>
      <RelationsSection catalog={{ types: [] } as unknown as CartoCatalog} detail={detail} onRelate={null} picked={null} onPick={onPick} />
    </MemoryRouter>,
  )
}

// Une ligne par type de relation et objet lié (Gael, 13/12/2026) : « Flux vers Catalogue : 1
// relation » se lit ici « Flux Catalogue ».
const rows = () =>
  [...document.querySelectorAll('.carto-relation-group')].map((r) =>
    (r.getAttribute('aria-label') ?? '').replace(/^(.*) vers (.*) : \d+ relations?$/, '$1 $2'),
  )

describe('Panneau des relations : filtres', () => {
  it('le texte filtre sur la relation et l’objet lié, sans accents ; les onglets comptent les lignes affichées', async () => {
    renderPanel()
    const user = userEvent.setup()
    // Sortantes et entrantes dans deux onglets (Gael, 13/12/2026).
    expect(screen.getByRole('tab', { name: 'Sortantes · 3' })).toHaveAttribute('aria-selected', 'true')
    expect(rows()).toEqual(['Flux Catalogue', 'Flux Commande', 'Sert Remboursement'])
    await user.click(screen.getByRole('tab', { name: 'Entrantes · 1' }))
    expect(rows()).toEqual(['Sert Catalogue central'])
    await user.type(screen.getByRole('searchbox', { name: 'Filtrer les relations…' }), 'CATA')
    expect(rows()).toEqual(['Sert Catalogue central'])
    await user.click(screen.getByRole('tab', { name: 'Sortantes · 1' }))
    expect(rows()).toEqual(['Flux Catalogue'])
    await user.clear(screen.getByRole('searchbox', { name: 'Filtrer les relations…' }))
    await user.type(screen.getByRole('searchbox', { name: 'Filtrer les relations…' }), 'central')
    // Rien en sortie : l'onglet le dit.
    expect(screen.getByText('Aucune relation sortante ne correspond.')).toBeInTheDocument()
    await user.clear(screen.getByRole('searchbox', { name: 'Filtrer les relations…' }))
    await user.type(screen.getByRole('searchbox', { name: 'Filtrer les relations…' }), 'zzz')
    expect(screen.getByText('Aucune relation ne correspond au filtre.')).toBeInTheDocument()
    expect(rows()).toHaveLength(0)
  })

  it('les types de relation se cochent dans un second menu et se combinent avec le texte (Gael, 13/12/2026)', async () => {
    renderPanel()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Types de relation : tous' }))
    const menu = screen.getByRole('group', { name: 'Types de relation à afficher' })
    expect(within(menu).getAllByRole('checkbox').map((c) => c.closest('label')?.textContent)).toEqual(['Flux· 2', 'Sert· 2'])
    await user.click(within(menu).getByRole('checkbox', { name: /Sert/ }))
    expect(screen.getByRole('button', { name: 'Types de relation : 1 coché' })).toBeInTheDocument()
    expect(rows()).toEqual(['Sert Remboursement'])
    await user.type(screen.getByRole('searchbox', { name: 'Filtrer les relations…' }), 'remb')
    expect(rows()).toEqual(['Sert Remboursement'])
    await user.clear(screen.getByRole('searchbox', { name: 'Filtrer les relations…' }))
    await user.click(screen.getByRole('button', { name: 'Types de relation : 1 coché' }))
    await user.click(within(screen.getByRole('group', { name: 'Types de relation à afficher' })).getByRole('checkbox', { name: /Flux/ }))
    expect(rows()).toEqual(['Flux Catalogue', 'Flux Commande', 'Sert Remboursement'])
    await user.click(within(screen.getByRole('group', { name: 'Types de relation à afficher' })).getByRole('checkbox', { name: /Sert/ }))
    expect(rows()).toEqual(['Flux Catalogue', 'Flux Commande'])
  })
})

describe('Panneau des relations : regroupement et objets cochés (Gael, 13/12/2026)', () => {
  // Deux flux vers Gestion des stocks, un vers Portail fournisseurs : deux lignes.
  const many = {
    ...DETAIL,
    relations: {
      outgoing: [
        { ...side('STK-1', 'flux', 'Flux', 'Gestion des stocks'), name: 'signale les ruptures', documentation: 'Relevé **horaire**' },
        side('STK-2', 'flux', 'Flux', 'Gestion des stocks'),
        side('STK-3', 'flux', 'Flux', 'Portail fournisseurs'),
      ],
      incoming: [],
    },
  } as unknown as CartoObjectDetail

  it('une ligne par type et objet lié ; un clic la déplie ; un clic sur une relation montre sa description', async () => {
    const picks: string[] = []
    renderPanel(many, (ref) => picks.push(ref))
    const user = userEvent.setup()
    expect(rows()).toEqual(['Flux Gestion des stocks', 'Flux Portail fournisseurs'])
    const group = screen.getByRole('button', { name: 'Flux vers Gestion des stocks : 2 relations' })
    expect(group).toHaveAttribute('aria-expanded', 'false')
    await user.click(group)
    expect(group).toHaveAttribute('aria-expanded', 'true')
    const element = screen.getByRole('button', { name: 'Voir la description de la relation vers signale les ruptures' })
    expect(screen.getByRole('button', { name: 'Voir la description de la relation vers STK-2' })).toBeInTheDocument()
    expect(screen.queryByTestId('carto-rel-doc-flux/STK-1')).toBeNull()
    await user.click(element)
    // La description de la relation (et non « Pas de description. ») ; la relation sans
    // description le dit.
    const doc = screen.getByTestId('carto-rel-doc-flux/STK-1')
    expect(within(doc).queryByText('Pas de description.')).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Voir la description de la relation vers STK-2' }))
    expect(within(screen.getByTestId('carto-rel-doc-flux/STK-2')).getByText('Pas de description.')).toBeInTheDocument()
    // Le nom de la relation ouvre la règle ; la flèche › est là pour ouvrir sa fiche.
    await user.click(screen.getByRole('button', { name: 'Règle de la relation vers signale les ruptures' }))
    expect(picks).toEqual(['flux/STK-1'])
    expect(screen.getByRole('button', { name: 'Ouvrir la relation signale les ruptures' })).toBeInTheDocument()
    // Les lignes sont dans la zone limitée à huit lignes visibles.
    expect(group.closest('.carto-relation-groups')).not.toBeNull()
  })

  it('les objets liés se cochent dans une liste filtrable ; « Tout décocher » remontre tout', async () => {
    renderPanel(many)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Objets liés : tous' }))
    const menu = screen.getByRole('group', { name: 'Objets liés à afficher' })
    expect(within(menu).getAllByRole('checkbox')).toHaveLength(2)
    await user.type(within(menu).getByRole('searchbox', { name: 'Filtrer les objets…' }), 'portail')
    expect(within(menu).getAllByRole('checkbox')).toHaveLength(1)
    await user.click(within(menu).getByRole('checkbox'))
    expect(rows()).toEqual(['Flux Portail fournisseurs'])
    expect(screen.getByRole('button', { name: 'Objets liés : 1 coché' })).toBeInTheDocument()
    await user.click(within(menu).getByRole('button', { name: 'Tout décocher (tout afficher)' }))
    expect(rows()).toEqual(['Flux Gestion des stocks', 'Flux Portail fournisseurs'])
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('group', { name: 'Objets liés à afficher' })).toBeNull()
  })
})
