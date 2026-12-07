import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { AboutPage } from './AboutPage'

// Page « À propos » (Gael, 07/12/2026) : branche, commit et date de l'image, lien GitHub.

function setup(body: object) {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <AboutPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

const REPO = 'https://github.com/gaelgael5/ossie-studio'

describe('AboutPage', () => {
  it('montre la branche, le commit abrégé lié à GitHub, la date et le lien du dépôt', async () => {
    setup({ branch: 'main', commit: '351e09f9d487eee492a6b53ef9be7675bec522ac', built_at: '2026-12-07T07:10:40Z', repository_url: REPO })
    expect(await screen.findByText('main')).toBeInTheDocument()
    const commit = screen.getByRole('link', { name: '351e09f' })
    expect(commit).toHaveAttribute('href', `${REPO}/commit/351e09f9d487eee492a6b53ef9be7675bec522ac`)
    expect(screen.getByText(/2026/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ossie-studio sur GitHub' })).toHaveAttribute('href', REPO)
  })

  it('hors image : les valeurs sont dites non renseignées, le lien GitHub reste', async () => {
    setup({ branch: '', commit: '', built_at: '', repository_url: REPO })
    expect(await screen.findAllByText('non renseigné')).toHaveLength(3)
    expect(screen.getByText(/ne tourne pas depuis une image/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ossie-studio sur GitHub' })).toHaveAttribute('href', REPO)
  })
})
