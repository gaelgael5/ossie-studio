import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ParsingProfilesPage } from './ParsingProfilesPage'

// Profils de parsing (Gael, 08/12/2026) : des parseurs regroupés sous un nom ; un parseur
// peut être dans plusieurs profils.

const PLUGINS = [
  { id: 'csharp', label: 'C#', globs: ['**/*.cs'] },
  { id: 'typescript', label: 'TypeScript', globs: ['**/*.ts'] },
  { id: 'markdown', label: 'Documents Markdown', globs: ['**/*.md'] },
]

function setup(capabilities: string[]) {
  const calls: { method: string; url: string; body?: string }[] = []
  let profiles = [{ slug: 'tous', label: 'Tous les parseurs', parsers: ['csharp', 'typescript', 'markdown'] }]
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, url, body: init?.body as string | undefined })
      let body: unknown = {}
      if (url === '/api/session') body = { authenticated: true, capabilities }
      else if (url === '/api/parsing/code-plugins') body = { plugins: PLUGINS }
      else if (url === '/api/parsing/profiles' && method === 'GET') body = { profiles }
      else if (url === '/api/parsing/profiles' && method === 'POST') {
        body = JSON.parse(init!.body as string)
        profiles = [...profiles, body as (typeof profiles)[number]]
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ParsingProfilesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Profils de parsing (08/12/2026)', () => {
  it('créer un profil : libellé, slug déduit, parseurs cochés dans l’ordre de l’installation', async () => {
    const calls = setup(['parsing:read', 'parsing:manage'])
    const seeded = await screen.findByRole('region', { name: 'Tous les parseurs' })
    expect(within(seeded).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'C#',
      'TypeScript',
      'Documents Markdown',
    ])
    await userEvent.click(screen.getByRole('button', { name: '+ Nouveau profil' }))
    const panel = screen.getByRole('region', { name: 'Nouveau profil de parsing' })
    await userEvent.type(within(panel).getByLabelText('Libellé'), 'Front web')
    const save = within(panel).getByRole('button', { name: 'Enregistrer' })
    expect(save).toBeDisabled()
    await userEvent.click(within(panel).getByRole('checkbox', { name: /Documents Markdown/ }))
    await userEvent.click(within(panel).getByRole('checkbox', { name: /TypeScript/ }))
    await userEvent.click(save)
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toEqual({
      slug: 'front-web',
      label: 'Front web',
      parsers: ['typescript', 'markdown'],
    })
    expect(await screen.findByRole('region', { name: 'Front web' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Nouveau profil de parsing' })).not.toBeInTheDocument()
  })

  it('sans « parsing:manage » : profils visibles, ni création ni modification', async () => {
    setup(['parsing:read'])
    expect(await screen.findByRole('region', { name: 'Tous les parseurs' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Nouveau profil' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Modifier' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer' })).not.toBeInTheDocument()
  })
})
