import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { collectedFile } from '../pages/RawContractPage'
import { ExposurePanel, exposeProposal, fileKey } from './Exposure'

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

  // Ticket 5ae20732 (Gael, 15/12/2026) : champs inversés, pas de version dans le nom, pas de
  // « .yaml » dans la clé.
  it('nom : CTR et le radical sans version, tirets en espaces ; clé : le fichier sans extension', () => {
    const propose = (path: string) => exposeProposal(collectedFile(path), 'Titre')
    expect(propose(FOUND)).toEqual({
      name: 'CTR LIBRAIRIE COMMANDES',
      key: 'LIBRAIRIE-COMMANDES-V1-0-CONTRAT-FULL-OPENAPI',
    })
    expect(propose('CommandesController.code.openapi.yaml')).toEqual({
      name: 'CTR COMMANDESCONTROLLER',
      key: 'COMMANDESCONTROLLER-CODE-OPENAPI',
    })
    // Sans marqueur de version, tout le radical reste.
    expect(propose('api/paniers.contrat.full.openapi.yaml').name).toBe('CTR PANIERS')
    expect(propose('api/stocks_v3.1.contrat.full.openapi.yaml').name).toBe('CTR STOCKS')
    expect(propose('api/stocks.v1.contrat.full.openapi.yaml').name).toBe('CTR STOCKS')
    expect(propose('api/stocks-v2.contrat.full.openapi.yaml').name).toBe('CTR STOCKS')
    // Copie d'avant nommée du seul suffixe : le titre, la clé suit le nom.
    expect(propose('api/contrat.full.openapi.yaml')).toEqual({ name: 'Titre', key: '' })
  })

  // Gael, 17/12/2026 : des fichiers au long début commun proposaient tous la même clé, coupée
  // à 64 caractères.
  it('clé d’un nom de fichier trop long : son début et une empreinte, distincte et stable', () => {
    const start = 'boutique-web-areas-catalogue-controllers-'
    const first = fileKey(`${start}livresrecommandesapicontroller.code.openapi`)
    const second = fileKey(`${start}livresrecommandesconfigurationapicontroller.code.openapi`)
    expect(first).not.toBe(second)
    expect(first).toBe(fileKey(`${start}livresrecommandesapicontroller.code.openapi`))
    for (const key of [first, second]) {
      expect(key.length).toBeLessThanOrEqual(64)
      expect(key).toMatch(/^BOUTIQUE-WEB-AREAS-CATALOGUE-CONTROLLERS-[A-Z0-9-]+$/)
      expect(key).not.toMatch(/--|-$/)
    }
    // Un nom court ne change pas.
    expect(fileKey('CommandesController.code.openapi')).toBe('COMMANDESCONTROLLER-CODE-OPENAPI')
  })

  it('la fenêtre propose ce nom et cette clé ; la clé ne suit plus le nom', async () => {
    setup(FOUND)
    const dialog = await open()
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Domaine' }), 'ventes')
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('CTR LIBRAIRIE COMMANDES')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('LIBRAIRIE-COMMANDES-V1-0-CONTRAT-FULL-OPENAPI')
    await userEvent.type(within(dialog).getByLabelText('Nom'), ' bis')
    expect(within(dialog).getByLabelText('Clé')).toHaveValue('LIBRAIRIE-COMMANDES-V1-0-CONTRAT-FULL-OPENAPI')
  })

  it('la version suivante d’un fichier trouve le contrat existant : présélectionné, avec un message', async () => {
    setup('api/commandes/librairie-commandes-v2.0.contrat.full.openapi.yaml', [
      contract('CTR-EXISTANT', 'ctr-librairie-commandes', 'openapi', 'catalogue'),
      contract('CTR-AUTRE', 'Autre', 'openapi', 'catalogue'),
    ])
    const dialog = await open()
    const notice = await screen.findByRole('alertdialog')
    expect(notice).toHaveTextContent(
      'Un contrat nommé « ctr-librairie-commandes » existe déjà : la version y sera ajoutée.',
    )
    await userEvent.click(within(notice).getByRole('button', { name: 'OK' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('combobox', { name: 'Domaine' })).toHaveValue('catalogue')
    expect(within(dialog).getByRole('button', { name: 'Un contrat existant' })).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() => expect(within(dialog).getByLabelText('Contrat')).toHaveValue('CTR-EXISTANT'))
    // Retour possible à un nouveau contrat ; le message ne revient pas.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Un nouveau contrat' }))
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('CTR LIBRAIRIE COMMANDES')
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  // Gael, 15/12/2026 : « présélection par domaine » quand le nom est porté dans plusieurs.
  it('plusieurs contrats de ce nom : celui du domaine choisi, message une seule fois', async () => {
    const name = 'ctr-librairie-commandes'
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
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('CTR LIBRAIRIE COMMANDES')
    // Un autre domaine qui en a un : même bascule, sans second message.
    await userEvent.selectOptions(domain, 'catalogue')
    expect(within(dialog).getByRole('button', { name: 'Un contrat existant' })).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() => expect(within(dialog).getByLabelText('Contrat')).toHaveValue('CTR-CAT'))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('un contrat d’un autre format du même nom ne change rien', async () => {
    setup(FOUND, [contract('CTR-GQL', 'CTR-LIBRAIRIE-COMMANDES', 'graphql', 'catalogue')])
    const dialog = await open()
    await waitFor(() => expect(within(dialog).getAllByRole('option').length).toBeGreaterThan(1))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('combobox', { name: 'Domaine' })).toHaveValue('')
  })
})
