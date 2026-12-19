import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ContratDuplicates } from '../apiClient'
import { DuplicatesPanel } from './DuplicatesPanel'

// « Rechercher les doublons » (Gael, 18/12/2026) : les lignes proposées, cochées d'office,
// à décocher, puis « Associer » sur la ligne. Une librairie inventée.

const item = (key: string, name: string) => ({ key, name, format: 'openapi' as const, domain: 'ventes', domain_label: 'Ventes', latest_version: 'v1' })

const FOUND: ContratDuplicates = {
  groups: [
    {
      contracts: [item('CTR-LIVRES', 'Livres'), item('CTR-LIVRES-GW', 'Livres passerelle'), item('CTR-CATALOGUE', 'Catalogue')],
      pairs: [
        { a: 'CTR-LIVRES', b: 'CTR-LIVRES-GW', reasons: ['same_content', 'methods'], methods_share: 1 },
        { a: 'CTR-CATALOGUE', b: 'CTR-LIVRES', reasons: ['methods'], methods_share: 0.75 },
      ],
    },
    {
      contracts: [
        { ...item('CTR-AUTEURS', 'Auteurs'), owner: 'application/APP-BOUTIQUE' },
        { ...item('CTR-AUTEURS-V2', 'Auteurs v2'), owner: 'application/APP-STOCK' },
      ],
      owners_differ: true,
      pairs: [{ a: 'CTR-AUTEURS', b: 'CTR-AUTEURS-V2', reasons: ['name'] }],
    },
  ],
}

function setup(body: ContratDuplicates = FOUND) {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })),
  )
  const onCompare = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <DuplicatesPanel spaceId="s1" branchId="b1" onClose={() => undefined} onCompare={onCompare} />
    </QueryClientProvider>,
  )
  return { onCompare }
}

afterEach(() => vi.unstubAllGlobals())

describe('doublons présumés des contrats', () => {
  it('une ligne par association, tout coché, avec la raison de chaque paire', async () => {
    setup()
    const rows = await screen.findAllByRole('group', { name: /^Association proposée/ })
    expect(rows).toHaveLength(2)
    expect(within(rows[0]).getAllByRole('checkbox').every((c) => (c as HTMLInputElement).checked)).toBe(true)
    expect(within(rows[0]).getByText('Livres et Livres passerelle : même contenu, 100 % de méthodes en commun')).toBeInTheDocument()
    expect(within(rows[1]).getByText('Auteurs et Auteurs v2 : nom proche')).toBeInTheDocument()
    expect(screen.getByText('2 associations proposées')).toBeInTheDocument()
  })

  it('décocher un contrat le retire de l’association ; moins de deux : bouton grisé', async () => {
    const { onCompare } = setup()
    const [row] = await screen.findAllByRole('group', { name: /^Association proposée/ })
    const user = userEvent.setup()
    await user.click(within(row).getByRole('checkbox', { name: /Catalogue/ }))
    await user.click(within(row).getByRole('button', { name: 'Associer (2)' }))
    expect(onCompare).toHaveBeenCalledWith(['CTR-LIVRES', 'CTR-LIVRES-GW'])
    await user.click(within(row).getByRole('checkbox', { name: /Livres passerelle/ }))
    expect(within(row).getByRole('button', { name: 'Associer (1)' })).toBeDisabled()
  })

  it('les propriétaires de chaque contrat, et une alerte quand ils diffèrent', async () => {
    setup()
    const rows = await screen.findAllByRole('group', { name: /^Association proposée/ })
    expect(within(rows[0]).getAllByText('Sans propriétaire')).toHaveLength(3)
    expect(within(rows[0]).queryByText(/Propriétaires différents/)).toBeNull()
    expect(within(rows[1]).getByText('Propriétaire : application/APP-BOUTIQUE')).toBeInTheDocument()
    expect(within(rows[1]).getByText(/Propriétaires différents/)).toBeInTheDocument()
  })

  it('aucun doublon : le dit', async () => {
    setup({ groups: [] })
    expect(await screen.findByText(/Aucun doublon présumé/)).toBeInTheDocument()
  })
})
