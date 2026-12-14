import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { ContratDomain } from '../apiClient'
import { DomainLinksSection } from './DomainLinksSection'

// Liens d'un domaine de contrats (Gael, 07/12/2026 : « référencer des liens URL », par exemple
// vers un portail développeur).

const URL_LINKS = '/api/spaces/s1/branches/b1/contrats/domaines/ventes/liens'

function setup(domain: ContratDomain, editable = true) {
  const puts: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (path === URL_LINKS && init?.method === 'PUT') {
        const sent = JSON.parse(String(init.body)) as { links: unknown[] }
        puts.push(sent)
        body = { domain: { ...domain, links: sent.links }, revision: 'r' }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <DomainLinksSection spaceId="s1" branchId="b1" domain={domain} editable={editable} />
    </QueryClientProvider>,
  )
  return puts
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('Liens d’un domaine de contrats', () => {
  it('ajoute un lien (libellé et adresse) ; une ligne vide est écartée', async () => {
    const puts = setup({ slug: 'ventes', label: 'Ventes', contracts: 0, links: [] })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Ajouter un lien' }))
    await user.type(screen.getByLabelText('Libellé du lien 1'), 'Portail développeur')
    await user.type(screen.getByLabelText('Adresse du lien 1'), 'https://dev.example.com')
    await user.click(screen.getByRole('button', { name: '+ Un autre lien' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() =>
      expect(puts).toEqual([{ links: [{ label: 'Portail développeur', url: 'https://dev.example.com' }] }]),
    )
  })

  it('les liens s’ouvrent dans un nouvel onglet ; on en retire un', async () => {
    const puts = setup({
      slug: 'ventes',
      label: 'Ventes',
      contracts: 1,
      links: [
        { label: 'Portail', url: 'https://dev.example.com' },
        { label: 'Wiki', url: 'https://wiki.example.com' },
      ],
    })
    const link = screen.getByRole('link', { name: 'Portail' })
    expect(link).toHaveAttribute('href', 'https://dev.example.com')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    // En vignette : l'adresse en description (survol), le libellé pour nom.
    expect(link).toHaveAttribute('title', 'https://dev.example.com')
    expect(link).toHaveAccessibleName('Portail')
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier les liens' }))
    await user.click(screen.getByRole('button', { name: 'Retirer le lien 1' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toEqual([{ links: [{ label: 'Wiki', url: 'https://wiki.example.com' }] }]))
  })

  it('sans « Contrats : modifier » et sans lien : rien ne s’affiche', () => {
    setup({ slug: 'ventes', label: 'Ventes', contracts: 0, links: [] }, false)
    expect(screen.queryByRole('region', { name: 'Liens' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Ajouter un lien' })).toBeNull()
  })
})
