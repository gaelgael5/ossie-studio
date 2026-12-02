import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import type { CartoObjectHistory, HistoryEntry } from '../apiClient'
import { HistoryBlock } from './ValueHistory'

// Ticket be3eddbc : le bloc « Historique » de la fiche d'un objet, changements groupés
// par commit.

const TODAY = new Date(2026, 11, 1, 10, 0, 0)
const SOURCE = { spaceId: 's1', branchId: 'b1', ref: 'app/A1' }
const SCHEMA = { type: 'object', properties: { criticite: { type: 'integer' }, description: { type: 'string' } } }
const LONG = 'Une application de vente en ligne, ouverte sur le web et sur mobile, qui gère le panier et le paiement.'

function respond(json: unknown) {
  return { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(json)) }
}

function stub(pages: CartoObjectHistory[]) {
  const fetch = vi.fn<(url: string) => Promise<unknown>>((url) => {
    const cursor = Number(new URL(url, 'http://x').searchParams.get('curseur') ?? 0)
    return Promise.resolve(respond(pages.find((_p, i) => (i === 0 ? 0 : 50 * i) === cursor) ?? pages[0]))
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

function Block() {
  return (
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <HistoryBlock source={SOURCE} schema={SCHEMA} />
    </QueryClientProvider>
  )
}

const commit = (n: number, changes: HistoryEntry['changements'], extra: Partial<HistoryEntry> = {}): HistoryEntry => ({
  commit: `c${n}`,
  date: '2026-11-28T09:00:00+00:00',
  auteur: 'Alice',
  message: `commit ${n}`,
  changements: changes,
  ...extra,
})

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(TODAY)
  await i18n.changeLanguage('fr-FR')
})

afterEach(async () => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  await i18n.changeLanguage('fr')
})

describe('Bloc « Historique » (ticket be3eddbc)', () => {
  it('critères 1 et 4 : replié sans appel ; déplié, une entrée par commit avec auteur, message et changements', async () => {
    const fetch = stub([
      {
        ref: 'app/A1',
        suivant: null,
        entrees: [
          { non_commitee: true, changements: [{ chemin: 'criticite', avant: 4, apres: 5 }] },
          commit(3, [{ chemin: 'criticite', avant: 3, apres: 4 }], { auteur: 'Alice', message: 'Criticité revue' }),
          commit(2, [{ chemin: 'description', apres: 'Vente' }], { auteur: 'Chloé', message: 'Description' }),
          commit(1, [{ chemin: 'criticite', avant: 2, apres: 3 }], { auteur: 'Bruno', message: 'Première revue', date: '2026-10-31T09:00:00+00:00' }),
          commit(0, [], { illisible: true, message: 'cassé' }),
        ],
      },
    ])
    render(<Block />)
    const toggle = screen.getByRole('button', { name: 'Historique' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(fetch).not.toHaveBeenCalled()
    await userEvent.setup().click(toggle)
    const section = screen.getByRole('region', { name: 'Historique' })
    await waitFor(() => expect(within(section).getAllByRole('listitem').length).toBeGreaterThan(0))
    const commits = within(section).getAllByRole('listitem').filter((li) => li.parentElement?.tagName === 'OL')
    const text = (el: Element | null) => el?.textContent?.replace(/\s+/g, ' ').trim()
    expect(commits.map((li) => `${text(li.firstElementChild)} | ${text(li.lastElementChild)}`)).toEqual([
      'Non commitée | criticite : 4 → 5',
      'il y a 3 jours · Alice · Criticité revue | criticite : 3 → 4',
      'il y a 3 jours · Chloé · Description | description : — → Vente',
      'le mois dernier · Bruno · Première revue | criticite : 2 → 3',
      'il y a 3 jours · Alice · cassé | Version illisible',
    ])
    expect(String(fetch.mock.calls[0][0])).toBe('/api/spaces/s1/branches/b1/cartographie/objets/app/A1/historique')
  })

  it('critère 2 : un texte long modifié : « modifiée », avant et après dépliables', async () => {
    stub([{ ref: 'app/A1', suivant: null, entrees: [commit(1, [{ chemin: 'description', avant: 'Vente', apres: LONG }])] }])
    render(<Block />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Historique' }))
    const summary = await screen.findByText(/modifiée/)
    expect(screen.getByText(LONG)).not.toBeVisible()
    await user.click(summary)
    expect(screen.getByText(LONG)).toBeVisible()
    expect(screen.getByText('Vente')).toBeVisible()
  })

  it('critère 3 : plus de 20 commits : « Voir plus » montre la suite, puis charge la page suivante', async () => {
    const page1 = Array.from({ length: 50 }, (_, i) => commit(100 - i, [{ chemin: 'criticite', avant: i, apres: i + 1 }]))
    const page2 = [commit(1, [{ chemin: 'criticite', avant: 0, apres: 1 }], { message: 'le tout premier' })]
    const fetch = stub([
      { ref: 'app/A1', suivant: 50, entrees: page1 },
      { ref: 'app/A1', suivant: null, entrees: page2 },
    ])
    render(<Block />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Historique' }))
    const section = screen.getByRole('region', { name: 'Historique' })
    const count = () => within(section).queryAllByText(/commit \d+|le tout premier/).length
    await waitFor(() => expect(count()).toBe(20))
    await user.click(within(section).getByRole('button', { name: 'Voir plus' }))
    expect(count()).toBe(40)
    await user.click(within(section).getByRole('button', { name: 'Voir plus' }))
    await waitFor(() => expect(count()).toBe(51))
    expect(String(fetch.mock.calls[1][0])).toContain('curseur=50')
    expect(within(section).queryByRole('button', { name: 'Voir plus' })).toBeNull()
  })
})
