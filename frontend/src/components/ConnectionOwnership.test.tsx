import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import { OwnerBadge, ShareButton, canManage } from './ConnectionOwnership'

// Connexions par personne (Gael, 08/12/2026).

function wrap(node: React.ReactNode) {
  return render(<QueryClientProvider client={new QueryClient()}>{node}</QueryClientProvider>)
}

describe('ConnectionOwnership', () => {
  it('dit à qui est la connexion', () => {
    wrap(
      <>
        <OwnerBadge connection={{ id: 'a', owner: 'me', shared: true, can_manage: true }} />
        <OwnerBadge connection={{ id: 'b', owner: 'other', shared: true, can_manage: false }} />
      </>,
    )
    expect(screen.getByText('à moi · partagée')).toBeInTheDocument()
    expect(screen.getByText('partagée avec moi')).toBeInTheDocument()
    expect(canManage({ id: 'b', can_manage: false })).toBe(false)
    expect(canManage({ id: 'c' })).toBe(true)
  })

  it('partage sa connexion ; rien pour celle d’un autre', async () => {
    const share = vi.fn(() => Promise.resolve({}))
    const done = vi.fn()
    const { rerender } = wrap(
      <ShareButton connection={{ id: 'a', owner: 'me', shared: false, can_manage: true }} share={share} onDone={done} onError={() => {}} />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Partager' }))
    await waitFor(() => expect(share).toHaveBeenCalledWith('a', true))
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <ShareButton connection={{ id: 'b', owner: 'other', shared: true, can_manage: false }} share={share} onDone={done} onError={() => {}} />
      </QueryClientProvider>,
    )
    expect(screen.queryByRole('button', { name: /partager/i })).not.toBeInTheDocument()
  })
})
