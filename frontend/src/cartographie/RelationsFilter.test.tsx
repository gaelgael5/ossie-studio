import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import '../i18n'
import type { CartoCatalog, CartoObjectDetail, CartoRelationSide } from '../apiClient'
import { RelationsSection, withoutObjectName } from './CartoObjectPage'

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

function Location() {
  return <span data-testid="location">{useLocation().pathname}</span>
}

function renderPanel(detail: CartoObjectDetail = DETAIL, onPick: (ref: string) => void = () => {}) {
  render(
    <MemoryRouter>
      <Location />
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

  it('une ligne par type et objet lié ; un clic la déplie ; ni clé ni description dépliée sous les relations (ticket 4cf88d94)', async () => {
    const picks: string[] = []
    renderPanel(many, (ref) => picks.push(ref))
    const user = userEvent.setup()
    expect(rows()).toEqual(['Flux Gestion des stocks', 'Flux Portail fournisseurs'])
    const group = screen.getByRole('button', { name: 'Flux vers Gestion des stocks : 2 relations' })
    expect(group).toHaveAttribute('aria-expanded', 'false')
    await user.click(group)
    expect(group).toHaveAttribute('aria-expanded', 'true')
    // Aucune clé à l'écran : ni celle de l'objet lié, ni celle d'une relation. Une relation sans
    // nom prend son type.
    const panel = document.querySelector('.carto-relation-groups') as HTMLElement
    expect(panel.textContent).not.toMatch(/STK-|GESTION/)
    expect(screen.getByRole('button', { name: 'Ouvrir la relation signale les ruptures' })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Ouvrir la relation Flux' })).toHaveLength(1)
    // La baguette ouvre la règle, sans ouvrir la relation.
    await user.click(screen.getByRole('button', { name: 'Règle de la relation vers signale les ruptures' }))
    expect(picks).toEqual(['flux/STK-1'])
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/$/)
    // Les lignes sont dans la zone limitée à huit lignes visibles.
    expect(group.closest('.carto-relation-groups')).not.toBeNull()
  })

  it('toute la ligne d’une relation ouvre sa fiche, au clic comme avec Entrée (ticket 4cf88d94)', async () => {
    renderPanel(many)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Flux vers Gestion des stocks : 2 relations' }))
    await user.click(screen.getByText('signale les ruptures', { selector: '.carto-relation-element-name' }))
    expect(screen.getByTestId('location')).toHaveTextContent('/cartographie/objets/flux/STK-1')
    screen.getByRole('button', { name: 'Ouvrir la relation Flux' }).focus()
    await user.keyboard('{Enter}')
    expect(screen.getByTestId('location')).toHaveTextContent('/cartographie/objets/flux/STK-2')
  })

  it('au survol, la description de la relation ; « Pas de description. » sans description (ticket 4cf88d94)', async () => {
    renderPanel(many)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Flux vers Gestion des stocks : 2 relations' }))
    expect(screen.queryByRole('tooltip')).toBeNull()
    const line = screen.getByRole('button', { name: 'Ouvrir la relation signale les ruptures' })
    await user.hover(line)
    const tip = screen.getByRole('tooltip')
    expect(line).toHaveAttribute('aria-describedby', tip.id)
    // Le nom est lu en entier sur la ligne : pas répété (Gael, 15/12/2026).
    expect(tip).toHaveTextContent(/^Relevé \*\*horaire\*\*$/)
    await user.unhover(line)
    expect(screen.queryByRole('tooltip')).toBeNull()
    await user.hover(screen.getByRole('button', { name: 'Ouvrir la relation Flux' }))
    expect(screen.getByRole('tooltip')).toHaveTextContent(/^Pas de description\.$/)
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

describe('Nom d’une relation sans le nom de l’objet affiché (Gael, 14/12/2026, ticket 4cf88d94)', () => {
  it('le début qui reprend le nom de l’objet est retiré, casse et espaces en trop ignorés, avec un séparateur', () => {
    expect(withoutObjectName('Atelier reliure envoie le devis', 'Atelier reliure')).toBe('envoie le devis')
    expect(withoutObjectName('  ATELIER   Reliure - envoie le devis', 'atelier reliure ')).toBe('envoie le devis')
    expect(withoutObjectName('Atelier reliure : envoie le devis', 'Atelier reliure')).toBe('envoie le devis')
  })

  it('le nom complet est gardé : nom identique, aucun séparateur, nom de l’objet ailleurs qu’en tête', () => {
    expect(withoutObjectName('Atelier reliure', 'Atelier reliure')).toBe('Atelier reliure')
    expect(withoutObjectName('Atelier reliure - ', 'Atelier reliure')).toBe('Atelier reliure - ')
    expect(withoutObjectName('Atelier reliures envoie', 'Atelier reliure')).toBe('Atelier reliures envoie')
    expect(withoutObjectName('Envoie à Atelier reliure', 'Atelier reliure')).toBe('Envoie à Atelier reliure')
    expect(withoutObjectName('Atelier (reliure) envoie', 'Atelier (reliure)')).toBe('envoie')
  })

  it('dans le panneau, sortantes comme entrantes : le nom court à l’écran, le nom complet au survol ; le filtre trouve par la clé', async () => {
    const shop = {
      ...DETAIL,
      name: 'Atelier reliure',
      relations: {
        outgoing: [{ ...side('LIV-77', 'flux', 'Flux', 'Imprimerie'), name: 'Atelier reliure envoie le devis' }],
        incoming: [{ ...side('LIV-78', 'flux', 'Flux', 'Papeterie'), name: 'atelier reliure: reçoit le papier' }],
      },
    } as unknown as CartoObjectDetail
    renderPanel(shop)
    const user = userEvent.setup()
    await user.type(screen.getByRole('searchbox', { name: 'Filtrer les relations…' }), 'liv-77')
    expect(rows()).toEqual(['Flux Imprimerie'])
    await user.click(screen.getByRole('button', { name: 'Flux vers Imprimerie : 1 relation' }))
    const line = screen.getByRole('button', { name: 'Ouvrir la relation Atelier reliure envoie le devis' })
    expect(line.querySelector('.carto-relation-element-name')).toHaveTextContent(/^envoie le devis$/)
    await user.hover(line)
    // Le nom raccourci sur la ligne : l'infobulle le donne en entier, puis la description.
    expect(screen.getByRole('tooltip')).toHaveTextContent(/^Atelier reliure envoie le devisPas de description\.$/)
    await user.clear(screen.getByRole('searchbox', { name: 'Filtrer les relations…' }))
    await user.click(screen.getByRole('tab', { name: 'Entrantes · 1' }))
    await user.click(screen.getByRole('button', { name: 'Flux vers Papeterie : 1 relation' }))
    const incoming = screen.getByRole('button', { name: 'Ouvrir la relation atelier reliure: reçoit le papier' })
    expect(incoming.querySelector('.carto-relation-element-name')).toHaveTextContent(/^reçoit le papier$/)
  })

  it('un nom lu en entier sur la ligne n’est pas répété au survol : seulement la description (Gael, 15/12/2026)', async () => {
    const shop = {
      ...DETAIL,
      name: 'Atelier reliure',
      relations: {
        outgoing: [
          { ...side('LIV-79', 'flux', 'Flux', 'Imprimerie'), name: 'Avis de livraison', documentation: 'Prévient l’imprimerie du départ.' },
          { ...side('LIV-80', 'flux', 'Flux', 'Papeterie'), name: 'Relance du stock' },
        ],
        incoming: [],
      },
    } as unknown as CartoObjectDetail
    renderPanel(shop)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Flux vers Imprimerie : 1 relation' }))
    await user.hover(screen.getByRole('button', { name: 'Ouvrir la relation Avis de livraison' }))
    expect(screen.getByRole('tooltip')).toHaveTextContent(/^Prévient l’imprimerie du départ\.$/)
    await user.unhover(screen.getByRole('button', { name: 'Ouvrir la relation Avis de livraison' }))
    await user.click(screen.getByRole('button', { name: 'Flux vers Papeterie : 1 relation' }))
    await user.hover(screen.getByRole('button', { name: 'Ouvrir la relation Relance du stock' }))
    expect(screen.getByRole('tooltip')).toHaveTextContent(/^Pas de description\.$/)
  })
})
