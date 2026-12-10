import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { CompanionMcpEntry } from '../apiClient'
import { McpGlobalNotice } from './McpGlobalNotice'

// Ticket 21ea221f : dans le volet, l'accès global indisponible d'un MCP est dit, sans
// bloquer la conversation.

function entry(patch: Partial<CompanionMcpEntry>): CompanionMcpEntry {
  return {
    id: 's1',
    label: 'Notion',
    url: 'https://mcp.notion.test/mcp',
    tools: [],
    open: false,
    enabled: true,
    access: { state: 'none', kind: '', secret: null, checked_at: null },
    individual: false,
    uses: 'global',
    global: { state: 'unavailable', tools: [{ name: 'search', read_only: true }] },
    ...patch,
  }
}

/** `served` : le catalogue que rend le serveur au moment de chaque lecture. */
function setup(served: { catalog: CompanionMcpEntry[] }, busy = false) {
  const fetched = vi.fn(() => {
    // La réponse est figée au moment de la lecture, comme celle d'un vrai serveur.
    const body = JSON.stringify({ catalog: served.catalog, proposals: [], secrets: [], limits: {} })
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(body) })
  })
  vi.stubGlobal('fetch', fetched)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = (isBusy: boolean) => (
    <QueryClientProvider client={client}>
      <McpGlobalNotice busy={isBusy} />
    </QueryClientProvider>
  )
  const { rerender } = render(view(busy))
  return { fetched, setBusy: (isBusy: boolean) => rerender(view(isBusy)) }
}

afterEach(() => vi.unstubAllGlobals())

describe('Avis d’accès global indisponible dans le volet', () => {
  it('nomme le MCP dont l’accès global, pris par ma session, est indisponible', async () => {
    setup({ catalog: [entry({}), entry({ id: 's2', label: 'Jira', global: { state: 'ok', tools: [] } })] })
    expect(await screen.findByRole('status')).toHaveTextContent(
      'L’accès global au MCP Notion est indisponible : votre compagnon fonctionne sans lui.',
    )
  })

  it.each([
    ['éteint pour moi', { enabled: false }],
    ['mon accès individuel est pris', { uses: 'individual' as const }],
    ['accès global disponible', { global: { state: 'ok' as const, tools: [] } }],
    ['pas encore vérifié', { global: { state: 'unchecked' as const, tools: [] } }],
  ])('rien à dire quand %s', async (_case, patch) => {
    const { fetched } = setup({ catalog: [entry(patch)] })
    await vi.waitFor(() => expect(fetched).toHaveBeenCalled())
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('relu à la fin du tour : l’accès refusé à l’ouverture de la session est dit tout de suite', async () => {
    // Le volet s'ouvre, l'accès global est encore « vérifié » ; le premier message ouvre la
    // session, dont la vérification le trouve refusé.
    const served = { catalog: [entry({ global: { state: 'ok', tools: [] } })] }
    const { fetched, setBusy } = setup(served, false)
    await vi.waitFor(() => expect(fetched).toHaveBeenCalledTimes(1))
    // La première lecture est arrivée avant le message (un tour dure plus longtemps).
    await new Promise((resolve) => setTimeout(resolve, 20))
    setBusy(true)
    served.catalog = [entry({})]
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    setBusy(false)
    expect(await screen.findByRole('status')).toHaveTextContent('L’accès global au MCP Notion est indisponible')
  })
})
