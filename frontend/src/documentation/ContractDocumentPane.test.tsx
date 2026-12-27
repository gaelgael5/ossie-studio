import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DocumentationDocument } from '../apiClient'
import i18n from '../i18n'
import { ContractDocumentPane } from './ContractDocumentPane'

// Ticket E8, critère 6 : le volet d'un document de contrat, dans la Documentation, ne
// montre que les erreurs du document affiché, même quand le volet n'est pas remonté.

const CONTRATS = '/api/spaces/s1/branches/b1/contrats'

afterEach(() => {
  vi.unstubAllGlobals()
})

function documentOf(key: string, title: string): DocumentationDocument {
  return {
    id: `@contrats/CTR-COMMANDES/${key}`,
    directory: '@contrats/CTR-COMMANDES',
    slug: key,
    nature: 'local',
    title,
    path: `contrats/ventes.ctr-commandes.${key}.md`,
    files: [],
    readonly: false,
    problems: [],
    state: null,
    contract: { key: 'CTR-COMMANDES', name: 'Commandes', document: key },
  }
}

describe('volet d’un document de contrat (Documentation)', () => {
  it('le message « dépasse 10 Mo » d’un document ne suit pas sous le document suivant (ticket E8)', async () => {
    await i18n.changeLanguage('fr')
    vi.stubGlobal('fetch', vi.fn((path: string) => {
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities: ['contrats:read', 'contrats:write'], space_capabilities: [] }
      else if (path === `${CONTRATS}/CTR-COMMANDES/documents/tarifs`)
        body = { key: 'tarifs', subject: 'Grille des tarifs', version: '', origin: 'file', source: '', path: '', file: 'tarifs.csv', size: 2048, editable: false, available: true, text: null }
      else if (path === `${CONTRATS}/CTR-COMMANDES/documents/conditions`)
        body = { key: 'conditions', subject: 'Conditions', version: '', origin: 'written', source: '', path: '', editable: true, available: true, text: '# Conditions\n' }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrap = (node: ReactNode) => (
      <QueryClientProvider client={client}>
        <MemoryRouter>{node}</MemoryRouter>
      </QueryClientProvider>
    )
    const pane = (doc: DocumentationDocument) => (
      <ContractDocumentPane spaceId="s1" branchId="b1" document={doc} directories={[]} onOpenDirectory={() => {}} />
    )
    const { rerender } = render(wrap(pane(documentOf('tarifs', 'Grille des tarifs'))))
    const shown = await screen.findByRole('region', { name: 'Grille des tarifs' })
    const big = new File(['x'], 'catalogue.zip')
    Object.defineProperty(big, 'size', { value: 12 * 1024 * 1024 })
    fireEvent.change(await within(shown).findByLabelText('Fichier'), { target: { files: [big] } })
    const message = 'Le fichier « catalogue.zip » dépasse 10 Mo : il ne peut pas être joint.'
    expect(await within(shown).findByText(message)).toBeInTheDocument()
    rerender(wrap(pane(documentOf('conditions', 'Conditions'))))
    expect(await screen.findByRole('region', { name: 'Conditions' })).toBeInTheDocument()
    expect(screen.queryByText(message)).toBeNull()
  })
})
