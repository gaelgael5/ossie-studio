import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { RawObjectItem } from '../apiClient'
import { RetainFolderBar, retainableObjects } from './RawRetainFolder'

// Retenir un schéma de base entier depuis son dossier (Gael, 08/12/2026).

vi.mock('../kindRights', async (actual) => ({
  ...(await actual<typeof import('../kindRights')>()),
  useKindRights: () => () => true,
}))

function obj(file: string, badges: RawObjectItem['badges'] = [], excluded_by = ''): RawObjectItem {
  return {
    file,
    title: file,
    kind: 'table',
    fields: 2,
    origin: '',
    parser: '',
    badges,
    excluded_by,
    visibility: '',
    visibility_source: '',
    tags: [],
  }
}

const OBJECTS = [
  obj('sales-orders.schema.yaml'),
  obj('sales-customers.schema.yaml'),
  obj('sales-v-revenue.schema.yaml', ['retained']),
  obj('sales-tmp.schema.yaml', ['excluded'], 'SALES/TMP*'),
]

afterEach(() => vi.unstubAllGlobals())

describe('RetainFolderBar', () => {
  it('ni les objets déjà retenus, ni les exclus', () => {
    expect(retainableObjects(OBJECTS).map((o) => o.file)).toEqual(['sales-orders.schema.yaml', 'sales-customers.schema.yaml'])
  })

  it('retient les objets du dossier en un appel, après confirmation', async () => {
    const bodies: unknown[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        if (path.endsWith('/curation/retain-many')) {
          bodies.push(JSON.parse(String(init?.body)))
          return Promise.resolve(
            new Response(JSON.stringify({ ok: true, commit: 'c1', retained: ['a', 'b'], domain_changes: [] })),
          )
        }
        return Promise.resolve(new Response('{}'))
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RetainFolderBar spaceId="s1" branchId="b1" slug="snow" folderName="SALES" objects={OBJECTS} />
      </QueryClientProvider>,
    )
    expect(screen.getByText('2 objets de « SALES » ne sont pas encore dans la Curation.')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Retenir les 2 objets du dossier' }))
    expect(bodies).toEqual([])
    await user.click(screen.getByRole('button', { name: 'Retenir les 2' }))
    await waitFor(() => expect(screen.getByText('2 assets créés.')).toBeInTheDocument())
    expect(bodies).toEqual([{ paths: ['sales-orders.schema.yaml', 'sales-customers.schema.yaml'] }])
  })

  it('retenir relit le compteur du brouillon et la Curation (ticket aa63e0f2)', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string) =>
        Promise.resolve(
          new Response(
            path.endsWith('/curation/retain-many')
              ? JSON.stringify({ ok: true, commit: 'c1', retained: ['a', 'b'], domain_changes: [] })
              : '{}',
          ),
        ),
      ),
    )
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RetainFolderBar spaceId="s1" branchId="b1" slug="snow" folderName="SALES" objects={OBJECTS} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Retenir les 2 objets du dossier' }))
    await user.click(screen.getByRole('button', { name: 'Retenir les 2' }))
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    // « curation » ne nommait aucune lecture : ce sont celles de la Curation qui sont relues.
    for (const key of ['draftChanges', 'curationAssets', 'curationAsset'])
      expect(invalidated).toHaveBeenCalledWith({ queryKey: [key] })
    invalidated.mockRestore()
  })
})
