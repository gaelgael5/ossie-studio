import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, expect, test, vi } from 'vitest'
import { StatusPage } from './StatusPage'
import type { HealthReport } from './api'

function renderWithQuery() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <StatusPage />
    </QueryClientProvider>,
  )
}

function mockHealth(report: HealthReport) {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({ json: () => Promise.resolve(report) }),
  )
}

afterEach(() => vi.unstubAllGlobals())

test('affiche « opérationnel » quand tout va', async () => {
  mockHealth({
    ok: true,
    database: { reachable: true, schema_version: 3, expected_version: 3, up_to_date: true, detail: null },
    volumes: [{ name: 'work', path: '/work', writable: true, detail: null }],
  })
  renderWithQuery()
  await waitFor(() => expect(screen.getByText('Service opérationnel')).toBeInTheDocument())
})

test('affiche « dégradé » quand un volume est non inscriptible', async () => {
  mockHealth({
    ok: false,
    database: { reachable: true, schema_version: 3, expected_version: 3, up_to_date: true, detail: null },
    volumes: [{ name: 'work', path: '/work', writable: false, detail: 'répertoire absent' }],
  })
  renderWithQuery()
  await waitFor(() => expect(screen.getByText('Service dégradé')).toBeInTheDocument())
})

// Décision de Gael (ticket 412b059a) : la réponse publique ne porte que l'état ; la page
// l'affiche sans version ni cause, et montre le détail quand un administrateur la consulte.
test('réponse publique : l’état sans version ni cause', async () => {
  mockHealth({
    ok: false,
    database: { reachable: true, up_to_date: false },
    volumes: [{ name: 'work', writable: false }],
  })
  renderWithQuery()
  await waitFor(() => expect(screen.getByText('Base joignable, schéma non à jour')).toBeInTheDocument())
  expect(screen.getByText('Volume work : non inscriptible')).toBeInTheDocument()
  expect(screen.queryByText(/undefined|\(\)/)).toBeNull()
})

test('réponse détaillée (administrateur) : versions et cause', async () => {
  mockHealth({
    ok: false,
    database: { reachable: true, schema_version: 3, expected_version: 4, up_to_date: false, detail: 'x' },
    volumes: [{ name: 'work', path: '/w', writable: false, detail: 'écriture refusée : EROFS' }],
  })
  renderWithQuery()
  await waitFor(() =>
    expect(screen.getByText('Base joignable, schéma non à jour (version 3, attendu 4)')).toBeInTheDocument(),
  )
  expect(screen.getByText('Volume work : non inscriptible (écriture refusée : EROFS)')).toBeInTheDocument()
})
