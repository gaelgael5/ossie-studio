import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import type { HistoryEntry } from '../apiClient'
import { FoldedProperties } from './FoldedProperties'

// Ticket 81d9e8be : l'historique d'une propriété, par l'horloge de sa ligne.

const TODAY = new Date(2026, 11, 1, 10, 0, 0)
const SCHEMA = { type: 'object', properties: { criticite: { type: 'integer' }, statut: { type: 'string' } } }
const SOURCE = { spaceId: 's1', branchId: 'b1', ref: 'app/A1' }

function respond(json: unknown) {
  return { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(json)) }
}

function stub(entries: HistoryEntry[]) {
  const fetch = vi.fn<(url: string) => Promise<unknown>>(() => Promise.resolve(respond({ ref: 'app/A1', entrees: entries, suivant: null })))
  vi.stubGlobal('fetch', fetch)
  return fetch
}

function Sheet() {
  return (
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <FoldedProperties
        schema={SCHEMA}
        values={{ criticite: 4, statut: 'actif' }}
        opened={[]}
        readOnly
        problems={new Map()}
        onChange={() => undefined}
        onOpen={() => undefined}
        history={SOURCE}
      />
    </QueryClientProvider>
  )
}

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

const line = (li: HTMLElement) => li.textContent?.replace(/\s+/g, ' ').trim()

describe('Historique d’une propriété (ticket 81d9e8be)', () => {
  it('critère 1 : l’horloge de `criticite` liste ses changements, du plus récent au plus ancien ; rien avant le clic', async () => {
    const fetch = stub([
      { non_commitee: true, changements: [{ chemin: 'criticite', avant: 4, apres: 5 }] },
      { commit: 'c3', date: '2026-11-28T09:00:00+00:00', auteur: 'Alice', message: 'm', changements: [{ chemin: 'criticite', avant: 3, apres: 4 }] },
      { commit: 'c2', date: '2026-10-31T09:00:00+00:00', auteur: 'Bruno', message: 'm', changements: [{ chemin: 'criticite', avant: 2, apres: 3 }] },
    ])
    render(<Sheet />)
    expect(fetch).not.toHaveBeenCalled()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Historique de criticite' }))
    const dialog = await screen.findByRole('dialog', { name: 'Historique de criticite' })
    await waitFor(() => expect(within(dialog).getAllByRole('listitem')).toHaveLength(3))
    expect(within(dialog).getAllByRole('listitem').map(line)).toEqual([
      'Non commitée · 4 → 5',
      'il y a 3 jours · Alice · 3 → 4',
      'le mois dernier · Bruno · 2 → 3',
    ])
    // La date exacte en infobulle (heure selon le fuseau de l'utilisateur).
    expect(within(dialog).getByText('il y a 3 jours').getAttribute('title')).toMatch(/^28\/11\/2026 \d{2}:00$/)
    expect(String(fetch.mock.calls[0][0])).toBe('/api/spaces/s1/branches/b1/cartographie/objets/app/A1/historique?propriete=criticite')
  })

  it('critère 2 : propriété jamais modifiée : « Aucun changement enregistré »', async () => {
    stub([])
    render(<Sheet />)
    await userEvent.setup().click(screen.getByRole('button', { name: 'Historique de statut' }))
    expect(await screen.findByText('Aucun changement enregistré')).toBeInTheDocument()
  })

  it('critère 3 : au clavier, l’horloge est atteignable ; Échap ferme et rend le focus', async () => {
    stub([])
    render(<Sheet />)
    const user = userEvent.setup()
    const clock = screen.getByRole('button', { name: 'Historique de criticite' })
    while (document.activeElement !== clock) await user.tab()
    await user.keyboard('{Enter}')
    expect(await screen.findByRole('dialog', { name: 'Historique de criticite' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(clock).toHaveFocus()
  })

  it('clic hors de la fenêtre : fermée ; 10 entrées, puis « Voir plus »', async () => {
    stub(
      Array.from({ length: 12 }, (_, i) => ({
        commit: `c${i}`,
        date: '2026-11-20T09:00:00+00:00',
        auteur: 'Alice',
        message: 'm',
        changements: [{ chemin: 'criticite', avant: i, apres: i + 1 }],
      })),
    )
    render(<Sheet />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Historique de criticite' }))
    const dialog = await screen.findByRole('dialog')
    await waitFor(() => expect(within(dialog).getAllByRole('listitem')).toHaveLength(10))
    await user.click(within(dialog).getByRole('button', { name: 'Voir plus' }))
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(12)
    expect(within(dialog).queryByRole('button', { name: 'Voir plus' })).toBeNull()
    await user.click(document.body)
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})
