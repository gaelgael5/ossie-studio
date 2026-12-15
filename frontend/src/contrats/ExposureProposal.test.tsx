import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { collectedFile } from '../pages/RawContractPage'
import { ExposurePanel } from './Exposure'

// Ticket d3b5a4d9 (Gael, 15/12/2026) : nom et clé proposés depuis le fichier collecté ; un
// contrat du même format qui porte déjà ce nom est présélectionné, avec un message.
// Exemples inventés : une librairie et une boutique en ligne.

const BASE = '/api/spaces/s1/branches/b1/contrats'
const FOUND = 'api/commandes/librairie-commandes-v1.0.contrat.full.openapi.yaml'

function contract(key: string, name: string, format: string, domain: string) {
  return {
    key, name, format, domain, path: `contrats/${key}.contrat.yaml`,
    versions_deposited: 0, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [], state: null,
  }
}

function setup(path: string, contracts: ReturnType<typeof contract>[] = []) {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      let body: unknown = {}
      if (url === '/api/session') body = { authenticated: true, capabilities: ['contrats:read', 'contrats:write'] }
      else if (url.startsWith(`${BASE}/expositions`)) body = { exposures: [] }
      else if (url.startsWith(`${BASE}/exposer/nom-propose`)) body = { name: 'v1', format: 'openapi' }
      else if (url === BASE) {
        body = {
          contracts,
          problems: [],
          formats: [],
          domains: [
            { slug: 'catalogue', label: 'Catalogue', contracts: 1 },
            { slug: 'ventes', label: 'Ventes', contracts: 1 },
            { slug: 'achats', label: 'Achats', contracts: 0 },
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
          source="librairie"
          path={path}
          target={{ kind: 'version', format: 'openapi', title: 'Librairie Commandes API', file: collectedFile(path) }}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

async function open() {
  await userEvent.click(await screen.findByRole('button', { name: 'Exposer…' }))
  return screen.getByRole('dialog', { name: 'Exposer ce contrat' })
}

afterEach(() => vi.unstubAllGlobals())

describe('Exposer : nom et clé proposés depuis le fichier (ticket d3b5a4d9)', () => {
  it('la clé du fichier est son nom sans le suffixe de la collecte', () => {
    expect(collectedFile(FOUND)).toEqual({
      name: 'librairie-commandes-v1.0.contrat.full.openapi.yaml',
      key: 'librairie-commandes-v1.0',
    })
    expect(collectedFile('CommandesController.code.openapi.yaml').key).toBe('CommandesController')
    expect(collectedFile('api/schema.contrat.full.graphql').key).toBe('schema')
    expect(collectedFile('api/contrat.full.openapi.yaml').key).toBe('')
  })

  it('contrat trouvé : le nom est celui du fichier, la clé CTR- et la clé du fichier', async () => {
    setup(FOUND)
    const dialog = await open()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Domaine' }), 'ventes')
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('librairie-commandes-v1.0.contrat.full.openapi.yaml')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('CTR-LIBRAIRIE-COMMANDES-V1-0')
  })

  it('contrat reconstruit : la clé vient du nom de son fichier', async () => {
    setup('CommandesController.code.openapi.yaml')
    const dialog = await open()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Domaine' }), 'ventes')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('CTR-COMMANDESCONTROLLER')
  })

  it('un contrat du même format porte déjà ce nom : présélectionné dans son domaine, avec un message', async () => {
    setup(FOUND, [
      contract('CTR-EXISTANT', 'Librairie-Commandes-v1.0.contrat.full.openapi.yaml', 'openapi', 'catalogue'),
      contract('CTR-AUTRE', 'Autre', 'openapi', 'catalogue'),
    ])
    const dialog = await open()
    const notice = await screen.findByRole('alertdialog')
    expect(notice).toHaveTextContent(
      'Un contrat nommé « Librairie-Commandes-v1.0.contrat.full.openapi.yaml » existe déjà : la version y sera ajoutée.',
    )
    await userEvent.click(within(notice).getByRole('button', { name: 'OK' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('combobox', { name: 'Domaine' })).toHaveValue('catalogue')
    expect(within(dialog).getByRole('button', { name: 'Un contrat existant' })).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() => expect(within(dialog).getByLabelText('Contrat')).toHaveValue('CTR-EXISTANT'))
    // Retour possible à un nouveau contrat ; le message ne revient pas.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Un nouveau contrat' }))
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('librairie-commandes-v1.0.contrat.full.openapi.yaml')
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  // Gael, 15/12/2026 : « présélection par domaine » quand le nom est porté dans plusieurs.
  it('plusieurs contrats de ce nom : celui du domaine choisi, message une seule fois', async () => {
    const name = 'librairie-commandes-v1.0.contrat.full.openapi.yaml'
    setup(FOUND, [
      contract('CTR-CAT', name, 'openapi', 'catalogue'),
      contract('CTR-VENTES', name.toUpperCase(), 'openapi', 'ventes'),
    ])
    const dialog = await open()
    const domain = within(dialog).getByRole('combobox', { name: 'Domaine' })
    await waitFor(() => expect(within(domain).getAllByRole('option')).toHaveLength(5))
    // Aucun domaine choisi : rien n'est présélectionné.
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await userEvent.selectOptions(domain, 'ventes')
    const notice = await screen.findByRole('alertdialog')
    expect(notice).toHaveTextContent(`Un contrat nommé « ${name.toUpperCase()} » existe déjà`)
    await userEvent.click(within(notice).getByRole('button', { name: 'OK' }))
    expect(within(dialog).getByRole('button', { name: 'Un contrat existant' })).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() => expect(within(dialog).getByLabelText('Contrat')).toHaveValue('CTR-VENTES'))
    // Un domaine sans homonyme : un nouveau contrat.
    await userEvent.selectOptions(domain, 'achats')
    expect(within(dialog).queryByLabelText('Contrat')).not.toBeInTheDocument()
    expect(within(dialog).getByLabelText('Nom')).toHaveValue(name)
    // Un autre domaine qui en a un : même bascule, sans second message.
    await userEvent.selectOptions(domain, 'catalogue')
    expect(within(dialog).getByRole('button', { name: 'Un contrat existant' })).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() => expect(within(dialog).getByLabelText('Contrat')).toHaveValue('CTR-CAT'))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('un contrat d’un autre format du même nom ne change rien', async () => {
    setup(FOUND, [contract('CTR-GQL', 'librairie-commandes-v1.0.contrat.full.openapi.yaml', 'graphql', 'catalogue')])
    const dialog = await open()
    await waitFor(() => expect(within(dialog).getAllByRole('option').length).toBeGreaterThan(1))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('combobox', { name: 'Domaine' })).toHaveValue('')
  })
})
