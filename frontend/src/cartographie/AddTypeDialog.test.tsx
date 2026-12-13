import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AddTypeDialog } from './AddTypeDialog'
import type { CartoCatalog } from '../apiClient'

// Fenêtre « Ajouter un type » : le trigramme du type (`x-trigram`, ticket 68e9dbd1) est
// obligatoire, unique parmi les types, et va dans l’aperçu du fichier et dans l’ajout.

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 12h20"/></svg>'
const CATALOG = {
  archimate: '3.2',
  layers: [{ key: 'application', label: 'Application' }],
  base: [{ name: 'cle', type: 'string', required: true }],
  types: [
    { name: 'ApplicationComponent', kind: 'element', layer: 'application', label: 'Composant applicatif', definition: 'Déf.', icon: ICON, attributes: [], relations: [] },
  ],
} as unknown as CartoCatalog
const TYPES = [{ slug: 'application', title: 'Application', trigram: 'APP' }]

afterEach(() => vi.unstubAllGlobals())

function setup(options: { refuse?: Record<string, unknown> } = {}) {
  const calls: { method: string; path: string; body?: Record<string, unknown> }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const sent = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined
      calls.push({ method, path, body: sent })
      if (path === `${BASE}/types/apercu`)
        return Promise.resolve({
          ok: true,
          status: 200,
          text: () => Promise.resolve(JSON.stringify({ path: 'cartographie/types/composant.schema.yaml', yaml: `x-trigram: ${String(sent?.trigram ?? '').toUpperCase()}\n`, problems: [] })),
        })
      if (path === `${BASE}/types` && method === 'POST' && options.refuse)
        return Promise.resolve({ ok: false, status: 400, text: () => Promise.resolve(JSON.stringify(options.refuse)) })
      return Promise.resolve({ ok: true, status: 201, text: () => Promise.resolve(JSON.stringify({ type: {}, revision: 'draft:1' })) })
    }),
  )
  const onClose = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AddTypeDialog spaceId="s1" branchId="b1" catalog={CATALOG} types={TYPES} onClose={onClose} />
    </QueryClientProvider>,
  )
  return { calls, onClose }
}

describe('Ajouter un type — trigramme obligatoire (ticket 68e9dbd1)', () => {
  it('l’ajout reste grisé sans trigramme, mal formé ou pris ; « cmp » part avec l’ajout et l’aperçu', async () => {
    const { calls, onClose } = setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: /Composant applicatif/ }))
    const submit = screen.getByRole('button', { name: 'Ajouter' })
    const field = screen.getByRole('textbox', { name: 'Trigramme' })
    expect(field).toBeRequired()
    expect(submit).toBeDisabled()
    await user.type(field, 'ap1')
    expect(screen.getByText('Exactement trois lettres A-Z (ex. APP), sans chiffre ni accent.')).toBeInTheDocument()
    expect(submit).toBeDisabled()
    await user.clear(field)
    await user.type(field, 'app')
    expect(screen.getByText('Trigramme déjà porté par le type Application (application).')).toBeInTheDocument()
    expect(submit).toBeDisabled()
    await user.clear(field)
    await user.type(field, 'cmp')
    expect(submit).toBeEnabled()
    expect(await screen.findByText('x-trigram: CMP')).toBeInTheDocument()
    await user.click(submit)
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    const created = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/types`)
    expect(created?.body).toMatchObject({ archimate: 'ApplicationComponent', trigram: 'cmp' })
    expect(created?.body).not.toHaveProperty('description')
  })

  it('la description part avec l’ajout ; vide, elle n’est pas envoyée (Gael, 13/12/2026)', async () => {
    const { calls, onClose } = setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: /Composant applicatif/ }))
    await user.type(screen.getByRole('textbox', { name: 'Trigramme' }), 'cmp')
    await user.type(screen.getByRole('textbox', { name: 'Description' }), '  Les composants du SI.  ')
    await user.click(screen.getByRole('button', { name: 'Ajouter' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    const created = calls.find((c) => c.method === 'POST' && c.path === `${BASE}/types`)
    expect(created?.body).toMatchObject({ trigram: 'cmp', description: 'Les composants du SI.' })
  })

  it('un refus du serveur sur le trigramme est montré sous le champ', async () => {
    setup({
      refuse: {
        error: 'carto_type_invalid',
        error_args: { problems: [{ path: 'cartographie/types/composant.schema.yaml', code: 'type_trigram_taken', field: 'x-trigram', detail: 'Autre (autre)' }] },
      },
    })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: /Composant applicatif/ }))
    await user.type(screen.getByRole('textbox', { name: 'Trigramme' }), 'aut')
    await user.click(screen.getByRole('button', { name: 'Ajouter' }))
    expect(await screen.findByText('trigramme déjà porté par le type Autre (autre)')).toBeInTheDocument()
  })
})
