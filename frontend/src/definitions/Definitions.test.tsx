import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DefinitionPage } from './DefinitionPage'
import { DefinitionsPage } from './DefinitionsPage'
import { definitionFilePage } from './paths'

// Section « Définitions » (epic b4ec4298, ticket 2b3be079) : liste, recherche, création,
// refus nommé, suppression confirmée, lecture seule sans le droit d'écrire.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({
    initial,
    editable = true,
    onChange,
    label,
  }: {
    initial: string
    editable?: boolean
    onChange?: (markdown: string) => void
    label: string
  }) {
    if (!editable) return <div aria-label={`lecture ${label}`}>{initial}</div>
    return <textarea aria-label={`éditeur ${label}`} defaultValue={initial} onChange={(e) => onChange?.(e.target.value)} />
  },
}))

const BASE = '/api/spaces/s1/branches/b1/definitions'

function summary(key: string, term: string, extra: Record<string, unknown> = {}) {
  return {
    key,
    term,
    synonyms: [],
    domain: '',
    owner: '',
    excerpt: '',
    path: `definitions/${key}.yaml`,
    problems: [],
    state: null,
    ...extra,
  }
}

const ACTIF = summary('client-actif', 'Client actif', {
  synonyms: ['client en activité'],
  domain: 'Ventes',
  owner: 'Direction commerciale',
  excerpt: 'Un client qui a commandé dans les douze derniers mois.',
})
const CA = summary('chiffre-affaires', "Chiffre d'affaires", { synonyms: ['CA'], domain: 'Finance', state: 'created' })
const LIST = [CA, ACTIF]

interface Options {
  capabilities?: string[]
  at?: string
  list?: unknown[]
  refuse?: { status: number; error: string; error_args: Record<string, unknown> }
}

function setup(options: Options = {}) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['definitions:read', 'definitions:write']
  const list = options.list ?? LIST
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let status = 200
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path.startsWith(BASE) && !path.startsWith(`${BASE}/`) && method === 'GET') {
        const params = new URL(path, 'http://t').searchParams
        const q = (params.get('q') ?? '').toLowerCase()
        const domain = params.get('domain') ?? ''
        const found = (list as { term: string; domain: string }[]).filter(
          (d) => (!q || d.term.toLowerCase().includes(q)) && (!domain || d.domain === domain),
        )
        body = { definitions: found, problems: [], domains: ['Finance', 'Ventes'].filter(() => list.length > 0), total: list.length }
      } else if (path === BASE && method === 'POST') {
        if (options.refuse) {
          status = options.refuse.status
          body = { error: options.refuse.error, error_args: options.refuse.error_args, detail: options.refuse.error }
        } else {
          const req = JSON.parse(String(init?.body)) as { key: string; term: string; text: string }
          body = { ...summary(req.key, req.term), text: req.text, state: 'created' }
        }
      } else if (path === `${BASE}/client-actif` && method === 'DELETE') {
        status = 204
        body = ''
      } else if (path === `${BASE}/client-actif`) {
        body = { ...ACTIF, text: 'Un client qui a commandé dans les douze derniers mois.' }
      }
      return Promise.resolve({
        ok: status < 400,
        status,
        text: () => Promise.resolve(body === '' ? '' : JSON.stringify(body)),
      })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[options.at ?? '/definitions']}>
        <Routes>
          <Route path="/definitions" element={<DefinitionsPage />} />
          <Route path="/definitions/nouvelle" element={<DefinitionPage />} />
          <Route path="/definitions/:key" element={<DefinitionPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Section Définitions — liste (ticket 2b3be079)', () => {
  it('les définitions triées par le serveur : terme, synonymes, domaine, extrait, responsable', async () => {
    setup()
    const table = await screen.findByRole('table', { name: 'Définitions' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows.map((r) => within(r).getByRole('link').textContent)).toEqual(["Chiffre d'affaires", 'Client actif'])
    const actif = rows[1]
    expect(within(actif).getByText('client en activité')).toBeInTheDocument()
    expect(within(actif).getByText('Ventes')).toBeInTheDocument()
    expect(within(actif).getByText('Direction commerciale')).toBeInTheDocument()
    expect(within(actif).getByText(/douze derniers mois/)).toBeInTheDocument()
    // Une définition créée dans le brouillon porte le badge « nouveau ».
    expect(within(rows[0]).getByText('nouveau')).toBeInTheDocument()
    expect(screen.getByText('2 définitions')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '+ Nouvelle définition' })).toHaveAttribute('href', '/definitions/nouvelle')
  })

  it('la recherche et le filtre par domaine interrogent le serveur', async () => {
    const calls = setup()
    await screen.findByRole('table', { name: 'Définitions' })
    await userEvent.type(screen.getByRole('searchbox', { name: /Rechercher un terme/ }), 'client')
    await waitFor(() => expect(screen.queryByRole('link', { name: "Chiffre d'affaires" })).not.toBeInTheDocument())
    expect(calls.some((c) => c.path === `${BASE}?q=client`)).toBe(true)
    await userEvent.clear(screen.getByRole('searchbox', { name: /Rechercher un terme/ }))
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Domaine' }), 'Finance')
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Client actif' })).not.toBeInTheDocument())
    expect(calls.some((c) => c.path === `${BASE}?domain=Finance`)).toBe(true)
    expect(screen.getByRole('link', { name: "Chiffre d'affaires" })).toBeInTheDocument()
  })

  it('une ligne cliquable ouvre la fiche', async () => {
    setup()
    const link = await screen.findByRole('link', { name: 'Client actif' })
    await userEvent.click(link.closest('tr')!.querySelector('td:nth-child(3)')!)
    expect(await screen.findByRole('heading', { level: 1, name: 'Client actif' })).toBeInTheDocument()
  })

  it('glossaire vide : un message et un lien de création', async () => {
    setup({ list: [] })
    expect(await screen.findByText(/Le glossaire est vide. Créez la première définition/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Créer la première définition' })).toHaveAttribute('href', '/definitions/nouvelle')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('sans le droit d’écrire : ni bouton de création ni lien vers la création', async () => {
    setup({ capabilities: ['definitions:read'] })
    await screen.findByRole('table', { name: 'Définitions' })
    expect(screen.queryByRole('link', { name: '+ Nouvelle définition' })).not.toBeInTheDocument()
  })
})

describe('Section Définitions — fiche (ticket 2b3be079)', () => {
  it('créer : le terme d’abord, la clé proposée depuis le terme, la définition et les synonymes envoyés', async () => {
    const calls = setup({ at: '/definitions/nouvelle' })
    await userEvent.type(await screen.findByLabelText('Terme'), 'Client actif')
    expect(screen.getByLabelText('Clé')).toHaveValue('client-actif')
    await userEvent.type(await screen.findByLabelText('éditeur Définition'), 'Un client qui commande.')
    await userEvent.type(screen.getByLabelText('Synonymes et abréviations'), 'client en activité{Enter}')
    expect(screen.getByRole('button', { name: 'Retirer « client en activité »' })).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Domaine'), 'Ventes')
    await userEvent.click(screen.getByRole('button', { name: 'Créer la définition' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    const post = calls.find((c) => c.method === 'POST')!
    expect(post.path).toBe(BASE)
    expect(JSON.parse(post.body!)).toEqual({
      key: 'client-actif',
      term: 'Client actif',
      text: 'Un client qui commande.',
      synonyms: ['client en activité'],
      domain: 'Ventes',
      owner: '',
    })
  })

  it('un terme déjà défini : le refus nomme la définition existante', async () => {
    setup({
      at: '/definitions/nouvelle',
      refuse: {
        status: 409,
        error: 'definition_term_duplicate',
        error_args: { key: 'client-actif-2', name: 'Client actif', other: 'Client actif', other_key: 'client-actif' },
      },
    })
    await userEvent.type(await screen.findByLabelText('Terme'), 'Client actif')
    await userEvent.type(await screen.findByLabelText('éditeur Définition'), 'Doublon.')
    await userEvent.click(screen.getByRole('button', { name: 'Créer la définition' }))
    expect(
      await screen.findByText('Le terme « Client actif » est déjà défini : voir la définition « Client actif » (client-actif).'),
    ).toBeInTheDocument()
  })

  it('la fiche en lecture, puis la suppression demande confirmation', async () => {
    const calls = setup({ at: '/definitions/client-actif' })
    expect(await screen.findByRole('heading', { level: 1, name: 'Client actif' })).toBeInTheDocument()
    expect(await screen.findByLabelText('lecture Définition')).toHaveTextContent('douze derniers mois')
    const details = screen.getByRole('region', { name: 'Synonymes, domaine et responsable' })
    expect(within(details).getByText('client en activité')).toBeInTheDocument()
    expect(within(details).getByText('Direction commerciale')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer' }))
    expect(screen.getByText('Supprimer cette définition de votre brouillon ?')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer la définition' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/client-actif`)).toBe(true))
  })

  it('modifier : la clé reste figée', async () => {
    setup({ at: '/definitions/client-actif' })
    await userEvent.click(await screen.findByRole('button', { name: 'Modifier' }))
    expect(screen.getByLabelText('Terme')).toHaveValue('Client actif')
    expect(screen.getByLabelText('Clé')).toHaveValue('client-actif')
    expect(screen.getByLabelText('Clé')).toBeDisabled()
  })

  it('sans le droit d’écrire : la fiche se lit, sans Modifier ni Supprimer', async () => {
    setup({ at: '/definitions/client-actif', capabilities: ['definitions:read'] })
    expect(await screen.findByRole('heading', { level: 1, name: 'Client actif' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Modifier' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
  })
})

describe('Section Définitions — chemins (ticket 2b3be079)', () => {
  it('un fichier de définition mène à sa fiche, un autre fichier à rien', () => {
    expect(definitionFilePage('definitions/client-actif.yaml')).toBe('/definitions/client-actif')
    expect(definitionFilePage('definitions/sous/client.yaml')).toBeNull()
    expect(definitionFilePage('contrats/x/contrat.yaml')).toBeNull()
  })
})
