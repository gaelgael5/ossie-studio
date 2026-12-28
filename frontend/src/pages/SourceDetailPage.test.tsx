import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SourceDetailPage } from './SourceDetailPage'

vi.mock('../workspace', () => ({
  useWorkspace: () => ({ spaceId: 's1', branchId: 'b1', spaces: [], branches: [] }),
}))

function Where() {
  const loc = useLocation()
  return <output data-testid="where">{`${loc.pathname}${loc.search}`}</output>
}

// Collecter, arrêter, modifier : droits de l'espace regardé (`/api/spaces/s1/me`, ticket 86c29891).
const ME = '/api/spaces/s1/me'
const CAN_ALL = JSON.stringify({ capabilities: ['sources:read', 'sources:collect', 'sources:declare'] })

function renderAt(entry: string, body = '{"sources":[]}', me = CAN_ALL) {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(url === ME ? me : body) })),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/sources/:slug" element={<SourceDetailPage />} />
          <Route path="/sources" element={<Where />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('SourceDetailPage — anciens onglets Curation et Revue', () => {
  it('?tab=curation&object=… mène à l’objet dans l’explorateur raw', async () => {
    renderAt('/sources/app?tab=curation&object=order.json')
    expect(await screen.findByTestId('where')).toHaveTextContent(
      '/sources?tab=raw&source=app&sel=order.json',
    )
  })

  it('?tab=revue mène à l’explorateur de la source (la vue « Revue » n’existe plus)', async () => {
    renderAt('/sources/app?tab=revue')
    expect(await screen.findByTestId('where')).toHaveTextContent('/sources?tab=raw&source=app')
    expect(screen.getByTestId('where')).not.toHaveTextContent('view=review')
  })
})

describe('SourceDetailPage — retour à la liste', () => {
  it('« Sources » du fil d’Ariane ramène à la liste des sources (Gael, 15/12/2026)', async () => {
    const body = JSON.stringify({ sources: [{ slug: 'app', label: 'App', type: 'git', ok: true }] })
    renderAt('/sources/app', body)
    fireEvent.click(await screen.findByRole('link', { name: 'Sources' }))
    expect(await screen.findByTestId('where')).toHaveTextContent(/^\/sources$/)
  })
})

describe('SourceDetailPage — bouton Collecter', () => {
  // Ticket 7fb154f5 : le motif se lit dès l'ouverture, sans avoir à cliquer sur « Collecter ».
  it('une connexion hors de l’espace : motif affiché d’emblée, « Collecter » grisé', async () => {
    const body = JSON.stringify({
      sources: [
        {
          slug: 'copie', label: 'Copie', type: 'postgres', ok: true,
          connection: { slug: 'ventes', kind: 'missing' }, parameters: { database: 'DB' },
        },
      ],
    })
    renderAt('/sources/copie', body)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'La connexion « ventes » n’est pas une connexion de cet espace.',
    )
    const button = await screen.findByRole('button', { name: 'Collecter' })
    await vi.waitFor(() => expect(button).toBeDisabled())
  })

  // Ticket 7ed258bb : connexion personnelle dont les paramètres ont changé hors d'Ossie.
  it('paramètres changés hors d’Ossie : motif affiché d’emblée, « Collecter » grisé', async () => {
    const body = JSON.stringify({
      sources: [
        {
          slug: 'stock', label: 'Stock', type: 'postgres', ok: true,
          connection: { slug: 'pg-alice', kind: 'db', personal: true, owner_label: 'Alice' },
          parameters: { database: 'boutique' }, connection_problem: 'source_connection_print_mismatch',
        },
      ],
    })
    renderAt('/sources/stock', body)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Les paramètres de cette source ont changé hors d’Ossie ; Alice ou un administrateur doit les valider.',
    )
    const button = await screen.findByRole('button', { name: 'Collecter' })
    await vi.waitFor(() => expect(button).toBeDisabled())
  })

  it('connexion personnelle d’une autre personne : lecture seule, « Collecter » actif (7ed258bb)', async () => {
    const body = JSON.stringify({
      sources: [
        {
          slug: 'stock', label: 'Stock', type: 'postgres', ok: true,
          connection: { slug: 'pg-alice', kind: 'db', personal: true, owner_label: 'Alice' },
          parameters: { database: 'boutique' }, connection_problem: null, edit_locked: true,
        },
      ],
    })
    renderAt('/sources/stock', body)
    expect(
      await screen.findByText(
        'Cette source utilise la connexion personnelle de Alice ; seuls Alice et les administrateurs la modifient.',
      ),
    ).toBeInTheDocument()
    const button = await screen.findByRole('button', { name: 'Collecter' })
    await vi.waitFor(() => expect(button).toBeEnabled())
    expect(screen.queryByRole('link', { name: 'Modifier' })).toBeNull()
  })

  it('une source Snowflake se collecte : le bouton est actif (917102e5)', async () => {
    const body = JSON.stringify({
      sources: [
        { slug: 'sf', label: 'SF', type: 'snowflake', ok: true, connection: { slug: 'c' }, parameters: { database: 'DB' } },
      ],
    })
    renderAt('/sources/sf', body)
    const button = await screen.findByRole('button', { name: 'Collecter' })
    await vi.waitFor(() => expect(button).toBeEnabled())
  })

  it('une org Salesforce se collecte, et son en-tête dit ce qui est lu (8ee7db0e)', async () => {
    const body = JSON.stringify({
      sources: [
        {
          slug: 'org-acme',
          label: 'Org Acme',
          type: 'salesforce',
          ok: true,
          connection: { slug: 'acme', label: 'Acme' },
          parameters: {},
        },
      ],
    })
    renderAt('/sources/org-acme', body)
    const button = await screen.findByRole('button', { name: 'Collecter' })
    await vi.waitFor(() => expect(button).toBeEnabled())
    expect(screen.getByText('org-acme · Salesforce · Acme · tous les objets de l’org')).toBeInTheDocument()
  })
})

describe('SourceDetailPage — droits de l’espace courant (ticket 86c29891)', () => {
  it('lecteur de l’espace : ni « Collecter », ni « Modifier la source », ni collecte complète', async () => {
    const body = JSON.stringify({
      sources: [{ slug: 'app', label: 'App', type: 'git', ok: true, connection: { slug: 'c', label: 'C' }, parameters: {} }],
    })
    renderAt('/sources/app', body, JSON.stringify({ capabilities: ['sources:read'] }))
    expect(await screen.findByRole('heading', { name: /App/ })).toBeInTheDocument()
    await new Promise((resolve) => setTimeout(resolve, 30))
    expect(screen.queryByRole('button', { name: 'Collecter' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Modifier' })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  })
})

describe('SourceDetailPage — onglet Collectes', () => {
  it('ne montre plus d’historique des collectes lu dans Git, ni ne le demande (26d6e7a4)', async () => {
    const body = JSON.stringify({
      sources: [
        {
          slug: 'app',
          label: 'App',
          type: 'git',
          ok: true,
          connection: { slug: 'c', label: 'C' },
          parameters: { repository: 'o/app', branch: 'main' },
        },
      ],
    })
    renderAt('/sources/app?tab=collectes', body)
    await screen.findByRole('button', { name: 'Collecter' })
    // Décision de Gael : la base ne garde que la dernière collecte, le panneau est retiré.
    expect(screen.queryByText('Historique des collectes')).not.toBeInTheDocument()
    const urls = vi.mocked(fetch).mock.calls.map(([u]) => String(u))
    expect(urls.some((u) => u.endsWith('/collect'))).toBe(true) // l'état de la collecte reste lu
    expect(urls.some((u) => u.endsWith('/collections'))).toBe(false)
  })
})

describe('SourceDetailPage — Arrêter la collecte (3abe7ca7)', () => {
  const SOURCES = JSON.stringify({
    sources: [
      {
        slug: 'app',
        label: 'App',
        type: 'git',
        ok: true,
        connection: { slug: 'c', label: 'C' },
        parameters: { repository: 'o/app', branch: 'main' },
      },
    ],
  })

  function stubApi(collectState: string) {
    const started = '2026-12-09T11:00:00Z'
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) => {
        let body: unknown = {}
        if (url === ME) body = JSON.parse(CAN_ALL)
        else if (url.endsWith('/sources')) body = JSON.parse(SOURCES)
        else if (url.endsWith('/collect/stop') && init?.method === 'POST')
          body = { state: 'stopped', started_at: started, error: null }
        else if (url.endsWith('/collect')) body = { state: collectState, started_at: started }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
  }

  function renderPage() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/sources/app']}>
          <Routes>
            <Route path="/sources/:slug" element={<SourceDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('une collecte en cours s’arrête par son bouton ; l’écran dit que rien n’a été inscrit', async () => {
    stubApi('running')
    renderPage()
    const stop = await screen.findByRole('button', { name: 'Arrêter la collecte' })
    fireEvent.click(stop)
    expect(await screen.findByText('Collecte arrêtée : rien n’a été inscrit.')).toBeInTheDocument()
    const posted = vi
      .mocked(fetch)
      .mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'POST')
      .map(([u]) => String(u))
    expect(posted).toEqual(['/api/spaces/s1/branches/b1/sources/app/collect/stop'])
    expect(screen.queryByRole('button', { name: 'Arrêter la collecte' })).not.toBeInTheDocument()
  })

  it('sans collecte en cours, pas de bouton d’arrêt', async () => {
    stubApi('idle')
    renderPage()
    await screen.findByRole('button', { name: 'Collecter' })
    expect(screen.queryByRole('button', { name: 'Arrêter la collecte' })).not.toBeInTheDocument()
  })
})
