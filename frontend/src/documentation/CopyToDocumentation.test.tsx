import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CopyToDocumentation, suggestedCopySlug } from './CopyToDocumentation'

// « Copier dans la documentation », sur un document de l'Explorateur raw (ticket b390e4c0).

const BASE = '/api/spaces/s1/branches/b1/documentation'

function setup(options: { capabilities?: string[]; refuse?: { status: number; error: string; error_args: Record<string, unknown> } } = {}) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['sources:read', 'documentation:read', 'documentation:write']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let status = 200
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities }
      else if (path === BASE) {
        body = {
          directories: [
            { id: 'guides', parent: '', slug: 'guides', title: 'Guides', state: null },
            { id: 'guides/crm', parent: 'guides', slug: 'crm', title: 'CRM', state: null },
          ],
          documents: [],
          problems: [],
        }
      } else if (path === `${BASE}/copies` && method === 'POST') {
        if (options.refuse) {
          status = options.refuse.status
          body = { error: options.refuse.error, error_args: options.refuse.error_args, detail: 'x' }
        } else {
          const req = JSON.parse(String(init?.body)) as { directory: string; slug: string }
          status = 201
          body = { id: req.directory ? `${req.directory}/${req.slug}` : req.slug, nature: 'raw_copy' }
        }
      }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CopyToDocumentation spaceId="s1" branchId="b1" source="crm" path="docs/Guide.md" title="Guide du CRM" />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Copier un document de raw dans la Documentation (ticket b390e4c0)', () => {
  it('le slug proposé vient du titre, à défaut du nom du fichier', () => {
    expect(suggestedCopySlug('Guide du CRM', 'docs/Guide.md')).toBe('guide-du-crm')
    expect(suggestedCopySlug('', 'docs/Lisez-Moi.md')).toBe('lisez-moi')
  })

  it('l’action demande le répertoire, copie, puis donne le lien vers la copie', async () => {
    const calls = setup()
    await userEvent.click(await screen.findByRole('button', { name: 'Copier dans la documentation' }))
    const dialog = screen.getByRole('dialog', { name: 'Copier « Guide du CRM » dans la documentation' })
    const directory = within(dialog).getByLabelText('Répertoire')
    await waitFor(() =>
      expect(within(directory).getAllByRole('option').map((o) => o.textContent)).toEqual([
        'Racine de la documentation',
        'Guides',
        'Guides › CRM',
      ]),
    )
    await userEvent.selectOptions(directory, 'guides/crm')
    // Le titre est celui de l'original, figé ; le nom dans le dépôt s'en déduit.
    expect(within(dialog).getByLabelText('Titre')).toHaveValue('Guide du CRM')
    expect(within(dialog).getByLabelText('Titre')).toHaveAttribute('readonly')
    expect(within(dialog).getByLabelText('Nom dans le dépôt (slug)')).toHaveValue('guide-du-crm')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Copier' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toEqual({
      source: 'crm',
      path: 'docs/Guide.md',
      directory: 'guides/crm',
      slug: 'guide-du-crm',
    })
    const link = screen.getByRole('link', { name: 'guides/crm/guide-du-crm' })
    expect(link).toHaveAttribute('href', '/documentation?doc=guides%2Fcrm%2Fguide-du-crm')
    expect(screen.getByRole('img', { name: 'Copie d’un document de source' })).toBeInTheDocument()
    // Le même document se copie une seconde fois, ailleurs.
    expect(screen.getByRole('button', { name: 'Copier dans la documentation' })).toBeEnabled()
  })

  it('un slug déjà pris : le refus s’affiche, la fenêtre reste', async () => {
    setup({ refuse: { status: 409, error: 'documentation_document_exists', error_args: { id: 'guide-du-crm' } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Copier dans la documentation' }))
    const dialog = screen.getByRole('dialog', { name: /Copier « Guide du CRM »/ })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Copier' }))
    expect(await within(dialog).findByText('Un document existe déjà à l’emplacement « guide-du-crm ».')).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('sans le droit d’écrire la Documentation, l’action n’est pas proposée', async () => {
    const calls = setup({ capabilities: ['sources:read', 'documentation:read'] })
    await waitFor(() => expect(calls.some((c) => c.path === '/api/session')).toBe(true))
    expect(screen.queryByRole('button', { name: 'Copier dans la documentation' })).not.toBeInTheDocument()
  })
})
