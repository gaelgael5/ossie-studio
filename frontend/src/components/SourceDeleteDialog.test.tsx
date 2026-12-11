import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SourceDeleteDialog } from './SourceDeleteDialog'

const BASE = '/api/spaces/s1/branches/b1/sources/app'
const FULL = {
  assets: [
    { path: 'client.schema.yaml', enriched: false },
    { path: 'order.schema.yaml', enriched: true },
  ],
  contracts: [{ contract: 'COMMANDES', name: 'API commandes', kind: 'version', item: 'v1' }],
  datasets: [{ domain: 'ventes', label: 'Ventes', dataset: 'commandes', asset: 'order.schema.yaml', convertible: true }],
}

function setup(impacts: unknown, capabilities: string[] = []) {
  const calls: { method: string; path: string }[] = []
  const bodies: Record<string, unknown> = {}
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path })
      if (init?.body) bodies[`${method} ${path}`] = JSON.parse(String(init.body))
      if (method === 'DELETE') return Promise.resolve({ ok: true, status: 204, text: () => Promise.resolve('') })
      const body =
        path === `${BASE}/impacts`
          ? impacts
          : path === '/api/session'
            ? { authenticated: true, capabilities }
            : {}
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const onClose = vi.fn()
  const onDeleted = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <SourceDeleteDialog spaceId="s1" branchId="b1" slug="app" label="Application" onClose={onClose} onDeleted={onDeleted} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { calls, bodies, onClose, onDeleted }
}

afterEach(() => vi.unstubAllGlobals())

describe('Supprimer une source : ce qui en dépend (ticket 298a55a5)', () => {
  it('assets (dont enrichis), contrats et domaines, avec liens ; la suppression reste possible', async () => {
    const { calls, onClose, onDeleted } = setup(FULL)
    expect(await screen.findByText('2 assets supprimés avec la source — dont 1 enrichi à la main')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'order.schema.yaml' })).toHaveAttribute(
      'href',
      '/curation?source=app&path=order.schema.yaml',
    )
    expect(screen.getByText('1 élément de contrat pointera vers une source absente')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'API commandes' })).toHaveAttribute('href', '/contrats/COMMANDES')
    expect(screen.getByText('1 dataset de domaine tiré de cette source')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ventes' })).toHaveAttribute('href', '/domaines/ventes')
    expect(screen.getByText(/La suppression reste possible/)).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Supprimer la source' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(onDeleted).toHaveBeenCalled()
    expect(calls).toContainEqual({ method: 'DELETE', path: BASE })
  })

  it('sans dépendance : pas de rubrique vide', async () => {
    setup({ assets: [], contracts: [], datasets: [] })
    expect(await screen.findByRole('button', { name: 'Supprimer la source' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 3 })).not.toBeInTheDocument()
    expect(screen.queryByText(/La suppression reste possible/)).not.toBeInTheDocument()
  })

  it('annuler : rien n’est écrit', async () => {
    const { calls, onClose } = setup(FULL)
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Annuler' }))
    expect(onClose).toHaveBeenCalled()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })
})

describe('Supprimer une source : migrer les contrats liés (ticket 8557af9d)', () => {
  it('case cochée par défaut : la version est migrée avant la suppression', async () => {
    const { calls, onClose } = setup(FULL, ['contrats:write'])
    const box = await screen.findByRole('checkbox', { name: /Migrer d’abord ces contrats/ })
    expect(box).toBeChecked()
    expect(screen.queryByText(/la publication sera refusée/)).not.toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Supprimer la source' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    const writes = calls.filter((c) => c.method !== 'GET').map((c) => `${c.method} ${c.path}`)
    expect(writes).toEqual([
      'POST /api/spaces/s1/branches/b1/contrats/COMMANDES/versions/v1/migrate',
      `DELETE ${BASE}`,
    ])
  })

  it('case décochée : suppression seule, et la fenêtre dit que la publication sera refusée', async () => {
    const { calls, onClose } = setup(FULL, ['contrats:write'])
    await userEvent.setup().click(await screen.findByRole('checkbox', { name: /Migrer d’abord ces contrats/ }))
    expect(screen.getByText(/la publication sera refusée/)).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Supprimer la source' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(calls.filter((c) => c.method === 'POST')).toEqual([])
  })

  it('sans le droit d’écrire les contrats : pas de case, l’avertissement seulement', async () => {
    setup(FULL)
    await screen.findByText('1 élément de contrat pointera vers une source absente')
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.getByText(/la publication sera refusée/)).toBeInTheDocument()
  })
})

describe('Supprimer une source : transformer en datasets manuels (ticket f131a8a5)', () => {
  const TWO = {
    assets: [{ path: 'order.schema.yaml', enriched: false }],
    contracts: [],
    datasets: [
      { domain: 'ventes', label: 'Ventes', dataset: 'Order', asset: 'order.schema.yaml', convertible: true },
      { domain: 'logistique', label: 'Logistique', dataset: 'Order', asset: 'order.schema.yaml', convertible: true },
      { domain: 'ventes', label: 'Ventes', dataset: 'brut', asset: 'client.schema.yaml', convertible: false },
    ],
  }
  const BOX = /Transformer en dataset manuel les datasets tirés de order.schema.yaml/

  it('une case par asset, cochée d’avance, pour ses datasets de tous les domaines', async () => {
    const { bodies, onClose } = setup(TWO, ['curation:write'])
    const box = await screen.findByRole('checkbox', { name: BOX })
    expect(box).toBeChecked()
    expect(screen.getAllByRole('checkbox')).toHaveLength(1)
    expect(screen.getByRole('link', { name: 'Logistique' })).toHaveAttribute('href', '/domaines/logistique')
    // Le dataset non transformable reste signalé.
    expect(screen.getByText(/les datasets non transformés seront signalés/)).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Supprimer la source' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(bodies[`DELETE ${BASE}`]).toEqual({ convert_assets: ['order.schema.yaml'] })
  })

  it('case décochée : la suppression part sans conversion', async () => {
    const { bodies, calls, onClose } = setup(TWO, ['curation:write'])
    await userEvent.setup().click(await screen.findByRole('checkbox', { name: BOX }))
    await userEvent.setup().click(screen.getByRole('button', { name: 'Supprimer la source' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(calls).toContainEqual({ method: 'DELETE', path: BASE })
    expect(bodies[`DELETE ${BASE}`]).toBeUndefined()
  })

  it('tout transformé : aucun avertissement de domaine signalé', async () => {
    setup({ ...TWO, datasets: TWO.datasets.slice(0, 2) }, ['curation:write'])
    await screen.findByRole('checkbox', { name: BOX })
    expect(screen.queryByText(/La suppression reste possible/)).not.toBeInTheDocument()
  })

  it('sans le droit de modifier les datasets : pas de case, les datasets seront signalés', async () => {
    const { bodies, onClose } = setup(TWO)
    await screen.findByText('3 datasets de domaine tirés de cette source')
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.getByText(/La suppression reste possible/)).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Supprimer la source' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(bodies[`DELETE ${BASE}`]).toBeUndefined()
  })
})
