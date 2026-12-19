import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CompanionJournalPage } from './CompanionJournalPage'

// Journal du compagnon (Gael, 08/12/2026) : un tour par ligne, ouvert en dessous avec le
// message, les appels d'outils (arguments, résultat) et la réponse.

const TURN = {
  turn_id: 't1',
  email: 'ana@example.org',
  account_deleted: false,
  companion_id: 'github-copilot',
  started_at: '2026-12-08T10:00:00+00:00',
  message: 'regarde le contrat',
  tool_calls: 1,
  errors: 1,
  duration_ms: 2300,
  answered: true,
}
const DETAIL = {
  turn_id: 't1',
  email: 'ana@example.org',
  account_deleted: false,
  companion_id: 'github-copilot',
  events: [
    { kind: 'user', at: '', content: 'regarde le contrat', context: { screen: '/contrats/CTR-A' }, attachments: [], prompt: '[Ossie-studio context: screen /contrats/CTR-A]' },
    { kind: 'tool', at: '', tool: 'read_document', arguments: { document_type: 'contrat' }, result: '{"error": "document_not_found"}', outcome: 'document_not_found', duration_ms: 40 },
    { kind: 'assistant', at: '', content: 'Je ne le trouve pas.', tools: [], error: null, duration_ms: 2300 },
  ],
}

function setup(turn: typeof TURN = TURN) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      calls.push(url)
      let body: unknown = {}
      if (url.startsWith('/api/companion-journal/t1')) body = DETAIL
      else if (url.startsWith('/api/companion-journal')) body = { turns: [turn], total: 1 }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanionJournalPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Journal du compagnon (08/12/2026)', () => {
  it('un tour s’ouvre sous sa ligne : message, outil avec arguments et résultat, réponse', async () => {
    setup()
    const row = (await screen.findByText('regarde le contrat')).closest('tr')!
    expect(within(row).getByText('ana@example.org')).toBeInTheDocument()
    expect(within(row).getByText('2.3 s')).toBeInTheDocument()
    expect(within(row).queryByText('compte supprimé')).toBeNull()
    await userEvent.click(row)
    const events = await screen.findByRole('list', { name: 'Journal du compagnon' })
    expect(within(events).getByText('Outil read_document')).toBeInTheDocument()
    expect(within(events).getByText('document_not_found')).toBeInTheDocument()
    expect(within(events).getByText('{"error": "document_not_found"}')).toBeInTheDocument()
    expect(within(events).getByText('Je ne le trouve pas.')).toBeInTheDocument()
  })

  it('les filtres partent au serveur', async () => {
    const calls = setup()
    await screen.findByText('regarde le contrat')
    await userEvent.type(screen.getByLabelText('Personne'), 'ana')
    await userEvent.type(screen.getByLabelText('Texte cherché'), 'contrat')
    await userEvent.click(screen.getByLabelText('Avec erreur seulement'))
    await userEvent.click(screen.getByRole('button', { name: 'Rechercher' }))
    await waitFor(() =>
      expect(calls.some((c) => c.includes('email=ana') && c.includes('text=contrat') && c.includes('errors=true'))).toBe(true),
    )
  })

  // Ticket 5f912462 (Gael, 19/12/2026 : « Garder le journal ») : les échanges d'une personne
  // dont le compte a été supprimé restent, avec l'adresse figée au journal.
  it('un tour d’un compte supprimé garde son adresse, marquée « compte supprimé »', async () => {
    setup({ ...TURN, account_deleted: true })
    const row = (await screen.findByText('regarde le contrat')).closest('tr')!
    expect(within(row).getByText('ana@example.org')).toBeInTheDocument()
    expect(within(row).getByText('compte supprimé')).toBeInTheDocument()
  })
})
