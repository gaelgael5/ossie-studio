import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LicencesPage, isCopyleft } from './LicencesPage'

// Ticket d66ecb98 : page « Licences ».

const SERVER = {
  generated_at: 'x',
  components: [
    { name: 'fastapi', version: '0.115.0', license: 'MIT', url: 'https://fastapi.tiangolo.com', text: 'MIT License\nCopyright (c) Sebastián' },
    { name: 'mystere', version: '1.0', license: '', url: '', text: '' },
  ],
}
const FRONT = {
  generated_at: 'x',
  components: [
    { name: 'react', version: '18.3.1', license: 'MIT', url: '', text: 'MIT' },
    { name: 'libgpl', version: '2.0', license: 'LGPL-3.0', url: '', text: 'GNU LESSER' },
  ],
}

function setup(front: unknown = FRONT, server: unknown = SERVER) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      const body = path === '/api/licences' ? JSON.stringify({ server }) : path === '/licences-interface.json' ? JSON.stringify(front) : ''
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(body) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <LicencesPage />
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('Page « Licences » (ticket d66ecb98)', () => {
  it('serveur et interface, version, licence, texte complet dépliable, compteur par licence', async () => {
    setup()
    const server = await screen.findByRole('region', { name: 'Serveur' })
    expect(await within(server).findByRole('link', { name: 'fastapi' })).toHaveAttribute('href', 'https://fastapi.tiangolo.com')
    expect(within(server).getByText('0.115.0')).toBeInTheDocument()
    expect(within(server).getByText('licence à vérifier')).toBeInTheDocument()
    expect(within(server).getByText('texte non fourni par le paquet')).toBeInTheDocument()
    await userEvent.click(within(server).getAllByText('Lire la licence')[0] as HTMLElement)
    expect(within(server).getByText(/Copyright \(c\) Sebastián/)).toBeVisible()
    const front = screen.getByRole('region', { name: 'Interface' })
    expect(within(front).getByText(/copyleft, à examiner/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'MIT · 2' })).toBeInTheDocument()
  })

  it('recherche par nom ou par licence ; un compteur cliqué filtre sur sa licence', async () => {
    setup()
    await screen.findByRole('link', { name: 'fastapi' })
    await userEvent.type(screen.getByRole('searchbox', { name: 'Rechercher par nom ou par licence' }), 'react')
    expect(screen.queryByRole('link', { name: 'fastapi' })).not.toBeInTheDocument()
    expect(screen.getByText('react')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'LGPL-3.0 · 1' }))
    expect(screen.getByText('libgpl')).toBeInTheDocument()
    expect(screen.queryByText('react')).not.toBeInTheDocument()
  })

  it('listes absentes (développement) : la page le dit, sans erreur', async () => {
    setup('<!doctype html>', null)
    expect(await screen.findAllByText('Liste non produite ici : elle est générée à la construction de l’image.')).toHaveLength(2)
  })

  it('copyleft repéré : GPL, LGPL, AGPL ; pas MIT ni Apache', () => {
    expect(['GPL-3.0', 'LGPL-2.1', 'AGPL-3.0', 'MIT OR GPL-2.0'].every(isCopyleft)).toBe(true)
    expect(['MIT', 'Apache-2.0', 'BSD-3-Clause'].some(isCopyleft)).toBe(false)
  })
})
