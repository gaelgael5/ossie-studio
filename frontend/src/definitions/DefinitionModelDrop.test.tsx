import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DefinitionModelSection } from './DefinitionModelSection'

// « Retirer aussi les valeurs » sur le modèle des définitions (ticket 193337c5), comme sur
// les types de la cartographie (bug dbbb3d31). Exemples inventés : le glossaire d'une librairie.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))
// L'éditeur visuel (jsonjoy-builder) ne tourne pas dans jsdom : un bouton applique le
// changement que le test prépare.
const visualChange = { current: (m: Record<string, unknown>) => m }
vi.mock('../referentiels/SchemaEditor', () => ({
  default: ({
    parsed,
    onVisual,
    before,
  }: {
    parsed: { ok: boolean; model?: Record<string, unknown> }
    onVisual: (s: Record<string, unknown>) => void
    before?: React.ReactNode
  }) => (
    <div>
      {before}
      {parsed.ok ? (
        <button type="button" onClick={() => onVisual(visualChange.current(parsed.model!))}>
          visuel
        </button>
      ) : null}
    </div>
  ),
}))

const MODEL_URL = '/api/spaces/s1/branches/b1/definitions/-/modele'
const SOURCE = { type: 'string', title: 'Source réglementaire' }
const STATUT = { type: 'string', title: 'Statut éditorial', enum: ['brouillon', 'valide'] }
const SERVED = {
  path: 'definitions/_modele/definition.schema.yaml',
  extend_path: 'definitions/_modele/definition.extend.yaml',
  document: { type: 'object', properties: { source_reglementaire: SOURCE, statut: STATUT } },
  yaml: [
    'type: object',
    'properties:',
    '  source_reglementaire:',
    '    type: string',
    '    title: Source réglementaire',
    '  statut:',
    '    type: string',
    '    title: Statut éditorial',
    '    enum:',
    '    - brouillon',
    '    - valide',
    '',
  ].join('\n'),
  proprietes: {},
  usage: { source_reglementaire: 0, statut: 2 },
  usage_terms: { source_reglementaire: [], statut: ['Livre de poche', 'Livre numérique'] },
  fixed: ['cle', 'terme', 'definition', 'proprietes'],
  state: null,
}

function stub() {
  const calls: { method: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['definitions:read', 'cartographie:write'] }
      else if (path === MODEL_URL) body = SERVED
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  visualChange.current = (m) => m
})

function renderSection() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <DefinitionModelSection />
    </QueryClientProvider>,
  )
}

const puts = (calls: { method: string; body?: string }[]) => calls.filter((c) => c.method === 'PUT')

describe('Réglages › Définitions : « Retirer aussi les valeurs » (ticket 193337c5)', () => {
  it('retirer statut renseigné dans deux définitions : confirmation qui les nomme, Annuler n’écrit rien, confirmer envoie la demande', async () => {
    const calls = stub()
    renderSection()
    const user = userEvent.setup()
    visualChange.current = (m) => ({ ...m, properties: { source_reglementaire: SOURCE } })
    await user.click(await screen.findByRole('button', { name: 'visuel' }))
    // Enregistrer reste actif ; il demande d'abord la confirmation.
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    const confirm = screen.getByRole('group', { name: 'Retirer des propriétés renseignées' })
    expect(confirm).toHaveTextContent('La propriété statut est renseignée dans 2 définitions (Livre de poche, Livre numérique) : leurs valeurs seront retirées.')
    await user.click(within(confirm).getByRole('button', { name: 'Annuler' }))
    expect(puts(calls)).toEqual([])
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await user.click(screen.getByRole('button', { name: 'Retirer les valeurs et enregistrer' }))
    await waitFor(() => expect(puts(calls)).toHaveLength(1))
    const sent = JSON.parse(puts(calls)[0]!.body!)
    expect(sent.drop_removed).toBe(true)
    expect(Object.keys(sent.schema.properties)).toEqual(['source_reglementaire'])
  })

  it('renommer statut : pas de confirmation, les valeurs suivent sans la demande', async () => {
    const calls = stub()
    renderSection()
    const user = userEvent.setup()
    visualChange.current = (m) => ({ ...m, properties: { source_reglementaire: SOURCE, etat: STATUT } })
    await user.click(await screen.findByRole('button', { name: 'visuel' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(screen.queryByRole('group', { name: 'Retirer des propriétés renseignées' })).not.toBeInTheDocument()
    await waitFor(() => expect(puts(calls)).toHaveLength(1))
    expect(JSON.parse(puts(calls)[0]!.body!).drop_removed).toBeUndefined()
  })
})
