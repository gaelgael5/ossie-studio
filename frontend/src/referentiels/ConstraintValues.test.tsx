import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ValuesTab } from './ValuesTab'
import type { RefModel } from './modelRules'

// Ticket f3363062 : la saisie d'un champ contraint par un autre référentiel. Le cas de
// Gael : Clients › Contracts › Type, contraint par Prestations (label ≠ clé : « Livraison »
// pour `Delivery`). `Express` a été enregistré avant de disparaître de Prestations.

const BASE = '/api/spaces/s1/branches/b1/referentiels/clients/valeurs'
const MODEL: RefModel = {
  title: 'Clients',
  type: 'object',
  'x-key': ['code'],
  required: ['code'],
  properties: {
    code: { type: 'string' },
    principale: { type: 'string', 'x-referentiel': 'prestations' },
    Contracts: {
      type: 'array',
      items: { type: 'object', properties: { Ref: { type: 'string' }, Type: { type: 'string', 'x-referentiel': 'prestations' } } },
    },
  },
}
const VALUES = [
  { code: 'C01', principale: 'Dropoff', Contracts: [{ Ref: 'A', Type: 'Delivery' }, { Ref: 'B', Type: 'Express' }] },
  { code: 'C02', principale: 'Swap', Contracts: [] },
]
const CHOICES = {
  prestations: {
    title: 'Prestations',
    labelled: true,
    error: null,
    items: [
      { key: 'Delivery', label: 'Livraison' },
      { key: 'Dropoff', label: 'Dépôt' },
      { key: 'Shop2Shop', label: 'Shop to shop' },
      { key: 'Swap', label: 'Swap' },
    ],
  },
}
type Problem = { path: string; code: string; detail: string; index: number; field: string }
const KEPT: Problem = {
  path: 'C01 › Contracts[1] › Type',
  code: 'value_referentiel_absent',
  detail: 'Prestations : Express',
  index: 0,
  field: 'Contracts[1] › Type',
}

function setup(verify: (values: Record<string, unknown>[]) => { problems: Problem[]; warnings: Problem[] }) {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === BASE && method === 'GET') body = { values: VALUES, count: VALUES.length, choices: CHOICES }
      else if (path === `${BASE}/verification`) {
        const result = verify(JSON.parse(String(init?.body)).values)
        body = { ok: result.problems.length === 0, ...result }
      } else if (path === BASE && method === 'PUT') body = { ...JSON.parse(String(init?.body)), revision: 'draft:2' }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ValuesTab spaceId="s1" branchId="b1" name="clients" model={MODEL} readOnly={false} onErrorCount={() => undefined} />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Valeurs : champ contraint par un autre référentiel (ticket f3363062)', () => {
  it('la colonne d’un champ contraint montre le label, pas la clé', async () => {
    setup(() => ({ problems: [], warnings: [] }))
    expect(await screen.findByText('Dépôt')).toBeInTheDocument()
    expect(screen.queryByText('Dropoff')).not.toBeInTheDocument()
  })

  it('choisir « Livraison » dans un contrat enregistre Delivery (critère 2)', async () => {
    const calls = setup(() => ({ problems: [], warnings: [KEPT] }))
    const user = userEvent.setup()
    await user.click(await screen.findByText('C02'))
    const panel = screen.getByRole('dialog', { name: 'Valeur C02' })
    await user.click(within(panel).getByRole('button', { name: /0 élément/ }))
    await user.click(within(panel).getByRole('button', { name: '+ Ajouter un élément' }))
    await user.click(within(panel).getByRole('button', { name: 'Modifier Type' }))
    // La liste de choix : les labels de Prestations, et la valeur gardée signalée.
    const choice = within(panel).getByRole('combobox', { name: 'Type' })
    expect(within(choice).getAllByRole('option').map((o) => o.textContent)).toEqual([
      expect.any(String),
      'Livraison',
      'Dépôt',
      'Shop to shop',
      'Swap',
      'Express (absente de Prestations)',
    ])
    await user.selectOptions(choice, 'Livraison')
    await user.click(within(panel).getByRole('button', { name: 'Appliquer à la valeur' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    const c02 = (JSON.parse(put.body!).values as Record<string, unknown>[]).find((v) => v.code === 'C02')!
    // C'est la clé qui est enregistrée, jamais le label (interdit du ticket).
    expect(c02.Contracts).toEqual([{ Type: 'Delivery' }])
  })

  it('une valeur déjà là absente : la ligne est signalée, l’enregistrement reste possible (critère 5)', async () => {
    setup(() => ({ problems: [], warnings: [KEPT] }))
    const user = userEvent.setup()
    await screen.findByText('C01')
    const row = (await screen.findByText('signalée')).closest('tr') as HTMLElement
    expect(row).toHaveTextContent('C01')
    await user.click(within(row).getByText('C01'))
    const panel = screen.getByRole('dialog', { name: 'Valeur C01' })
    expect(within(panel).getByRole('status', { name: 'signalée' })).toHaveTextContent(
      'Contracts[1] › Type : valeur absente du référentiel (Prestations : Express), gardée et signalée',
    )
    // Une autre modification de C01 s'applique et s'enregistre (le signalement ne bloque pas).
    await user.click(within(panel).getByRole('button', { name: 'Modifier principale' }))
    await user.click(within(panel).getByRole('radio', { name: 'Livraison' }))
    await user.click(within(panel).getByRole('button', { name: 'Appliquer à la valeur' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled())
  })

  it('une valeur nouvelle absente : refusée, le message nomme Prestations (critère 3)', async () => {
    const refused: Problem = { ...KEPT, code: 'value_referentiel_unknown', path: 'C01 › Contracts[0] › Type', field: 'Contracts[0] › Type' }
    setup(() => ({ problems: [refused], warnings: [] }))
    const user = userEvent.setup()
    await user.click(await screen.findByText('C01'))
    const panel = screen.getByRole('dialog', { name: 'Valeur C01' })
    await user.click(within(panel).getByRole('button', { name: /2 éléments/ }))
    expect(await within(panel).findByText('valeur absente du référentiel Prestations')).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Fermer' }))
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })
})
