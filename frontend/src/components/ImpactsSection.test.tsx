import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../apiClient'
import { ImpactsSection } from './ImpactsSection'

// Comme la page Publier : la requête « readiness » (clé de PublishPage, avec son tampon de
// validation en quatrième position) à côté du bloc des impacts.
function Readiness() {
  const r = useQuery({ queryKey: ['readiness', 's1', 'b1', 'tampon'], queryFn: () => api.publishReadiness('s1', 'b1') })
  return <p data-testid="reasons">{(r.data?.reasons ?? []).join(',')}</p>
}

/** Serveur doublé : `paths` impacts en attente ; la vérification échoue si `failVerify`. */
function stubImpacts(paths: string[], failVerify = false): string[] {
  const verified = new Set<string>()
  const calls: string[] = []
  vi.stubGlobal('fetch', vi.fn((path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push(`${method} ${path}`)
    const pending = () => paths.filter((p) => !verified.has(p)).length
    let body: unknown = {}
    let status = 200
    if (path.endsWith('/draft/impacts/verify')) {
      if (failVerify) {
        status = 500
        body = { detail: { code: 'internal', message: 'panne' } }
      } else {
        const target = JSON.parse(String(init?.body)).path as string
        verified.add(target)
        body = { path: target, verified: true }
      }
    } else if (path.endsWith('/draft/impacts')) {
      body = { impacts: paths.map((p) => ({ path: p, reads: ['y.yaml'], rules: [], verified: verified.has(p) })), pending: pending() }
    } else if (path.endsWith('/draft/readiness')) {
      body = { ok: pending() === 0, reasons: pending() === 0 ? [] : ['impacts_pending'], conflicts: [], validation: {} }
    }
    return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
  }))
  return calls
}

function renderWithReadiness() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <Readiness />
      <ImpactsSection spaceId="s1" branchId="b1" />
    </QueryClientProvider>,
  )
}

const reasons = () => screen.getByTestId('reasons').textContent

describe('ImpactsSection : l’état de publication suit « Vérifié » (ticket b77bcb5b)', () => {
  it('dernier impact marqué vérifié : la raison « impacts » disparaît de l’état de publication', async () => {
    stubImpacts(['x.yaml'])
    renderWithReadiness()
    await waitFor(() => expect(reasons()).toBe('impacts_pending'))
    await userEvent.click(await screen.findByRole('button', { name: 'Vérifié, rien à corriger' }))
    await waitFor(() => expect(reasons()).toBe(''))
  })

  it('deux impacts : le premier vérifié laisse la raison, le second la lève', async () => {
    const calls = stubImpacts(['x.yaml', 'z.yaml'])
    renderWithReadiness()
    await waitFor(() => expect(reasons()).toBe('impacts_pending'))
    await userEvent.click((await screen.findAllByRole('button', { name: 'Vérifié, rien à corriger' }))[0])
    await waitFor(() => expect(calls.filter((c) => c.endsWith('/draft/readiness'))).toHaveLength(2))
    expect(reasons()).toBe('impacts_pending')
    await userEvent.click(await screen.findByRole('button', { name: 'Vérifié, rien à corriger' }))
    await waitFor(() => expect(reasons()).toBe(''))
  })

  it('vérification refusée : l’erreur est dans le bloc et l’état de publication n’est pas relu', async () => {
    const calls = stubImpacts(['x.yaml'], true)
    renderWithReadiness()
    await waitFor(() => expect(reasons()).toBe('impacts_pending'))
    await userEvent.click(await screen.findByRole('button', { name: 'Vérifié, rien à corriger' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(calls.filter((c) => c.endsWith('/draft/readiness'))).toHaveLength(1)
    expect(reasons()).toBe('impacts_pending')
  })

  it('sans la page Publier (bandeau du brouillon) : la vérification passe sans erreur ni lecture de l’état', async () => {
    const calls = stubImpacts(['x.yaml'])
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <ImpactsSection spaceId="s1" branchId="b1" />
      </QueryClientProvider>,
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Vérifié, rien à corriger' }))
    await screen.findByText('vérifié')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(calls.some((c) => c.endsWith('/draft/readiness'))).toBe(false)
  })
})

afterEach(() => vi.unstubAllGlobals())

describe('ImpactsSection', () => {
  it('liste les impacts et marque « vérifié »', async () => {
    let verified = false
    const calls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        calls.push(`${init?.method ?? 'GET'} ${path}`)
        if (init?.method === 'POST') verified = true
        const body =
          init?.method === 'POST'
            ? { path: 'a', verified: true }
            : {
                impacts: [{ path: 'sources/s/assets/U.schema.yaml', reads: ['sources/s/raw/U.schema.yaml'], rules: ['raw_asset'], verified }],
                pending: verified ? 0 : 1,
              }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const user = userEvent.setup()
    render(
      <QueryClientProvider client={client}>
        <ImpactsSection spaceId="s1" branchId="b1" />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(screen.getByText('Impacts à traiter : 1')).toBeInTheDocument())
    expect(screen.getByText('lit sources/s/raw/U.schema.yaml')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Vérifié, rien à corriger' }))
    await waitFor(() => expect(screen.getByText('vérifié')).toBeInTheDocument())
    expect(calls).toContain('POST /api/spaces/s1/branches/b1/draft/impacts/verify')
  })
})
