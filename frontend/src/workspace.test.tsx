import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useState } from 'react'
import { api } from './apiClient'
import { GovernanceRemount } from './components/GovernanceFrame'
import { WorkspaceProvider, useWorkspace } from './workspace'

// Un lien vers un document porte son espace (`?espace=<slug>`, 08/12/2026) : appliqué à
// l'ouverture, puis retiré de l'adresse.

function Probe() {
  const { spaceId } = useWorkspace()
  const location = useLocation()
  return <p>{`${spaceId ?? '-'} ${location.pathname}${location.search}`}</p>
}

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

describe('WorkspaceProvider', () => {
  it('?espace=<slug> choisit l’espace puis disparaît de l’adresse', async () => {
    localStorage.setItem('ossie.space', 's1')
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        let body: unknown = {}
        if (url === '/api/session') body = { authenticated: true, capabilities: [] }
        else if (url === '/api/spaces')
          body = {
            spaces: [
              { id: 's1', name: 'Un', slug: 'un' },
              { id: 's2', name: 'Carto pickup', slug: 'carto-pickup' },
            ],
          }
        else if (url.startsWith('/api/spaces/')) body = { branches: [], viewed_branch_id: null }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/themes/perimetre?espace=carto-pickup&x=1']}>
          <WorkspaceProvider>
            <Probe />
          </WorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(screen.getByText('s2 /themes/perimetre?x=1')).toBeInTheDocument())
  })
})

// --- La gouvernance suit la branche et l'espace affichés (ticket b36c6970) ---------------
// Les appels « /api/governance/… » ne reçoivent ni espace ni branche : ils visent ceux que
// le fournisseur a posés (`setCurrentWorkspace`). Une lecture lancée par une page au
// moment où la branche change doit donc déjà les connaître.

const GOVERNANCE_KEYS = ['tag-rules', 'classification-rules', 'relation-profiles'] as const

/** Comme les trois pages de gouvernance : une clé par espace et branche, une lecture par
 * le chemin de gouvernance. Chaque lecture affiche l'adresse qui lui a répondu. */
function Governance() {
  const ws = useWorkspace()
  const where = [ws.spaceId, ws.branchId]
  const reads = [
    useQuery({ queryKey: ['tag-rules', ...where], queryFn: api.listTagRules }),
    useQuery({ queryKey: ['classification-rules', ...where], queryFn: api.listClassificationRules }),
    useQuery({ queryKey: ['relation-profiles', ...where], queryFn: api.listRelationProfiles }),
  ]
  return (
    <>
      <p data-testid="where">{`${ws.spaceId}/${ws.branchId}`}</p>
      {reads.map((read, i) => (
        <p key={GOVERNANCE_KEYS[i]} data-testid={GOVERNANCE_KEYS[i]}>
          {(read.data as { read_from?: string } | undefined)?.read_from ?? '-'}
        </p>
      ))}
      <button type="button" onClick={() => ws.setSpace('s2')}>
        autre espace
      </button>
    </>
  )
}

/** Deux espaces ; `viewed` : la branche regardée côté serveur, par espace (modifiable en
 * cours de test). Rend les adresses appelées, méthode comprise. */
function stubServer(viewed: Record<string, string>) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${url}`)
      let body: unknown = {}
      if (url === '/api/session') body = { authenticated: true, capabilities: [] }
      else if (url === '/api/spaces')
        body = {
          spaces: [
            { id: 's1', name: 'Un', slug: 'un' },
            { id: 's2', name: 'Deux', slug: 'deux' },
          ],
        }
      else if (url === '/api/spaces/s1/branches')
        body = {
          branches: [
            { id: 'b1', label: 'main' },
            { id: 'b2', label: 'recette' },
          ],
          viewed_branch_id: viewed.s1,
        }
      else if (url === '/api/spaces/s2/branches')
        body = { branches: [{ id: 'c1', label: 'main' }], viewed_branch_id: viewed.s2 }
      else if (url.includes('/governance/')) body = { read_from: url }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return calls
}

function renderGovernance(client: QueryClient) {
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/governance/tag-rules']}>
        <WorkspaceProvider>
          <Governance />
        </WorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const governanceUrl = (space: string, branch: string, key: string) =>
  `/api/spaces/${space}/branches/${branch}/governance/${key}`

/** Les trois lectures affichées viennent de cette branche, et c'est bien leur réponse qui
 * est rangée sous la clé de cette branche. */
async function expectReadFrom(client: QueryClient, space: string, branch: string) {
  for (const key of GOVERNANCE_KEYS) {
    await waitFor(() => expect(screen.getByTestId(key)).toHaveTextContent(governanceUrl(space, branch, key)))
    expect(client.getQueryData([key, space, branch])).toEqual({ read_from: governanceUrl(space, branch, key) })
  }
}

describe('WorkspaceProvider : la gouvernance suit la branche et l’espace affichés (b36c6970)', () => {
  it('au chargement, la branche regardée du serveur n’est pas la branche mémorisée : les règles sont lues sur celle affichée', async () => {
    localStorage.setItem('ossie.space', 's1')
    localStorage.setItem('ossie.branch', 'b1')
    const calls = stubServer({ s1: 'b2', s2: 'c1' })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    renderGovernance(client)
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('s1/b2'))
    await expectReadFrom(client, 's1', 'b2')
    // Premier rendu, avant tout effet : l'espace de travail vient du navigateur.
    const governance = calls.filter((c) => c.includes('/governance/'))
    expect(governance.slice(0, 3)).toEqual(GOVERNANCE_KEYS.map((key) => `GET ${governanceUrl('s1', 'b1', key)}`))
    expect(governance.slice(3)).toEqual(GOVERNANCE_KEYS.map((key) => `GET ${governanceUrl('s1', 'b2', key)}`))
  })

  it('page ouverte, la branche regardée passe de main à recette sans rechargement : les règles sont celles de recette', async () => {
    localStorage.setItem('ossie.space', 's1')
    localStorage.setItem('ossie.branch', 'b1')
    const viewed = { s1: 'b1', s2: 'c1' }
    stubServer(viewed)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    renderGovernance(client)
    await expectReadFrom(client, 's1', 'b1')
    // Un autre onglet change la branche regardée ; la liste des branches est relue (au
    // retour du focus dans l'application).
    viewed.s1 = 'b2'
    await act(() => client.invalidateQueries({ queryKey: ['branches'] }))
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('s1/b2'))
    await expectReadFrom(client, 's1', 'b2')
    // Les réponses de main restent rangées sous main.
    for (const key of GOVERNANCE_KEYS)
      expect(client.getQueryData([key, 's1', 'b1'])).toEqual({ read_from: governanceUrl('s1', 'b1', key) })
  })

  it('changement d’espace : aucune lecture vers l’ancien espace, et pas d’attente d’une lecture en échec', async () => {
    localStorage.setItem('ossie.space', 's1')
    localStorage.setItem('ossie.branch', 'b1')
    const calls = stubServer({ s1: 'b1', s2: 'c1' })
    // Les réglages de l'application (`main.tsx`) : une lecture en échec n'est rejouée
    // qu'une seconde plus tard.
    const client = new QueryClient()
    const user = userEvent.setup()
    renderGovernance(client)
    await expectReadFrom(client, 's1', 'b1')
    const before = calls.length
    await user.click(screen.getByRole('button', { name: 'autre espace' }))
    // Bien avant la seconde d'attente d'une lecture rejouée.
    await waitFor(
      () => expect(screen.getByTestId('tag-rules')).toHaveTextContent(governanceUrl('s2', 'c1', 'tag-rules')),
      { timeout: 600 },
    )
    await expectReadFrom(client, 's2', 'c1')
    const governance = calls.slice(before).filter((c) => c.includes('/governance/'))
    expect(governance.sort()).toEqual(GOVERNANCE_KEYS.map((key) => `GET ${governanceUrl('s2', 'c1', key)}`).sort())
    client.clear()
  })

  it('un autre onglet change l’espace mémorisé par le navigateur : cet onglet écrit toujours dans sa branche', async () => {
    localStorage.setItem('ossie.space', 's1')
    localStorage.setItem('ossie.branch', 'b1')
    const calls = stubServer({ s1: 'b1', s2: 'c1' })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    renderGovernance(client)
    await expectReadFrom(client, 's1', 'b1')
    // Le stockage local est partagé entre onglets : il ne dit pas où CET onglet travaille.
    localStorage.setItem('ossie.space', 's2')
    localStorage.setItem('ossie.branch', 'c1')
    await api.deleteTagRule('ctrl')
    expect(calls.at(-1)).toBe(`DELETE ${governanceUrl('s1', 'b1', 'tag-rules')}/ctrl`)
  })
})

// --- Changer d'espace remet la gouvernance à neuf (ticket d0ed537b) ------------------------

/** Les deux lectures sans espace dans leur clé, comme dans les pages : usages des tags
 * (Gouvernance › Tags) et valeurs invalides ; et un formulaire en cours. */
function GovernanceForm() {
  const [text, setText] = useState('')
  useQuery({ queryKey: ['governed-tag-usages'], queryFn: api.governedTagUsages })
  useQuery({ queryKey: ['invalidClassifications'], queryFn: api.listInvalidClassifications })
  return <input aria-label="saisie" value={text} onChange={(e) => setText(e.target.value)} />
}

function SpaceSwitch() {
  const ws = useWorkspace()
  return (
    <button type="button" onClick={() => ws.setSpace('s2')}>
      autre espace
    </button>
  )
}

describe('WorkspaceProvider : changer d’espace remet la gouvernance à neuf (d0ed537b)', () => {
  function renderForm(client: QueryClient) {
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/governance/tags']}>
          <WorkspaceProvider>
            <SpaceSwitch />
            <GovernanceRemount>
              <GovernanceForm />
            </GovernanceRemount>
          </WorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('usages des tags et valeurs invalides relus dans le nouvel espace ; le formulaire est refermé', async () => {
    localStorage.setItem('ossie.space', 's1')
    localStorage.setItem('ossie.branch', 'b1')
    const calls = stubServer({ s1: 'b1', s2: 'c1' })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const user = userEvent.setup()
    renderForm(client)
    await waitFor(() => expect(calls).toContain(`GET ${governanceUrl('s1', 'b1', 'classifications/invalid-values')}`))
    await user.type(screen.getByLabelText('saisie'), 'règle de Ventes')
    await user.click(screen.getByRole('button', { name: 'autre espace' }))
    await waitFor(() => {
      expect(calls).toContain(`GET ${governanceUrl('s2', 'c1', 'tags/usages')}`)
      expect(calls).toContain(`GET ${governanceUrl('s2', 'c1', 'classifications/invalid-values')}`)
    })
    expect(screen.getByLabelText('saisie')).toHaveValue('')
  })

  it('sans changement d’espace, la saisie survit à une relecture des données', async () => {
    localStorage.setItem('ossie.space', 's1')
    localStorage.setItem('ossie.branch', 'b1')
    stubServer({ s1: 'b1', s2: 'c1' })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const user = userEvent.setup()
    renderForm(client)
    await user.type(screen.getByLabelText('saisie'), 'en cours')
    await act(() => client.invalidateQueries())
    expect(screen.getByLabelText('saisie')).toHaveValue('en cours')
  })
})
