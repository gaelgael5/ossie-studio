import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { ContratDetail } from '../apiClient'
import { ContractOwnerSection } from './ContractOwnerSection'

// Ticket 1ec36a9e (epic 7eb448d6) : propriétaire d'un contrat = un objet de la cartographie.
// Ticket de0043eb (epic 672f74a7) : seulement d'un type « associable aux sources ».

const BASE = '/api/spaces/s1/branches/b1'

function contract(owner: string | null): ContratDetail {
  return {
    key: 'CTR-A', name: 'A', format: 'openapi', domain: 'ventes', path: 'contrats/ventes.ctr-a.contrat.yaml',
    versions_deposited: 0, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [], state: null,
    tags: [], tag_vocabulary: [], owner,
    versions: [], document_list: [], operations: [], flows: [],
  }
}

const object = (key: string, type: string, type_title: string, name: string, is_relation = false) => ({
  key, type, ref: `${type}/${key}`, type_title, archimate: '', name, excerpt: '', properties: [], relations: 0,
  is_relation, source: null, target: null, path: '', dates: null, state: null,
})
const OWNER = {
  ...object('APP-01', 'application', 'Application', 'Portail client'),
  archimate: 'ApplicationComponent',
  excerpt: 'Le portail des clients professionnels',
  properties: [{ name: 'Éditeur', value: 'Maison' }],
  tags: ['critique'],
  relations: 3,
}
const OBJECTS = [
  OWNER,
  object('PRC-01', 'processus', 'Processus', 'Vente'),
  object('REL-01', 'flux', 'Flux', 'Une relation', true),
]

const TYPES = [
  { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', source_owner: true },
  { slug: 'processus', title: 'Processus', archimate: 'BusinessProcess', source_owner: false },
]

function setup(
  owner: string | null,
  capabilities = ['contrats:write', 'cartographie:read'],
  editable = true,
  types: { slug: string; source_owner: boolean }[] = TYPES,
) {
  const puts: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === `${BASE}/cartographie/objets`) body = { readonly: false, objects: OBJECTS }
      else if (path === `${BASE}/cartographie/types`) body = { readonly: false, types }
      else if (path === `${BASE}/cartographie/catalogue`)
        body = { types: [{ name: 'ApplicationComponent', label: 'Composant applicatif', icon: '<svg data-testid="icone-app"></svg>' }], relations: [] }
      else if (path === `${BASE}/contrats/CTR-A/proprietaire` && init?.method === 'PUT') {
        const sent = JSON.parse(String(init.body)) as { owner: string | null }
        puts.push(sent)
        body = contract(sent.owner)
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ContractOwnerSection spaceId="s1" branchId="b1" contract={contract(owner)} editable={editable} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('Propriétaire d’un contrat', () => {
  it('choisit un objet dans le sélecteur groupé par type (relations exclues)', async () => {
    const puts = setup(null)
    const user = userEvent.setup()
    // Sans propriétaire : une carte en pointillés à cliquer, comme « + Nouveau » des vignettes.
    await user.click(screen.getByRole('button', { name: '+ Choisir un propriétaire' }))
    await user.click(await screen.findByRole('button', { name: /Application/ }))
    expect(screen.queryByRole('button', { name: /Flux/ })).toBeNull()
    // Processus n'est pas associable aux sources : ses objets ne sont pas proposés.
    expect(screen.queryByRole('button', { name: /Processus/ })).toBeNull()
    await user.click(screen.getByRole('option', { name: 'APP-01 — Portail client' }))
    await waitFor(() => expect(puts).toEqual([{ owner: 'application/APP-01' }]))
  })

  it('montre l’objet en vignette de la cartographie, ouvre sa fiche, et retire', async () => {
    const puts = setup('application/APP-01')
    // Même vignette que l'onglet Objets : nom, type, clé, extrait, tags, propriétés, relations.
    const link = await screen.findByRole('link', { name: 'Portail client' })
    expect(link).toHaveAttribute('href', '/cartographie/objets/application/APP-01')
    expect(screen.getByRole('heading', { name: 'Portail client' })).toBeInTheDocument()
    expect(screen.getByText('Application')).toBeInTheDocument()
    expect(screen.getByText('APP-01')).toBeInTheDocument()
    expect(screen.getByText('Le portail des clients professionnels')).toBeInTheDocument()
    expect(screen.getByText('Maison')).toBeInTheDocument()
    expect(screen.getByText(/critique/)).toBeInTheDocument()
    expect(await screen.findByTestId('icone-app')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Relier/ })).toBeNull()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retirer le propriétaire' }))
    await waitFor(() => expect(puts).toEqual([{ owner: null }]))
  })

  it('sans propriétaire et en lecture seule : le texte, sans carte d’ajout', () => {
    setup(null, ['cartographie:read'], false)
    expect(screen.getByText('Aucun propriétaire : choisissez un objet de la cartographie.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Choisir un propriétaire/ })).toBeNull()
  })

  it('objet disparu de la cartographie : signalé, la référence citée', async () => {
    setup('application/APP-99')
    expect(await screen.findByText(/Propriétaire introuvable \(application\/APP-99\)/)).toBeInTheDocument()
  })

  it('propriétaire d’un type qui n’est plus associable : signalé, gardé', async () => {
    const puts = setup('processus/PRC-01')
    expect(
      await screen.findByText('Le type de ce propriétaire (Processus) n’est plus associable aux sources : il est gardé, mais ne pourrait plus être choisi.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Vente' })).toBeInTheDocument()
    expect(puts).toEqual([])
  })

  it('aucun type associable : la section le dit et renvoie aux types', async () => {
    setup(null, ['contrats:write', 'cartographie:read', 'cartographie:write'], true, [{ slug: 'processus', source_owner: false }])
    expect(await screen.findByText(/Aucun type de la cartographie n’est associable aux sources/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Associable aux sources/ })).toHaveAttribute('href', '/cartographie/types')
    expect(screen.queryByRole('button', { name: /Choisir un propriétaire/ })).toBeNull()
  })

  it('aucun type associable, sans le droit de modifier les types : le message sans lien', async () => {
    setup(null, ['contrats:write', 'cartographie:read'], true, [])
    expect(await screen.findByText(/Aucun type de la cartographie n’est associable aux sources/)).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('sans le droit de lire la cartographie : la référence seule, sans signalement', async () => {
    setup('application/APP-01', ['contrats:write'])
    expect(await screen.findByText('application/APP-01')).toBeInTheDocument()
    expect(screen.queryByText(/introuvable/)).toBeNull()
  })
})
