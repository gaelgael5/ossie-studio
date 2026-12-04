import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ContratPage } from '../contrats/ContratPage'
import { DocumentationPage } from './DocumentationPage'

// Retour à l'endroit d'origine, de bout en bout (ticket 0a5b6031) : de la Documentation
// vers la fiche d'un contrat, et retour — filtres, sélection et dépliage retrouvés.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
vi.mock('../components/MarkdownEditor', () => ({
  default: function FakeEditor({ initial, label }: { initial: string; label: string }) {
    return <div aria-label={`lecture ${label}`}>{initial}</div>
  },
}))

const API = '/api/spaces/s1/branches/b1'

const TREE = {
  directories: [
    { id: 'architecture', parent: '', slug: 'architecture', title: 'Architecture', state: null },
    { id: 'vide', parent: '', slug: 'vide', title: 'Vide', state: null },
  ],
  documents: [
    {
      id: 'architecture/principes',
      directory: 'architecture',
      slug: 'principes',
      nature: 'local',
      title: 'Principes',
      path: 'documentation/architecture/principes.md',
      files: ['documentation/architecture/principes.md'],
      readonly: false,
      problems: [],
      state: null,
    },
  ],
  problems: [],
  contracts: [
    {
      key: 'CTR-COMMANDES',
      name: 'Commandes',
      documents: [
        { key: 'authentification', subject: 'S’authentifier', nature: 'local', source: '', path: '', available: true },
        { key: 'guide', subject: 'Guide', nature: 'raw_copy', source: 'crm', path: 'guides/crm.md', available: true },
      ],
    },
  ],
}

const CONTRACT = {
  key: 'CTR-COMMANDES',
  name: 'Commandes',
  format: 'openapi',
  path: 'contrats/ctr-commandes/contrat.yaml',
  versions_deposited: 0,
  versions_raw: 0,
  versions_signaled: 0,
  documents: 2,
  problems: [],
  state: null,
  operations: [],
  flows: [],
  tags: [],
  tag_vocabulary: [],
  flow_count: 0,
  versions: [],
  document_list: [
    { key: 'authentification', subject: 'S’authentifier', version: '', origin: 'written', source: '', path: '', available: true, problems: [] },
    { key: 'guide', subject: 'Guide', version: '', origin: 'raw', source: 'crm', path: 'guides/crm.md', available: true, problems: [] },
  ],
}

function Where() {
  const location = useLocation()
  return <output aria-label="adresse">{location.pathname + location.search}</output>
}

function setup(at: string, options: { contracts?: unknown[] } = {}) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['documentation:read', 'documentation:write', 'contrats:read'] }
      else if (path === `${API}/documentation`) body = { ...TREE, contracts: options.contracts ?? TREE.contracts }
      else if (path === `${API}/contrats/CTR-COMMANDES`) body = CONTRACT
      else if (path.startsWith(`${API}/contrats/CTR-COMMANDES/documents/`)) {
        const key = path.slice(path.lastIndexOf('/') + 1)
        const raw = key === 'guide'
        body = {
          key,
          subject: raw ? 'Guide' : 'S’authentifier',
          version: '',
          origin: raw ? 'raw' : 'written',
          source: raw ? 'crm' : '',
          path: raw ? 'guides/crm.md' : '',
          editable: !raw,
          available: true,
          text: `# Texte de ${key}\n`,
        }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          <Route path="/documentation" element={<DocumentationPage />} />
          <Route path="/contrats/:key" element={<ContratPage />} />
          <Route path="/contrats" element={<p>liste des contrats</p>} />
        </Routes>
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const address = () => screen.getByRole('status', { name: 'adresse' }).textContent
const tree = () => screen.findByRole('tree', { name: 'Arborescence de la documentation' })
const item = async (name: RegExp) => within(await tree()).getByRole('treeitem', { name })

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Retour à l’origine — de la Documentation à un contrat (ticket 0a5b6031)', () => {
  it('filtre « copie de raw », ouverture d’un contrat, retour : même filtre, même document, même dépliage', async () => {
    setup('/documentation')
    // Un filtre, un répertoire replié, un document choisi.
    await userEvent.click(await screen.findByRole('button', { name: 'Copies' }))
    await userEvent.click(within(await item(/^Guide \(/)).getByText('Guide'))
    expect(await screen.findByLabelText('lecture Guide')).toBeInTheDocument()
    const origin = address()
    expect(origin).toBe('/documentation?nature=raw_copy&doc=%40contrats%2FCTR-COMMANDES%2Fguide')
    // Ouvrir le contrat : son écran sait d'où l'on vient.
    await userEvent.click(screen.getByRole('link', { name: 'Ouvrir le contrat' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Commandes' })).toBeInTheDocument()
    expect(address()).toBe(`/contrats/CTR-COMMANDES?document=guide&retour=${encodeURIComponent(origin!)}`)
    // Le retour ramène à la Documentation, vue retrouvée.
    await userEvent.click(screen.getByRole('link', { name: '← Documentation' }))
    expect(address()).toBe(origin)
    expect(await screen.findByRole('button', { name: 'Copies' })).toHaveAttribute('aria-pressed', 'true')
    expect(await item(/^Guide \(/)).toHaveAttribute('aria-selected', 'true')
    expect(within(screen.getByRole('tree')).queryByRole('treeitem', { name: /^S’authentifier/ })).not.toBeInTheDocument()
    expect(await screen.findByLabelText('lecture Guide')).toBeInTheDocument()
  })

  it('après un rechargement de la page sur le contrat, le retour fonctionne de la même façon', async () => {
    const origin = '/documentation?doc=%40contrats%2FCTR-COMMANDES%2Fguide&nature=raw_copy&replie=architecture'
    setup(`/contrats/CTR-COMMANDES?document=guide&retour=${encodeURIComponent(origin)}`)
    expect(await screen.findByRole('heading', { level: 1, name: 'Commandes' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: '← Documentation' }))
    expect(address()).toBe(origin)
    expect(await item(/^Guide \(/)).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('button', { name: 'Copies' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('un contrat ouvert depuis son menu garde son retour habituel', async () => {
    setup('/contrats/CTR-COMMANDES')
    expect(await screen.findByRole('heading', { level: 1, name: 'Commandes' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /←/ })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: 'Contrats' }))
    expect(address()).toBe('/contrats')
  })

  it('une origine qui ne mène plus nulle part ramène au niveau parent, sans erreur', async () => {
    // Le document du contrat a été retiré entre-temps : seul « S’authentifier » reste.
    const left = [{ ...TREE.contracts[0], documents: [TREE.contracts[0].documents[0]] }]
    const origin = '/documentation?doc=%40contrats%2FCTR-COMMANDES%2Fguide'
    setup(`/contrats/CTR-COMMANDES?retour=${encodeURIComponent(origin)}`, { contracts: left })
    await userEvent.click(await screen.findByRole('link', { name: '← Documentation' }))
    expect(await screen.findByText(/« @contrats\/CTR-COMMANDES\/guide » n’existe plus/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Commandes' })).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
  })

  it('le répertoire d’un contrat mène aussi au contrat, avec le retour', async () => {
    setup('/documentation?dir=@contrats/CTR-COMMANDES&q=comm')
    await userEvent.click(await screen.findByRole('link', { name: 'Ouvrir le contrat' }))
    expect(await screen.findByRole('link', { name: '← Documentation' })).toHaveAttribute(
      'href',
      '/documentation?dir=@contrats/CTR-COMMANDES&q=comm',
    )
  })
})
