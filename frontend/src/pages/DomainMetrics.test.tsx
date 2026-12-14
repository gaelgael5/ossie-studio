import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DomainDetail } from '../apiClient'
import { DomainMetrics } from './DomainMetrics'

const BASE = '/api/spaces/s1/branches/b1/domains/expedition'

const DOMAIN = {
  name: 'expedition',
  label: 'Expédition',
  description: '',
  consultable: 1,
  virtual: 0,
  warnings: [],
  assets: [],
  datatypes: ['Integer'],
  datasets: [{ name: 'Article', consultable: true, derived: false, fields: [] }],
  relationships: [],
  references: [],
  metrics: [
    { name: 'nb_articles', expression: 'COUNT(*)', datasets: ['Article'], datatype: 'Integer', description: '' },
    { name: 'poids_total', expression: 'SUM(poids)', datasets: ['Article'], datatype: '', description: 'en kg' },
  ],
} as unknown as DomainDetail

function setup() {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push({ method: init?.method ?? 'GET', path, body: init?.body as string | undefined })
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(DOMAIN)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DomainMetrics spaceId="s1" branchId="b1" domain={DOMAIN} canWrite />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

// Ticket 8c15da0a : le formulaire gardait le contenu de la première métrique ouverte et
// l'enregistrait sous le nom de la seconde.
describe('Domaine — passer d’une métrique à une autre (ticket 8c15da0a)', () => {
  it('crayon de A puis crayon de B : les champs montrent B, « Enregistrer » envoie B sur B', async () => {
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const calls = setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier la métrique nb_articles' }))
    expect(screen.getByLabelText('Expression SQL')).toHaveValue('COUNT(*)')
    await user.click(screen.getByRole('button', { name: 'Modifier la métrique poids_total' }))
    expect(screen.getByLabelText('Nom')).toHaveValue('poids_total')
    expect(screen.getByLabelText('Expression SQL')).toHaveValue('SUM(poids)')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe(`${BASE}/metrics/poids_total`)
    expect(JSON.parse(put.body!)).toMatchObject({ name: 'poids_total', expression: 'SUM(poids)', description: 'en kg' })
    // Ticket aa63e0f2 : enregistrer relit aussi le compteur du brouillon de l'en-tête.
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draftChanges'] })
    invalidated.mockRestore()
  })

  it('supprimer une métrique relit le compteur du brouillon (ticket aa63e0f2)', async () => {
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const calls = setup()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Supprimer la métrique nb_articles' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/metrics/nb_articles`)).toBe(true))
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    invalidated.mockRestore()
  })

  it('« + Nouvelle métrique » ouvert puis crayon de B : les champs montrent B', async () => {
    setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Nouvelle métrique' }))
    expect(screen.getByLabelText('Nom')).toHaveValue('')
    await user.click(screen.getByRole('button', { name: 'Modifier la métrique poids_total' }))
    expect(screen.getByLabelText('Nom')).toHaveValue('poids_total')
  })
})
