import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { ExposureNaming } from '../apiClient'
import { collectedFile } from '../pages/RawContractPage'
import { ExposurePanel } from './Exposure'

// Ticket 83d5fc46 : le propriétaire de la source préremplit celui d'un nouveau contrat
// (modifiable, vidable) ; vers un contrat existant sans propriétaire, la fenêtre annonce qu'il
// sera posé ; un contrat qui en a un le garde. Exemples inventés : une boutique en ligne.

const SPACE = '/api/spaces/s1/branches/b1'
const BASE = `${SPACE}/contrats`
const FILE = 'paniers.openapi.yaml'

const object = (key: string, name: string) => ({
  key, type: 'application', ref: `application/${key}`, type_title: 'Application', archimate: 'ApplicationComponent',
  name, excerpt: '', properties: [], relations: 0, is_relation: false, source: null, target: null, path: '',
  dates: null, state: null,
})

function contract(key: string, name: string, owner: string | null = null) {
  return {
    key, name, format: 'openapi', domain: 'ventes', path: `contrats/ventes.${key}.contrat.yaml`, owner,
    versions_deposited: 0, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [], state: null,
  }
}

function setup(sourceOwner: string, contracts: ReturnType<typeof contract>[] = [], capabilities?: string[]) {
  const posted: Record<string, unknown>[] = []
  const naming: ExposureNaming = { name: 'PANIERS', key: 'PANIERS', by_rule: true, existing: null, source_owner: sourceOwner }
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      let body: unknown = {}
      if (url === '/api/session')
        body = { authenticated: true, capabilities: capabilities ?? ['contrats:read', 'contrats:write', 'cartographie:read'] }
      else if (url.startsWith(`${BASE}/expositions`)) body = { exposures: [] }
      else if (url.startsWith(`${BASE}/exposer/nom-propose`)) body = { name: 'v1', format: 'openapi' }
      else if (url.startsWith(`${BASE}/exposer/proposition`)) body = naming
      else if (url === `${BASE}/exposer` && init?.method === 'POST') posted.push(JSON.parse(String(init.body)))
      else if (url === BASE)
        body = { contracts, problems: [], formats: [], domains: [{ slug: 'ventes', label: 'Ventes', contracts: 1 }] }
      else if (url === `${SPACE}/cartographie/objets`)
        body = { readonly: false, objects: [object('APP-01', 'Boutique en ligne'), object('APP-02', 'Caisse')] }
      else if (url === `${SPACE}/cartographie/types`)
        body = { readonly: false, types: [{ slug: 'application', title: 'Application', source_owner: true }] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ExposurePanel
          spaceId="s1"
          branchId="b1"
          source="boutique"
          path={FILE}
          target={{ kind: 'version', format: 'openapi', title: 'Paniers', file: collectedFile(FILE) }}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return posted
}

async function open() {
  await userEvent.click(await screen.findByRole('button', { name: 'Exposer…' }))
  return screen.getByRole('dialog', { name: 'Exposer ce contrat' })
}

const ownerGroup = (dialog: HTMLElement) => within(dialog).getByRole('group', { name: 'Propriétaire' })

afterEach(() => vi.unstubAllGlobals())

describe('Exposer : propriétaire repris de la source (ticket 83d5fc46)', () => {
  it('nouveau contrat : prérempli, envoyé tel quel', async () => {
    const posted = setup('application/APP-01')
    const dialog = await open()
    await waitFor(() => expect(ownerGroup(dialog)).toHaveTextContent('Application — Boutique en ligne'))
    expect(ownerGroup(dialog)).toHaveTextContent('Prérempli avec le propriétaire de la source')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exposer' }))
    await waitFor(() => expect(posted).toHaveLength(1))
    expect(posted[0]).toMatchObject({ create: true, owner: 'application/APP-01' })
  })

  it('nouveau contrat : vidé, aucun propriétaire', async () => {
    const posted = setup('application/APP-01')
    const dialog = await open()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Retirer le propriétaire' }))
    expect(ownerGroup(dialog)).toHaveTextContent('Aucun propriétaire')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exposer' }))
    await waitFor(() => expect(posted).toHaveLength(1))
    expect(posted[0]).toMatchObject({ owner: '' })
  })

  it('nouveau contrat : un autre objet choisi', async () => {
    const posted = setup('application/APP-01')
    const dialog = await open()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Changer' }))
    // Le groupe du propriétaire en place est ouvert d'office.
    await userEvent.click(within(dialog).getByRole('option', { name: 'APP-02 — Caisse' }))
    expect(ownerGroup(dialog)).toHaveTextContent('Application — Caisse')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exposer' }))
    await waitFor(() => expect(posted).toHaveLength(1))
    expect(posted[0]).toMatchObject({ owner: 'application/APP-02' })
  })

  it('sans lire la cartographie : la référence seule, rien d’autre à choisir', async () => {
    setup('application/APP-01', [], ['contrats:read', 'contrats:write'])
    const dialog = await open()
    await waitFor(() => expect(ownerGroup(dialog)).toHaveTextContent('application/APP-01'))
    expect(within(dialog).queryByRole('button', { name: 'Changer' })).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Retirer le propriétaire' })).toBeInTheDocument()
  })

  it('contrat existant sans propriétaire : annoncé ; avec un propriétaire : rien', async () => {
    const posted = setup('application/APP-01', [contract('PANIERS', 'Paniers'), contract('CAISSE', 'Caisse', 'application/APP-02')])
    const dialog = await open()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Un contrat existant' }))
    const contractChoice = within(dialog).getByLabelText('Contrat')
    await userEvent.selectOptions(contractChoice, 'PANIERS')
    await waitFor(() =>
      expect(within(dialog).getByRole('status')).toHaveTextContent('Propriétaire posé : Application — Boutique en ligne'),
    )
    expect(within(dialog).queryByRole('group', { name: 'Propriétaire' })).not.toBeInTheDocument()
    await userEvent.selectOptions(contractChoice, 'CAISSE')
    expect(within(dialog).queryByText(/Propriétaire posé/)).not.toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exposer' }))
    await waitFor(() => expect(posted).toHaveLength(1))
    expect(posted[0]).not.toHaveProperty('owner')
  })

  it('contrats existants : filtre par mots et par propriétaire (17/12/2026)', async () => {
    setup('', [
      contract('PANIERS', 'Paniers', 'application/APP-01'),
      contract('AVIS', 'Avis des lecteurs', 'application/APP-02'),
      contract('STOCKS', 'Stocks'),
    ])
    const dialog = await open()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Un contrat existant' }))
    const names = () => within(within(dialog).getByLabelText('Contrat')).getAllByRole('option').map((o) => o.textContent)
    expect(names()).toHaveLength(3)
    const owner = within(dialog).getByLabelText('Filtrer par propriétaire')
    await waitFor(() => expect(within(owner).getByRole('option', { name: 'Application — Caisse' })).toBeInTheDocument())
    await userEvent.selectOptions(owner, 'application/APP-02')
    expect(names()).toEqual(['Avis des lecteurs (AVIS)'])
    await userEvent.selectOptions(owner, '-')
    expect(names()).toEqual(['Stocks (STOCKS)'])
    await userEvent.selectOptions(owner, '*')
    const search = within(dialog).getByLabelText('Rechercher un contrat (nom, clé, propriétaire)')
    await userEvent.type(search, 'boutique | stocks')
    expect(names()).toEqual(['Paniers (PANIERS)', 'Stocks (STOCKS)'])
    await userEvent.clear(search)
    await userEvent.type(search, 'introuvable')
    expect(within(dialog).getByText('Aucun contrat ne correspond au filtre.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Exposer' })).toBeDisabled()
  })

  it('source sans propriétaire : rien de prérempli', async () => {
    setup('')
    const dialog = await open()
    await waitFor(() => expect(ownerGroup(dialog)).toHaveTextContent('Aucun propriétaire'))
    expect(ownerGroup(dialog)).not.toHaveTextContent('Prérempli')
  })
})
