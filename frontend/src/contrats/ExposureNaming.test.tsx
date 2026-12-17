import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { ExposureNaming } from '../apiClient'
import { collectedFile } from '../pages/RawContractPage'
import { ExposurePanel } from './Exposure'

// Ticket 1ffc4aab : avec une règle de nommage sur la source, nom et clé viennent du serveur,
// et le contrat existant se reconnaît par la clé calculée, même quand son nom a été retouché.
// Exemples inventés : une boutique en ligne, une règle `{titre}` sans `Controller`.

const BASE = '/api/spaces/s1/branches/b1/contrats'
const FILE = 'PaniersController.code.openapi.yaml'

function contract(key: string, name: string, domain: string) {
  return {
    key, name, format: 'openapi', domain, path: `contrats/${key}.contrat.yaml`,
    versions_deposited: 0, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [], state: null,
  }
}

function setup(naming: ExposureNaming, contracts: ReturnType<typeof contract>[] = []) {
  const asked: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      let body: unknown = {}
      if (url === '/api/session') body = { authenticated: true, capabilities: ['contrats:read', 'contrats:write'] }
      else if (url.startsWith(`${BASE}/expositions`)) body = { exposures: [] }
      else if (url.startsWith(`${BASE}/exposer/nom-propose`)) body = { name: 'v1', format: 'openapi' }
      else if (url.startsWith(`${BASE}/exposer/proposition`)) {
        asked.push(url)
        body = naming
      } else if (url === BASE) {
        body = {
          contracts,
          problems: [],
          formats: [],
          domains: [
            { slug: 'catalogue', label: 'Catalogue', contracts: 0 },
            { slug: 'ventes', label: 'Ventes', contracts: 1 },
          ],
        }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ExposurePanel
          spaceId="s1"
          branchId="b1"
          source="boutique"
          path={FILE}
          target={{ kind: 'version', format: 'openapi', title: 'PaniersController', file: collectedFile(FILE) }}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return asked
}

async function open() {
  await userEvent.click(await screen.findByRole('button', { name: 'Exposer…' }))
  return screen.getByRole('dialog', { name: 'Exposer ce contrat' })
}

afterEach(() => vi.unstubAllGlobals())

describe('Exposer : nom et clé de la règle de la source (ticket 1ffc4aab)', () => {
  it('propose le nom et la clé calculés par le serveur, en « Un nouveau contrat »', async () => {
    const asked = setup(
      { name: 'PANIERS', key: 'PANIERS', by_rule: true, existing: null },
      [contract('CTR-AUTRE', 'Autre', 'ventes')],
    )
    const dialog = await open()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Domaine' }), 'ventes')
    await waitFor(() => expect(within(dialog).getByLabelText('Nom')).toHaveValue('PANIERS'))
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('PANIERS')
    expect(within(dialog).getByRole('button', { name: 'Un nouveau contrat' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(asked[0]).toContain(`source=boutique&path=${FILE}`)
  })

  it('un contrat qui porte la clé calculée est présélectionné, même renommé, son domaine repris', async () => {
    setup(
      { name: 'PANIERS', key: 'PANIERS', by_rule: true, existing: { key: 'PANIERS', name: 'Paniers de la boutique', domain: 'ventes' } },
      [contract('PANIERS', 'Paniers de la boutique', 'ventes'), contract('CTR-AUTRE', 'Autre', 'ventes')],
    )
    const dialog = await open()
    const notice = await screen.findByRole('alertdialog')
    expect(notice).toHaveTextContent('Un contrat nommé « Paniers de la boutique » existe déjà')
    await userEvent.click(within(notice).getByRole('button', { name: 'OK' }))
    expect(within(dialog).getByRole('combobox', { name: 'Domaine' })).toHaveValue('ventes')
    expect(within(dialog).getByRole('button', { name: 'Un contrat existant' })).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() => expect(within(dialog).getByLabelText('Contrat')).toHaveValue('PANIERS'))
  })

  it('avec une règle, un contrat du même nom mais d’une autre clé n’est pas reconnu par le nom', async () => {
    setup(
      { name: 'PANIERS', key: 'PANIERS', by_rule: true, existing: null },
      [contract('CTR-PANIERS', 'PANIERS', 'ventes')],
    )
    const dialog = await open()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Domaine' }), 'ventes')
    await waitFor(() => expect(within(dialog).getByLabelText('Nom')).toHaveValue('PANIERS'))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Un nouveau contrat' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('sans règle : la proposition d’avant, tirée du fichier', async () => {
    setup({ name: 'CTR PANIERSCONTROLLER', key: 'X', by_rule: false, existing: null })
    const dialog = await open()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Domaine' }), 'catalogue')
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('CTR PANIERSCONTROLLER')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('PANIERSCONTROLLER-CODE-OPENAPI')
  })
})
