import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RawExplorer } from './RawExplorer'
import { setCurrentWorkspace } from '../apiClient'

// Diagrammes PlantUML et Mermaid dans l'explorateur raw (ticket ee2949c2) : filtre
// « Type », vignettes, vue du diagramme, recherche dans l'index des documents.

vi.mock('../components/MarkdownEditor', () => ({
  default: ({ initial }: { initial: string }) => <pre>{initial}</pre>,
}))
vi.mock('../components/mermaidRender', () => ({
  renderMermaid: vi.fn(() => Promise.resolve('<svg data-testid="rendu-mermaid"></svg>')),
  renderErrorMessage: (err: unknown) => String(err),
}))

const SOURCE = { slug: 'app', label: 'Application', type: 'git', collected: true, objects: 1, documents: 0, last_collect: null }

const SEQUENCE = {
  path: 'docs/commande.mmd/1.mmd',
  origin: 'docs/commande.mmd',
  block: 1,
  format: 'mermaid',
  kind: 'sequence',
  title: 'Commande',
  elements: ['Client', 'API Commandes'],
  participants: [
    { id: 'C', label: 'Client', type: 'participant' },
    { id: 'API', label: 'API Commandes', type: 'participant' },
  ],
  error: '',
  error_detail: '',
}

const CLASSES = {
  path: 'docs/flux.puml/2.puml',
  origin: 'docs/flux.puml',
  block: 2,
  format: 'plantuml',
  kind: 'class',
  title: '',
  elements: ['Commande', 'Payable'],
  participants: [],
  error: 'diagram_unclosed',
  error_detail: 'line 1: @startuml without @enduml',
}

function body(u: URL): unknown {
  const p = u.pathname
  if (p === '/api/session') return { authenticated: true, capabilities: [] }
  if (p.endsWith('/sources'))
    return {
      sources: [
        {
          slug: 'app',
          ok: true,
          label: 'Application',
          type: 'git',
          connection: { slug: 'forge', label: 'Forge' },
          parameters: { repository: 'org/app', branch: 'main', parsers: ['plantuml', 'mermaid'] },
        },
      ],
    }
  if (p.endsWith('/raw-explorer')) return { sources: [SOURCE] }
  if (p.endsWith('/tree'))
    return { ...SOURCE, mode: 'origin', folders: [{ path: '', items: 1, files: 3 }, { path: 'docs', items: 3, files: 3 }] }
  if (p.endsWith('/folder')) {
    if ((u.searchParams.get('path') ?? '') === '')
      return { path: '', folders: [{ path: 'docs', items: 3, files: 3 }], objects: [], documents: [] }
    return {
      path: 'docs',
      folders: [],
      objects: [
        { file: 'order.schema.yaml', title: 'Order', kind: 'class', fields: 2, origin: 'src/Order.cs', parser: 'csharp', badges: [], visibility: 'public', visibility_source: '', excluded_by: '', tags: [] },
      ],
      documents: [],
      diagrams: [SEQUENCE, CLASSES],
    }
  }
  if (p.endsWith('/raw-explorer/diagrams')) {
    const q = (u.searchParams.get('q') ?? '').toLowerCase()
    const found = [SEQUENCE, CLASSES]
      .filter((d) => [d.title, ...d.elements].some((x) => x.toLowerCase().includes(q)))
      .map((d) => ({ ...d, source: 'app', participants: d.participants.map((x) => x.label) }))
    return { diagrams: found, total: found.length }
  }
  if (p.endsWith('/raw-explorer/search'))
    return { results: [], truncated: false, tree_counts: { app: {} }, facets: { tags: [], visibilities: [], kinds: [], badges: [] } }
  if (p.endsWith('/diagram')) return { ...SEQUENCE, text: 'sequenceDiagram\n  participant C as Client\n' }
  return {}
}

function mockApi() {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      calls.push(url)
      const payload = body(new URL(url, 'http://test'))
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(payload)) })
    }),
  )
  return calls
}

function Location() {
  return <output data-testid="loc">{useLocation().search}</output>
}

function renderExplorer(entry: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[entry]}>
        <RawExplorer spaceId="s1" branchId="b1" spaceName="Espace" />
        <Location />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  localStorage.clear()
  setCurrentWorkspace('s1', 'b1')
})
afterEach(() => vi.unstubAllGlobals())

describe('RawExplorer — diagrammes (ticket ee2949c2)', () => {
  it('vignettes par format et filtre « Type » Diagrammes PlantUML / Mermaid', async () => {
    mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=docs')
    expect(await screen.findByText('Diagrammes')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^MMD\s*Commande/ })).toBeInTheDocument()
    const puml = screen.getByRole('button', { name: /^PUML\s*flux\.puml #2/ })
    // Mal formé : signalé sur la vignette.
    expect(within(puml).getByText('Mal formé')).toBeInTheDocument()
    const select = screen.getByRole('combobox', { name: 'Type' })
    expect(within(select).getByRole('option', { name: 'Diagrammes PlantUML' })).toBeInTheDocument()
    await user.selectOptions(select, 'mermaid')
    expect(screen.getByTestId('loc').textContent).toContain('ffamily=mermaid')
    expect(screen.getByRole('button', { name: /^MMD\s*Commande/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^PUML/ })).not.toBeInTheDocument()
    expect(screen.queryByText('Order')).not.toBeInTheDocument()
    await user.selectOptions(select, 'plantuml')
    expect(screen.getByRole('button', { name: /^PUML/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^MMD/ })).not.toBeInTheDocument()
    await user.selectOptions(select, 'schema')
    expect(screen.queryByText('Diagrammes')).not.toBeInTheDocument()
    expect(screen.getByText('Order')).toBeInTheDocument()
  })

  it('un clic ouvre la vue du diagramme : rendu, participants, retour', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app&path=docs')
    await user.click(await screen.findByRole('button', { name: /^MMD\s*Commande/ }))
    expect(screen.getByTestId('loc').textContent).toContain('open=docs%2Fcommande.mmd%2F1.mmd')
    expect(await screen.findByTestId('rendu-mermaid')).toBeInTheDocument()
    expect(calls.some((u) => u.includes('/raw-explorer/app/diagram?path=docs%2Fcommande.mmd%2F1.mmd'))).toBe(true)
    const participants = screen.getByRole('list', { name: 'Participants de la séquence' })
    expect(within(participants).getByText('API Commandes')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Retour aux vignettes/ }))
    expect(screen.getByTestId('loc').textContent).not.toContain('open=')
    expect(await screen.findByText('Diagrammes')).toBeInTheDocument()
  })

  it('la recherche trouve un diagramme par le nom d’un participant (index des documents)', async () => {
    const calls = mockApi()
    const user = userEvent.setup()
    renderExplorer('/sources?tab=raw&source=app')
    await user.type(await screen.findByLabelText('Rechercher un objet'), 'api commandes')
    expect(await screen.findByText(/1 diagramme\(s\) trouvé\(s\)/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^MMD\s*Commande/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^PUML/ })).not.toBeInTheDocument()
    const search = calls.find((u) => u.includes('/raw-explorer/diagrams?'))
    expect(search).toContain('q=api+commandes')
    expect(search).toContain('source=app')
    await user.click(screen.getByRole('button', { name: /^MMD\s*Commande/ }))
    const loc = screen.getByTestId('loc').textContent ?? ''
    expect(loc).toContain('open=docs%2Fcommande.mmd%2F1.mmd')
    expect(loc).toContain('path=docs')
  })
})
