import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useParams } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { RawDiagramPage } from './RawDiagramPage'
import { chooseDetail } from '../cartographie/detailPickerTesting'
import { proposedSequenceName } from '../cartographie/RawSequencePicker'

// « Exposer dans la carto » (Gael, 19/12/2026) : depuis l'écran d'un diagramme de séquence
// collecté, choisir un domaine, puis poser le nom, la clé et l'objet détaillé ; la séquence
// importée garde son origine et l'écran du diagramme la montre « Exposé · <clé> ».

vi.mock('../components/mermaidRender', () => ({
  renderMermaid: vi.fn(() => Promise.resolve({ svg: '<svg></svg>' })),
  renderErrorMessage: (err: unknown) => String(err),
}))

const BASE = '/api/spaces/s1/branches/b1'
const CARTO = `${BASE}/cartographie`
const COPY = 'docs/commande.mmd/1.mmd'
const TEXT = 'sequenceDiagram\n  participant C as Client\n  participant API as API Commandes\n  C->>API: POST /commandes\n'

const DIAGRAM = {
  path: COPY,
  origin: 'docs/commande.mmd',
  block: 1,
  format: 'mermaid',
  kind: 'sequence',
  title: 'Passage de commande',
  elements: ['Client', 'API Commandes'],
  participants: [
    { id: 'C', label: 'Client', type: 'participant' },
    { id: 'API', label: 'API Commandes', type: 'participant' },
  ],
  error: '',
  error_detail: '',
  text: TEXT,
}

const OBJECTS = [
  { key: 'INT-COMMANDE', name: 'Commande en ligne', archimate: 'BusinessInteraction', details: ['sequence'], type: 'interaction' },
].map((o) => ({ ...o, ref: `${o.type}/${o.key}`, type_title: 'T', excerpt: '', properties: [], relations: 0, is_relation: false, source: null, target: null, path: 'p', dates: null, state: null }))

const DOMAINS = [
  { slug: 'ventes', label: 'Ventes', description: 'Vente en ligne', path: 'p', counts: { carto_modele: 0, sequence: 2, processus: 0, decision: 0 } },
  { slug: 'stock', label: 'Stock', description: '', path: 'p', counts: { carto_modele: 0, sequence: 0, processus: 0, decision: 0 } },
]

function SequenceScreen() {
  const { key } = useParams()
  return <h1>{`Séquence ${key}`}</h1>
}

function setup(options: { capabilities?: string[]; sequences?: unknown[]; diagram?: Record<string, unknown> } = {}) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['sources:read', 'cartographie:read', 'cartographie:write']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path.startsWith(`${BASE}/raw-explorer/app/diagram`)) body = options.diagram ?? DIAGRAM
      else if (path === `${CARTO}/objets`) body = { readonly: false, objects: OBJECTS }
      else if (path === `${CARTO}/sequences` && method === 'GET') body = { sequences: options.sequences ?? [] }
      else if (path === `${CARTO}/domaines`) body = { domains: DOMAINS, problems: [] }
      else if (path === `${CARTO}/sequences/verifier`) {
        // Comme le serveur : le nom proposé, et la clé qui en découle.
        const name = (JSON.parse(String(init?.body)) as { name?: string }).name ?? ''
        body = { valid: true, error: null, name, suggested_key: `SEQ-${name.toUpperCase().replace(/[^A-Z0-9]+/g, '-')}` }
      }
      else if (path === `${CARTO}/sequences/importer`) {
        const req = JSON.parse(String(init?.body)) as { key: string; name: string }
        body = { key: req.key, name: req.name, revision: 'draft:1' }
      } else if (path === `${CARTO}/domaines/-/rattachement`) body = { domains: DOMAINS, problems: [], revision: 'draft:2' }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/raw']}>
        <Routes>
          <Route path="/raw" element={<RawDiagramPage spaceId="s1" branchId="b1" slug="app" path={COPY} onBack={() => undefined} />} />
          <Route path="/cartographie/sequences/:key" element={<SequenceScreen />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Exposer une séquence collectée dans la carto', () => {
  it('choisir un domaine, poser nom, clé et objet détaillé, puis importer et ranger', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Exposer dans la carto' }))
    const domains = screen.getByRole('dialog', { name: 'Choisir un domaine de la cartographie' })
    await user.click(await within(domains).findByRole('option', { name: /Ventes/ }))
    const dialog = screen.getByRole('dialog', { name: 'Exposer dans la carto' })
    // Le diagramme est chargé d'emblée : pas de choix de provenance.
    expect(within(dialog).queryByRole('group', { name: 'Importer depuis' })).not.toBeInTheDocument()
    expect(within(dialog).getByText('app / docs/commande.mmd')).toBeInTheDocument()
    expect(within(dialog).getByText('Il sera rangé dans le domaine « Ventes ».')).toBeInTheDocument()
    await waitFor(() => expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-PASSAGE-DE-COMMANDE'))
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('Passage de commande')
    await user.clear(within(dialog).getByLabelText('Nom'))
    await user.type(within(dialog).getByLabelText('Nom'), 'Commande en ligne')
    await chooseDetail(user, dialog, 'Objet détaillé', 'interaction/INT-COMMANDE')
    await user.click(within(dialog).getByRole('button', { name: 'Exposer et ouvrir' }))
    await screen.findByRole('heading', { name: 'Séquence SEQ-PASSAGE-DE-COMMANDE' })
    const imported = calls.find((c) => c.path === `${CARTO}/sequences/importer`)
    expect(JSON.parse(String(imported?.body))).toEqual({
      key: 'SEQ-PASSAGE-DE-COMMANDE',
      name: 'Commande en ligne',
      detail_of: 'interaction/INT-COMMANDE',
      content: TEXT,
      origin: { source: 'app', path: COPY },
    })
    const placed = calls.find((c) => c.path === `${CARTO}/domaines/-/rattachement`)
    expect(JSON.parse(String(placed?.body))).toEqual({ type: 'sequence', id: 'SEQ-PASSAGE-DE-COMMANDE', domain: 'ventes' })
  })

  it('sans titre : le nom proposé est le fichier sans extension, tirets changés en espaces ; la clé est sous le nom', async () => {
    const calls = setup({ diagram: { ...DIAGRAM, title: '', origin: 'docs/admin-ouvrir-caisse.mmd' } })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Exposer dans la carto' }))
    await user.click(await screen.findByRole('option', { name: /Ventes/ }))
    const dialog = screen.getByRole('dialog', { name: 'Exposer dans la carto' })
    // Le fichier reste montré tel quel ; c'est le nom proposé qui change.
    expect(within(dialog).getByText('admin-ouvrir-caisse.mmd')).toBeInTheDocument()
    await waitFor(() => expect(within(dialog).getByLabelText('Nom')).toHaveValue('admin ouvrir caisse'))
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('SEQ-ADMIN-OUVRIR-CAISSE')
    const checked = calls.find((c) => c.path === `${CARTO}/sequences/verifier`)
    expect(JSON.parse(String(checked?.body)).name).toBe('admin ouvrir caisse')
    const name = within(dialog).getByLabelText('Nom')
    const key = within(dialog).getByLabelText('Clé')
    expect(name.compareDocumentPosition(key) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('une clé refusée met le champ en évidence et bloque l’import', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Exposer dans la carto' }))
    await user.click(await screen.findByRole('option', { name: /Ventes/ }))
    const dialog = screen.getByRole('dialog', { name: 'Exposer dans la carto' })
    const key = await within(dialog).findByLabelText('Clé')
    await waitFor(() => expect(key).toHaveValue('SEQ-PASSAGE-DE-COMMANDE'))
    expect(key).toHaveAttribute('aria-invalid', 'false')
    await user.type(key, '.PUML')
    expect(key).toHaveAttribute('aria-invalid', 'true')
    expect(key).toHaveAccessibleDescription(/Majuscules, chiffres et tirets simples/)
    expect(within(dialog).getByRole('button', { name: 'Exposer et ouvrir' })).toBeDisabled()
  })

  it('un diagramme déjà exposé montre sa séquence et ne propose plus le bouton', async () => {
    setup({ sequences: [{ key: 'SEQ-COMMANDE', name: 'Commande', origin: { source: 'app', path: COPY } }] })
    const badge = await screen.findByRole('link', { name: 'Exposé · SEQ-COMMANDE' })
    expect(badge).toHaveAttribute('href', '/cartographie/sequences/SEQ-COMMANDE')
    expect(screen.queryByRole('button', { name: 'Exposer dans la carto' })).not.toBeInTheDocument()
  })

  it('sans le droit d’écrire la cartographie, pas de bouton', async () => {
    const calls = setup({ capabilities: ['sources:read', 'cartographie:read'] })
    await screen.findByRole('heading', { name: 'Passage de commande' })
    await waitFor(() => expect(calls.some((c) => c.path === `${CARTO}/sequences`)).toBe(true))
    expect(screen.queryByRole('button', { name: 'Exposer dans la carto' })).not.toBeInTheDocument()
  })

  it('nom proposé : le titre, sinon le fichier sans extension ni tirets, avec son rang', () => {
    expect(proposedSequenceName({ title: 'Commande', origin: 'docs/a-b.puml', block: 1 })).toBe('Commande')
    expect(proposedSequenceName({ title: '', origin: 'docs/admin--ouvrir-caisse.puml', block: 1 })).toBe('admin ouvrir caisse')
    expect(proposedSequenceName({ title: '', origin: 'docs/flux-commande.puml', block: 2 })).toBe('flux commande #2')
    expect(proposedSequenceName({ title: '', origin: 'docs/archi.md', block: 1 })).toBe('archi #1')
    expect(proposedSequenceName({ title: '', origin: 'docs/sans_extension', block: 1 })).toBe('sans_extension')
  })
})
