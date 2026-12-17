import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, onRightsChanged, setCurrentWorkspace } from './apiClient'
import { ASSET, RULES, useKindRights } from './kindRights'
import { useSpaceCapabilities } from './spaceCapabilities'

// Ticket 86c29891 : les boutons d'écriture d'un écran d'espace suivent les droits de CET
// espace (`/api/spaces/{id}/me`), jamais l'union de tous les espaces de la session.

type Route = unknown | (() => Promise<never>)

function mockFetch(routes: Record<string, Route>) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${path}`)
      const route = routes[path]
      if (typeof route === 'function') return (route as () => Promise<never>)()
      const found = path in routes
      return Promise.resolve({
        ok: found,
        status: found ? 200 : 500,
        text: () => Promise.resolve(JSON.stringify(found ? route : { error: 'boom' })),
      })
    }),
  )
  return calls
}

function wrap(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

// Une personne contributrice sur l'espace A, lectrice sur B : la session porte l'union.
const SESSION = {
  authenticated: true,
  capabilities: ['parsing:manage'],
  space_capabilities: ['referentiels:read', 'referentiels:write'],
}

function Probe({ spaceId }: { spaceId?: string | null }) {
  const space = useSpaceCapabilities(spaceId)
  return <p>{space.ready ? `prêt:${[...space.caps].sort().join(',')}` : `attente:${space.caps.length}`}</p>
}

afterEach(() => {
  vi.unstubAllGlobals()
  setCurrentWorkspace(null, null)
})

describe('useSpaceCapabilities', () => {
  it('lit les droits de l’espace et ceux de la session qui valent partout, jamais l’union', async () => {
    mockFetch({
      '/api/session': SESSION,
      '/api/spaces/a/me': { capabilities: ['referentiels:read', 'referentiels:write'] },
      '/api/spaces/b/me': { capabilities: ['referentiels:read'] },
    })
    wrap(
      <>
        <Probe spaceId="a" />
        <Probe spaceId="b" />
      </>,
    )
    expect(await screen.findByText('prêt:parsing:manage,referentiels:read,referentiels:write')).toBeInTheDocument()
    expect(await screen.findByText('prêt:parsing:manage,referentiels:read')).toBeInTheDocument()
  })

  it('n’accorde rien tant que /me n’a pas répondu', async () => {
    let answer: (v: unknown) => void = () => undefined
    const late = new Promise<unknown>((resolve) => {
      answer = resolve
    })
    mockFetch({
      '/api/session': SESSION,
      '/api/spaces/a/me': () => late as Promise<never>,
    })
    wrap(<Probe spaceId="a" />)
    // La session est lue, pas l'espace : aucune capacité, pas même l'union.
    await waitFor(() => expect(screen.getByText('attente:0')).toBeInTheDocument())
    answer({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ capabilities: ['referentiels:write'] })) })
    expect(await screen.findByText('prêt:parsing:manage,referentiels:write')).toBeInTheDocument()
  })

  it('n’accorde rien quand /me échoue', async () => {
    const calls = mockFetch({ '/api/session': SESSION })
    wrap(<Probe spaceId="a" />)
    await waitFor(() => expect(calls).toContain('GET /api/spaces/a/me'))
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.getByText('attente:0')).toBeInTheDocument()
  })

  it('sans espace, n’accorde rien et ne lit rien', async () => {
    const calls = mockFetch({ '/api/session': SESSION })
    wrap(<Probe spaceId={null} />)
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.getByText('attente:0')).toBeInTheDocument()
    expect(calls.some((c) => c.includes('/me'))).toBe(false)
  })

  it('sans argument, prend l’espace de l’en-tête', async () => {
    setCurrentWorkspace('b', 'main')
    mockFetch({ '/api/session': SESSION, '/api/spaces/b/me': { capabilities: ['referentiels:read'] } })
    wrap(<Probe />)
    expect(await screen.findByText('prêt:parsing:manage,referentiels:read')).toBeInTheDocument()
  })
})

function KindProbe() {
  const can = useKindRights('a')
  return <p>{String(can(ASSET, RULES))}</p>
}

describe('useKindRights, repli', () => {
  it('pendant la lecture de /kind-rights, rien n’est permis, même avec l’union', async () => {
    mockFetch({
      '/api/session': { authenticated: true, capabilities: [], space_capabilities: ['curation:rules'] },
      '/api/spaces/a/me': { capabilities: [] },
      '/api/spaces/a/kind-rights': () => new Promise(() => undefined) as Promise<never>,
    })
    wrap(<KindProbe />)
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.getByText('false')).toBeInTheDocument()
  })

  it('en échec, se replie sur les droits de l’espace, pas sur l’union', async () => {
    mockFetch({
      '/api/session': { authenticated: true, capabilities: [], space_capabilities: ['curation:rules'] },
      '/api/spaces/a/me': { capabilities: [] },
    })
    wrap(<KindProbe />)
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.getByText('false')).toBeInTheDocument()
  })
})

describe('onRightsChanged', () => {
  it('signale une écriture sur les équipes, les profils, les comptes ou les droits d’un espace', async () => {
    mockFetch({
      '/api/teams/t1': { ok: true },
      '/api/profiles/p1': { id: 'p1' },
      '/api/spaces/a/rights': { rights: [] },
      '/api/spaces/a/teams/t1': { teams: [] },
      '/api/users/u1/teams': { ok: true },
    })
    const seen = vi.fn()
    const off = onRightsChanged(seen)
    await api.renameTeam('t1', 'Acme')
    await api.attachSpaceTeam('a', 't1', 'p1')
    await api.grantSpaceRight('a', 'lecteur@example.com', 'spaces:admin')
    await api.addUserTeam('u1', 't1')
    expect(seen).toHaveBeenCalledTimes(4)
    // Une lecture, ou une écriture qui ne touche pas aux droits, ne dit rien.
    await api.listSpaceRights('a')
    expect(seen).toHaveBeenCalledTimes(4)
    off()
    await api.attachSpaceTeam('a', 't1', 'p1')
    expect(seen).toHaveBeenCalledTimes(4)
  })
})
