import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setCurrentWorkspace } from '../apiClient'
import { GovernanceClassificationsPage } from './GovernanceClassificationsPage'

const BASE = '/api/spaces/s1/branches/b1/governance/classifications'
const LEVEL = { label: '', short_name: '', description: '', criteria: '', color: '', icon: '' }
const SCHEME = {
  id: 'sens',
  name: 'Sensibilité',
  description: '',
  badge_prefix: '',
  multi_value: false,
  is_primary: true,
  display_order: 0,
  used_assets: 3,
  used_fields: 5,
  levels: [
    { ...LEVEL, id: 'l1', scheme_id: 'sens', name: 'Public', rank: 1, position: 0, used_assets: 0, used_fields: 0 },
    { ...LEVEL, id: 'l2', scheme_id: 'sens', name: 'Interne', rank: 2, position: 1, used_assets: 3, used_fields: 5 },
  ],
}

function setup() {
  const calls: { method: string; path: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path })
      let body: unknown = {}
      if (path === BASE) body = { schemes: [SCHEME] }
      else if (path === `${BASE}/invalid-values`) body = { values: [] }
      else if (path.startsWith(`${BASE}/sens/levels/`)) body = SCHEME.levels[1]
      else if (path === '/api/session') body = { authenticated: true, capabilities: ['governance:read', 'governance:write'] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <GovernanceClassificationsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

beforeEach(() => setCurrentWorkspace('s1', 'b1'))
afterEach(() => vi.unstubAllGlobals())

describe('GovernanceClassificationsPage : usages des niveaux (ticket 71b8151e)', () => {
  it('compte les usages et les annonce avant un renommage ou une suppression', async () => {
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const calls = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /Sensibilité/ }))
    const row = (await screen.findAllByRole('cell', { name: 'Interne' }))[0].closest('tr')!
    expect(row).toHaveTextContent('3 assets · 5 champs')
    const unused = screen.getAllByRole('cell', { name: 'Public' })[0].closest('tr')!
    expect(unused).toHaveTextContent('—')

    // Suppression : le message donne les comptes ; refusée, rien n'est envoyé.
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    await user.click(within(row).getByRole('button', { name: 'Supprimer' }))
    expect(confirm).toHaveBeenLastCalledWith(expect.stringContaining('3 assets · 5 champs'))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)

    // Renommage : annoncé, puis envoyé une fois accepté.
    await user.click(within(row).getByRole('button', { name: 'Modifier' }))
    const name = screen.getByLabelText('Nom (valeur stockée dans les assets)')
    await user.clear(name)
    await user.type(name, 'Usage interne')
    confirm.mockReturnValue(true)
    await user.click(screen.getByRole('button', { name: 'Enregistrer le niveau' }))
    expect(confirm).toHaveBeenLastCalledWith(expect.stringContaining('« Usage interne » réécrit ces assets'))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/sens/levels/l2`)).toBe(true))
    // Ticket aa63e0f2 : l'écriture relit aussi le compteur du brouillon de l'en-tête.
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draftChanges'] })

    // Suppression du schéma : les comptes du schéma sont annoncés.
    confirm.mockReturnValue(false)
    await user.click(screen.getAllByRole('button', { name: 'Supprimer' })[0])
    expect(confirm).toHaveBeenLastCalledWith(expect.stringContaining('Ce schéma est utilisé (3 assets · 5 champs)'))
    invalidated.mockRestore()
  })
})
