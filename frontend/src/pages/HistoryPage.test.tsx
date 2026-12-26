import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { dayStart, HistoryPage } from './HistoryPage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const EVENTS = [
  {
    at: '2026-11-23T10:00:00+00:00',
    actor_label: 'Camille D. <camille@example.org>',
    actor_id: 'u1',
    action: 'deleted',
    object_type: 'secret',
    object_id: 'jeton',
    object_label: 'Jeton forge',
    detail: {},
    origin: 'db',
    ref: '3',
  },
  {
    at: '2026-11-22T09:00:00+00:00',
    actor_label: 'Camille',
    actor_id: null,
    action: 'created',
    object_type: 'certification',
    object_id: 'or',
    object_label: 'or',
    detail: { commit: 'abcdef123456', message: 'gouvernance' },
    origin: 'git',
    ref: 'abcdef1234567890',
  },
]

function setup(pages: unknown[]) {
  const calls: string[] = []
  let i = 0
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      calls.push(path)
      const body = pages[Math.min(i++, pages.length - 1)]
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <HistoryPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('HistoryPage (ticket cf4434da)', () => {
  it('liste les deux origines, filtre et pagine', async () => {
    const calls = setup([
      { events: EVENTS, next: '2026-11-22T09:00:00+00:00', types: ['secret', 'certification'] },
      { events: [], next: null, types: ['secret', 'certification'] },
    ])
    expect(await screen.findByText('Jeton forge')).toBeInTheDocument()
    expect(screen.getByText('Supprimé')).toBeInTheDocument()
    expect(screen.getByText('Git abcdef1')).toBeInTheDocument()
    expect(calls[0]).toContain('space_id=s1')
    expect(calls[0]).toContain('branch_id=b1')
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Plus ancien' }))
    await waitFor(() => expect(calls.some((c) => c.includes('before='))).toBe(true))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Type d’objet' }), 'secret')
    await waitFor(() => expect(calls.some((c) => c.includes('type=secret'))).toBe(true))
  })

  it('un import qui a gardé des éléments car utilisés mène à leur page (ticket 6d36073b)', async () => {
    const run = {
      at: '2026-11-28T10:00:00+00:00',
      actor_label: 'Camille',
      actor_id: 'u1',
      action: 'updated',
      object_type: 'carto_import',
      object_id: 'b1/document/fichier',
      object_label: 'document › fichier',
      detail: { outcome: 'imported', deletion: 'all', kept_in_use: 1 },
      origin: 'db',
      ref: '41',
    }
    setup([{ events: [run, { ...run, ref: '40', detail: { outcome: 'imported', kept_in_use: 0 } }], next: null, types: [] }])
    const links = await screen.findAllByRole('link', { name: 'Éléments gardés car utilisés' })
    expect(links.map((l) => l.getAttribute('href'))).toEqual(['/cartographie/types/document/imports/fichier/executions/41'])
  })

  it('état vide explicite', async () => {
    setup([{ events: [], next: null, types: [] }])
    expect(await screen.findByText('Aucun événement pour ces critères.')).toBeInTheDocument()
  })
})

// Ticket D21 (epic 0dcc66bc) : une année à cinq chiffres dans un filtre de date levait
// pendant le rendu et remplaçait l'écran par une page blanche.
describe('HistoryPage : date de filtre que JavaScript ne sait pas lire', () => {
  const dates = () => document.querySelectorAll<HTMLInputElement>('input[type="date"]')
  const lastQuery = (calls: string[]) => new URLSearchParams(calls.at(-1)?.split('?')[1] ?? '')

  it.each([
    [0, 'since'],
    [1, 'until'],
  ])('champ %i : la page reste, le champ garde la saisie, la requête part sans %s', async (index, param) => {
    const calls = setup([{ events: EVENTS, next: null, types: ['secret'] }])
    await screen.findByText('Jeton forge')
    fireEvent.change(screen.getByLabelText('Auteur'), { target: { value: 'camille' } })
    expect(() => fireEvent.change(dates()[index], { target: { value: '20261-12-24' } })).not.toThrow()
    expect(await screen.findByText('Jeton forge')).toBeInTheDocument()
    expect(dates()[index].value).toBe('20261-12-24')
    await waitFor(() => expect(lastQuery(calls).get('actor')).toBe('camille'))
    expect(lastQuery(calls).has(param)).toBe(false)
    // Corrigée, la date s'applique sans recharger la page.
    fireEvent.change(dates()[index], { target: { value: '2026-12-24' } })
    await waitFor(() => expect(lastQuery(calls).has(param)).toBe(true))
  })

  it('les bornes : minuit du jour choisi, et « Au » jusqu’à la fin de ce jour', () => {
    expect(dayStart('2026-12-24')).toBe(new Date(2026, 11, 24).toISOString())
    expect(dayStart('2026-12-24', 1)).toBe(new Date(2026, 11, 25).toISOString())
    expect(dayStart('2026-12-31', 1)).toBe(new Date(2027, 0, 1).toISOString())
    const first = new Date(2000, 0, 1)
    first.setFullYear(1, 0, 1)
    expect(dayStart('0001-01-01')).toBe(first.toISOString())
  })

  it.each(['', 'pas une date', '20261-12-24', '275760-09-13', '999999-12-31'])('« %s » ne lève pas', (value) => {
    expect(() => dayStart(value)).not.toThrow()
    expect(() => dayStart(value, 1)).not.toThrow()
    if (value !== '') expect(dayStart(value)).toBeNull()
  })
})

