import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ExportThemePage } from './ExportThemePage'

// « Couleurs des exports » (Gael, 08/12/2026) : le thème d'Ossie par défaut.

const DEFAULTS: Record<string, string> = {
  node_fill: '#ffffff',
  node_text: '#0d1c26',
  line: '#4f626e',
  label_background: '#dcf1ee',
  label_text: '#0a5a56',
  frame_fill: '#f1f5f7',
  frame_border: '#b4c3cc',
  layer_strategy: '#d55e00',
  layer_business: '#e69f00',
  layer_application: '#0072b2',
  layer_technology: '#009e73',
  layer_physical: '#009e73',
  layer_implementation: '#cc79a7',
  layer_motivation: '#56b4e9',
  layer_other: '#4f626e',
}
const calls: { method: string; body?: unknown }[] = []
// Méthodes refusées par le serveur (ticket 3e90f679) ; la liste peut changer en cours de test.
const failing: string[] = []

beforeEach(() => {
  calls.length = 0
  failing.length = 0
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      if (path === '/api/session') {
        return Promise.resolve(
          new Response(JSON.stringify({ authenticated: true, user: { email: 'a@b' }, capabilities: ['settings:read', 'settings:write'] })),
        )
      }
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ method, body })
      if (failing.includes(method)) {
        return Promise.resolve(new Response(JSON.stringify({ error: 'internal' }), { status: 500 }))
      }
      const colors = method === 'PUT' ? { ...DEFAULTS, ...body.colors } : DEFAULTS
      const changed = method === 'PUT' ? Object.keys(body.colors).filter((k) => body.colors[k] !== DEFAULTS[k]) : []
      return Promise.resolve(new Response(JSON.stringify({ colors, defaults: DEFAULTS, changed })))
    }),
  )
})

afterEach(() => vi.unstubAllGlobals())

describe('ExportThemePage', () => {
  it('montre le thème d’Ossie, enregistre une couleur changée, revient au thème', async () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <ExportThemePage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const app = await screen.findByLabelText('Application')
    expect(app).toHaveValue('#0072b2')
    const save = screen.getByRole('button', { name: 'Enregistrer' })
    expect(save).toBeDisabled()
    // Un sélecteur de couleur se change par un événement « input ».
    const { fireEvent } = await import('@testing-library/react')
    fireEvent.input(app, { target: { value: '#123456' } })
    expect(within(app.closest('label')!).getByText('modifiée')).toBeInTheDocument()
    await userEvent.click(save)
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect((calls.find((c) => c.method === 'PUT')!.body as { colors: Record<string, string> }).colors.layer_application).toBe('#123456')
    expect(await screen.findByText('Couleurs enregistrées : elles valent pour les prochains exports.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Revenir au thème d’Ossie' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
  })

  it('« Enregistrer » en échec puis « Revenir au thème » réussi : seule la réussite est affichée, et l’inverse', async () => {
    const { fireEvent } = await import('@testing-library/react')
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <ExportThemePage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const app = await screen.findByLabelText('Application')
    failing.push('PUT')
    fireEvent.input(app, { target: { value: '#123456' } })
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Revenir au thème d’Ossie' }))
    expect(await screen.findByText('Retour au thème d’Ossie.')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
    // L'inverse : le retour au thème refusé efface la réussite d'avant.
    failing.splice(0, failing.length, 'DELETE')
    fireEvent.input(app, { target: { value: '#654321' } })
    await userEvent.click(screen.getByRole('button', { name: 'Revenir au thème d’Ossie' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByText('Retour au thème d’Ossie.')).toBeNull()
    failing.length = 0
    fireEvent.input(app, { target: { value: '#abcdef' } })
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Couleurs enregistrées : elles valent pour les prochains exports.')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
