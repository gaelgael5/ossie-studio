import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { FlowContractsEditor } from './FlowContractsControl'

// Relation Flux → contrats (ticket 38b57b11) : la liste des contrats d'un flux, et
// l'ajout d'un contrat puis d'une opération parmi les siennes seulement.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/contrats'

function summary(key: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    key,
    name,
    format: 'openapi',
    domain: 'ventes',
    domain_label: 'Ventes',
    path: 'p',
    versions_deposited: 1,
    versions_raw: 0,
    versions_signaled: 0,
    documents: 0,
    problems: [],
    state: null,
    ...extra,
  }
}

// Les contrats de l'espace : une librairie en ligne inventée (domaines, propriétaires).
const CONTRACTS = [
  summary('CTR-COMMANDES', 'API Commandes', { description: 'Les **commandes** passées sur la boutique.' }),
  summary('CTR-CLIENTS', 'API Clients'),
  summary('CTR-STOCK', 'Stock des livres', { format: 'fichiers', domain: 'entrepot', domain_label: 'Entrepôt', owner: 'application/ACM' }),
  summary('CTR-AVIS', 'Avis des lecteurs', { format: 'graphql', domain: 'catalogue', domain_label: 'Catalogue' }),
]

function setup(
  value: unknown,
  capabilities = ['contrats:read', 'cartographie:write'],
  editable = true,
  contracts: unknown[] = CONTRACTS,
) {
  const onChange = vi.fn()
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      let body: unknown = {}
      if (url === '/api/session') body = { authenticated: true, capabilities }
      else if (url === BASE) body = { contracts, problems: [], formats: [] }
      else if (url === `${BASE}/CTR-COMMANDES`) {
        body = { ...summary('CTR-COMMANDES', 'API Commandes'), versions: [], document_list: [], flows: [], operations: ['GET /commandes', 'POST /commandes'] }
      } else if (url === `${BASE}/CTR-TEST`) {
        // Un contrat de fichiers (ticket 9d0054a7) : des fichiers, pas d'opération.
        body = {
          ...summary('CTR-TEST', 'Contrat de test'),
          format: 'fichiers',
          versions: [],
          document_list: [],
          flows: [],
          operations: [],
          files: [
            { key: 'fichier-a', name: 'FICHIER_A' },
            { key: 'fichier-b', name: 'FICHIER_B' },
          ],
        }
      } else if (url === `${BASE}/CTR-CLIENTS`) {
        body = { ...summary('CTR-CLIENTS', 'API Clients'), versions: [], document_list: [], flows: [], operations: ['GET /clients'] }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <FlowContractsEditor value={value} editable={editable} onChange={onChange} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return onChange
}

afterEach(() => vi.unstubAllGlobals())

describe('Relation Flux → contrats (ticket 38b57b11)', () => {
  it('liste les contrats du flux, avec lien et opération', async () => {
    setup([{ contrat: 'CTR-COMMANDES', operation: 'POST /commandes' }, { contrat: 'CTR-CLIENTS' }])
    expect(await screen.findByRole('link', { name: 'CTR-COMMANDES' })).toHaveAttribute('href', '/contrats/CTR-COMMANDES')
    expect(await screen.findByLabelText('Opération du contrat CTR-COMMANDES')).toHaveValue('POST /commandes')
    expect(screen.getByLabelText('Opération du contrat CTR-CLIENTS')).toHaveValue('')
  })

  it('choisir un contrat l’ajoute aussitôt, sans autre bouton (Gael, 02/12 : « l’enregistrement ne s’active pas »)', async () => {
    const onChange = setup([{ contrat: 'CTR-CLIENTS' }])
    await userEvent.click(await screen.findByRole('button', { name: '+ Ajouter un contrat' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un contrat au flux' })
    await userEvent.click(await within(dialog).findByRole('option', { name: /API Commandes/ }))
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-CLIENTS' }, { contrat: 'CTR-COMMANDES' }])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ajouter' })).not.toBeInTheDocument()
  })

  it('l’opération se choisit sur la ligne : seules celles du contrat sont proposées', async () => {
    const onChange = setup([{ contrat: 'CTR-CLIENTS' }, { contrat: 'CTR-COMMANDES' }])
    const operation = await screen.findByLabelText('Opération du contrat CTR-COMMANDES')
    await waitFor(() => expect(within(operation).getAllByRole('option')).toHaveLength(3))
    expect(within(operation).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Toutes les opérations (contrat entier)',
      'GET /commandes',
      'POST /commandes',
    ])
    await userEvent.selectOptions(operation, 'POST /commandes')
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-CLIENTS' }, { contrat: 'CTR-COMMANDES', operation: 'POST /commandes' }])
  })

  it('retirer un contrat ; la liste vide efface la propriété', async () => {
    const onChange = setup([{ contrat: 'CTR-CLIENTS' }])
    await userEvent.click(await screen.findByRole('button', { name: 'Retirer le contrat CTR-CLIENTS' }))
    expect(onChange).toHaveBeenCalledWith(undefined)
  })
})

describe('Relation Flux → contrat de fichiers et fichier (ticket 9d0054a7)', () => {
  it('un contrat de fichiers propose ses fichiers par leur nom, pas d’opération', async () => {
    const onChange = setup([{ contrat: 'CTR-TEST' }])
    const file = await screen.findByLabelText('Fichier du contrat CTR-TEST')
    expect(within(file).getAllByRole('option').map((o) => o.textContent)).toEqual(['Tous les fichiers (contrat entier)', 'FICHIER_A', 'FICHIER_B'])
    expect(screen.queryByLabelText('Opération du contrat CTR-TEST')).not.toBeInTheDocument()
    await userEvent.selectOptions(file, 'FICHIER_B')
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-TEST', fichier: 'fichier-b' }])
  })

  it('un fichier disparu du contrat reste proposé par sa clé ; revenir au contrat entier retire le fichier', async () => {
    const onChange = setup([{ contrat: 'CTR-TEST', fichier: 'fichier-z' }])
    const file = await screen.findByLabelText('Fichier du contrat CTR-TEST')
    expect(file).toHaveValue('fichier-z')
    await userEvent.selectOptions(file, '')
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-TEST' }])
  })

  it('en lecture, le flux affiche le nom du fichier cité', async () => {
    setup([{ contrat: 'CTR-TEST', fichier: 'fichier-b' }], ['contrats:read'], false)
    expect(await screen.findByText('· FICHIER_B')).toBeInTheDocument()
    expect(screen.queryByLabelText('Fichier du contrat CTR-TEST')).not.toBeInTheDocument()
  })
})

// Ticket fef44da4 (Gael) : « réutiliser la fenêtre de recherche cmd + K mais avec un filtre
// uniquement sur les éléments possibles » ; la description au survol.
describe('Choix d’un contrat dans la fenêtre de recherche (ticket fef44da4)', () => {
  async function openPicker(value: unknown = [{ contrat: 'CTR-CLIENTS' }], contracts: unknown[] = CONTRACTS) {
    const onChange = setup(value, undefined, true, contracts)
    await userEvent.click(await screen.findByRole('button', { name: '+ Ajouter un contrat' }))
    const dialog = screen.getByRole('dialog', { name: 'Ajouter un contrat au flux' })
    const field = within(dialog).getByRole('combobox')
    return { onChange, dialog, field }
  }
  const names = (dialog: HTMLElement) => within(dialog).queryAllByRole('option').map((o) => o.querySelector('.gs-t')?.textContent)

  it('champ vide : tous les possibles, triés par nom, sans le contrat déjà relié ; le champ a le clavier', async () => {
    const { dialog, field } = await openPicker()
    await waitFor(() => expect(names(dialog)).toEqual(['API Commandes', 'Avis des lecteurs', 'Stock des livres']))
    expect(field).toHaveFocus()
    const stock = within(dialog).getByRole('option', { name: /Stock des livres/ })
    expect(stock.querySelector('.gs-m')?.textContent).toBe('CTR-STOCK · Fichiers · Entrepôt · application/ACM')
  })

  it('cherche sur le domaine, le propriétaire et la clé, avec les opérateurs ; met les mots en évidence', async () => {
    const { dialog, field } = await openPicker()
    await waitFor(() => expect(names(dialog)).toHaveLength(3))
    await userEvent.type(field, 'entrepot')
    expect(names(dialog)).toEqual(['Stock des livres'])
    expect(within(dialog).getByRole('option').querySelector('mark')?.textContent).toBe('Entrepôt')
    await userEvent.clear(field)
    await userEvent.type(field, 'acm | ctr-avis')
    expect(names(dialog)).toEqual(['Avis des lecteurs', 'Stock des livres'])
    await userEvent.clear(field)
    await userEvent.type(field, 'api & !commandes')
    // CTR-CLIENTS, déjà relié, ne revient pas par la recherche.
    expect(names(dialog)).toEqual([])
    expect(within(dialog).getByText('Aucun résultat pour « api & !commandes ».')).toBeInTheDocument()
  })

  it('parcours au clavier : flèches (en boucle), Entrée ajoute le contrat choisi', async () => {
    const { onChange, dialog, field } = await openPicker()
    await waitFor(() => expect(names(dialog)).toHaveLength(3))
    const selected = () => within(dialog).getByRole('option', { selected: true }).querySelector('.gs-t')?.textContent
    expect(selected()).toBe('API Commandes')
    await userEvent.keyboard('{ArrowDown}{ArrowDown}')
    expect(selected()).toBe('Stock des livres')
    await userEvent.keyboard('{ArrowDown}')
    expect(selected()).toBe('API Commandes')
    await userEvent.keyboard('{ArrowUp}')
    expect(selected()).toBe('Stock des livres')
    expect(field).toHaveAttribute('aria-activedescendant', within(dialog).getByRole('option', { selected: true }).id)
    await userEvent.keyboard('{Enter}')
    expect(onChange).toHaveBeenCalledWith([{ contrat: 'CTR-CLIENTS' }, { contrat: 'CTR-STOCK' }])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('Échap ou un clic dehors ferme sans rien ajouter', async () => {
    const first = await openPicker()
    await waitFor(() => expect(names(first.dialog)).toHaveLength(3))
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '+ Ajouter un contrat' })).toHaveFocus()
    await userEvent.click(screen.getByRole('button', { name: '+ Ajouter un contrat' }))
    fireEvent.mouseDown(document.querySelector('.gs-backdrop') as HTMLElement)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(first.onChange).not.toHaveBeenCalled()
  })

  it('tous les contrats déjà reliés : un message, aucune ligne', async () => {
    const { dialog } = await openPicker([{ contrat: 'CTR-CLIENTS' }], [summary('CTR-CLIENTS', 'API Clients')])
    expect(await within(dialog).findByText('Tous les contrats de cet espace sont déjà reliés à ce flux.')).toBeInTheDocument()
    expect(within(dialog).queryAllByRole('option')).toHaveLength(0)
  })

  it('la description de la ligne survolée (ou choisie au clavier) s’affiche en texte simple ; sans description, rien', async () => {
    const { dialog } = await openPicker()
    await waitFor(() => expect(names(dialog)).toHaveLength(3))
    const commandes = within(dialog).getByRole('option', { name: /API Commandes/ })
    expect(commandes).toHaveAttribute('title', 'Les commandes passées sur la boutique.')
    expect(commandes.querySelector('.gs-d')?.textContent).toBe('Les commandes passées sur la boutique.')
    const stock = within(dialog).getByRole('option', { name: /Stock des livres/ })
    fireEvent.mouseMove(stock)
    expect(stock).toHaveAttribute('aria-selected', 'true')
    expect(stock).not.toHaveAttribute('title')
    expect(dialog.querySelector('.gs-d')).toBeNull()
  })

  it('le lien d’un contrat déjà relié montre sa description au survol ; sans description, pas de bulle', async () => {
    setup([{ contrat: 'CTR-COMMANDES' }, { contrat: 'CTR-CLIENTS' }])
    await waitFor(() =>
      expect(screen.getByRole('link', { name: 'CTR-COMMANDES' })).toHaveAttribute('title', 'Les commandes passées sur la boutique.'),
    )
    expect(screen.getByRole('link', { name: 'CTR-CLIENTS' })).not.toHaveAttribute('title')
  })
})
