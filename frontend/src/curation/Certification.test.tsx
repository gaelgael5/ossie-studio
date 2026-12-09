import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CertificationBadge, CertificationPanel } from './Certification'

const CHOICES = [
  { id: 'or', name: 'Or', rank: 1, icon: '', tag: 'certification/or', restricted: true, description: '' },
  { id: 'argent', name: 'Argent', rank: 2, icon: '', tag: 'certification/argent', restricted: false, description: '' },
]

function panel(canCertify: boolean) {
  const calls: { path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push({ path, body: init?.body as string | undefined })
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve('{"ok":true,"commit":"draft:1"}') })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <CertificationPanel
          spaceId="s1"
          branchId="b1"
          source="app"
          path="order.schema.yaml"
          current={null}
          choices={CHOICES}
          canWrite
          canCertify={canCertify}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Certification d’un asset (ticket bee7bfb1)', () => {
  it('niveau restreint grisé sans la capacité ; un niveau ouvert s’assigne', async () => {
    // Ticket aa63e0f2 : l'écriture relit aussi le compteur du brouillon de l'en-tête.
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const calls = panel(false)
    expect(screen.getByRole('radio', { name: /Or/ })).toBeDisabled()
    await userEvent.setup().click(screen.getByRole('radio', { name: /Argent/ }))
    await waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0].path).toBe('/api/spaces/s1/branches/b1/sources/app/curation/certification')
    expect(JSON.parse(calls[0].body!)).toEqual({ path: 'order.schema.yaml', certification: 'argent' })
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draftChanges'] })
    invalidated.mockRestore()
  })

  it('avec la capacité, le niveau restreint est proposé', () => {
    panel(true)
    expect(screen.getByRole('radio', { name: /Or/ })).toBeEnabled()
  })

  it('le badge signale deux niveaux portés', () => {
    render(
      <MemoryRouter>
        <CertificationBadge
          certification={{ id: 'argent', name: 'Argent', rank: 2, icon: '', tag: 'certification/argent', conflict: true }}
        />
      </MemoryRouter>,
    )
    expect(screen.getByRole('link', { name: 'Argent' })).toHaveAttribute('href', '/governance/certifications')
    expect(screen.getByText('deux niveaux')).toBeInTheDocument()
  })
})
