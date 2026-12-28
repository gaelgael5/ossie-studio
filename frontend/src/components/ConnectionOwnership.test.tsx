import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { AttachSpace, OwnerBadge } from './ConnectionOwnership'

// Connexions par personne (Gael, 08/12/2026). Elles ne se partagent pas (ticket d6c0e8f2) :
// ce qui se partage, ce sont les connexions d'un espace. Ticket 88bc0595 : une connexion
// personnelle est déclarée dans un espace ; celle d'avant se rattache à l'un d'eux.

afterEach(() => vi.unstubAllGlobals())

describe('ConnectionOwnership', () => {
  it('dit à qui est la connexion, sans aucune mention de partage', () => {
    render(
      <>
        <OwnerBadge connection={{ owner: 'me' }} />
        <OwnerBadge connection={{ owner: 'application' }} />
      </>,
    )
    expect(screen.getByText('à moi')).toBeInTheDocument()
    expect(screen.getByText('application')).toBeInTheDocument()
    expect(screen.queryByText(/partag/i)).not.toBeInTheDocument()
  })

  it('montre l’espace, le propriétaire d’une autre personne, et ce qui reste à rattacher', () => {
    render(
      <>
        <OwnerBadge connection={{ owner: 'person', owner_label: 'ana@example.org', space_name: 'Librairie' }} />
        <OwnerBadge connection={{ owner: 'me', needs_space: true }} />
      </>,
    )
    expect(screen.getByText('ana@example.org')).toBeInTheDocument()
    expect(screen.getByText('Librairie')).toBeInTheDocument()
    expect(screen.getByText('à rattacher à un espace')).toBeInTheDocument()
  })

  it('rattache une connexion d’avant à l’un des espaces de son propriétaire', async () => {
    const calls: { method: string; path: string; body?: unknown }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        const method = init?.method ?? 'GET'
        calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined })
        const body = method === 'GET' ? { spaces: [{ id: 's1', name: 'Librairie' }] } : {}
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const invalidate = vi.fn(() => Promise.resolve())
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <AttachSpace kind="database" connectionId="c1" invalidate={invalidate} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Rattacher à un espace' }))
    await screen.findByRole('option', { name: 'Librairie' })
    expect(screen.getByRole('button', { name: 'Rattacher' })).toBeDisabled()
    await user.selectOptions(screen.getByLabelText('Espace'), 's1')
    await user.click(screen.getByRole('button', { name: 'Rattacher' }))
    await waitFor(() => expect(invalidate).toHaveBeenCalled())
    expect(calls).toEqual([
      { method: 'GET', path: '/api/db-connections/c1/spaces', body: undefined },
      { method: 'POST', path: '/api/db-connections/c1/space', body: { space_id: 's1' } },
    ])
  })
})
