import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { ConditionState } from '../apiClient'
import { FoldedProperties } from '../cartographie/FoldedProperties'
import { ValuesTab } from '../referentiels/ValuesTab'
import type { RefModel } from '../referentiels/modelRules'
import type { PropertySettings } from './valueKinds'

// Ticket b808461a : les conditions d'affichage évaluées dans les grilles, au chargement
// (état transmis par le serveur) et en direct pendant la saisie.

const OBSOLETE = '$.statut == "obsolete"'
const SCHEMA = {
  type: 'object',
  properties: { statut: { type: 'string', enum: ['actif', 'obsolete'] }, date_decommissionnement: { type: 'string' } },
}
const SETTINGS: Record<string, PropertySettings> = { date_decommissionnement: { condition: OBSOLETE } }
const HIDDEN: ConditionState = { cachees: ['date_decommissionnement'], erreurs: {} }
const SHOWN: ConditionState = { cachees: [], erreurs: {} }

type Body = { conditions: Record<string, string>; objet: Record<string, unknown> }

/** Le serveur d'évaluation : `$.statut == "obsolete"` évalué pour de bon. */
function answer(body: Body): ConditionState {
  return { cachees: body.objet.statut === 'obsolete' ? [] : ['date_decommissionnement'], erreurs: {} }
}

function respond(json: unknown) {
  return { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(json)) }
}

function stubEvaluation() {
  const fetch = vi.fn((url: string, init?: RequestInit) => {
    if (url === '/api/jslt-conditions') return Promise.resolve(respond(answer(JSON.parse(String(init?.body)) as Body)))
    return Promise.resolve(respond({}))
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

const evaluations = (fetch: ReturnType<typeof vi.fn>) => fetch.mock.calls.filter(([url]) => url === '/api/jslt-conditions')

afterEach(() => {
  vi.unstubAllGlobals()
})

/** Une fiche en édition ; `statut` se change hors de la grille (comme une saisie). */
function Sheet({ initial, conditions, readOnly = false }: { initial: Record<string, unknown>; conditions?: ConditionState | null; readOnly?: boolean }) {
  const [values, setValues] = useState(initial)
  return (
    <>
      <select aria-label="statut saisi" value={String(values.statut)} onChange={(e) => setValues({ ...values, statut: e.target.value })}>
        <option value="actif">actif</option>
        <option value="obsolete">obsolete</option>
      </select>
      <input aria-label="date saisie" value={String(values.date_decommissionnement ?? '')} onChange={(e) => setValues({ ...values, date_decommissionnement: e.target.value })} />
      <FoldedProperties
        schema={SCHEMA}
        values={values}
        saved={initial}
        opened={[]}
        readOnly={readOnly}
        problems={new Map()}
        onChange={setValues}
        onOpen={() => undefined}
        settings={SETTINGS}
        base={{ cle: 'A1', nom: 'Boutique', documentation: '' }}
        conditions={conditions}
      />
      <output data-testid="data">{JSON.stringify(values)}</output>
    </>
  )
}

const row = (name: string) => screen.queryByTestId(`pg-row-${name}`)

describe('Conditions d’affichage dans les grilles (ticket b808461a)', () => {
  it('critère 1 : objet `actif` : absente (ni dans la fiche, ni parmi les non renseignées) ; `obsolete` : présente ; sans appel', () => {
    const fetch = stubEvaluation()
    const actif = render(<Sheet initial={{ statut: 'actif', date_decommissionnement: '2027-01-01' }} conditions={HIDDEN} readOnly />)
    expect(row('statut')).not.toBeNull()
    expect(row('date_decommissionnement')).toBeNull()
    expect(screen.queryByText(/non renseignée/)).toBeNull()
    actif.unmount()
    render(<Sheet initial={{ statut: 'obsolete', date_decommissionnement: '2027-01-01' }} conditions={SHOWN} readOnly />)
    expect(row('date_decommissionnement')).toHaveTextContent('2027-01-01')
    expect(evaluations(fetch)).toHaveLength(0)
  })

  it('critère 2 : en édition, `obsolete` fait apparaître le champ sans enregistrer ; `actif` le cache, la valeur saisie reste', async () => {
    const fetch = stubEvaluation()
    render(<Sheet initial={{ statut: 'actif', date_decommissionnement: '2027-01-01' }} conditions={HIDDEN} />)
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: 'statut saisi' }), 'obsolete')
    // Pas de clignotement : rien ne bouge avant la réponse.
    expect(row('date_decommissionnement')).toBeNull()
    await waitFor(() => expect(row('date_decommissionnement')).not.toBeNull())
    expect(JSON.parse(String(evaluations(fetch)[0][1]?.body))).toEqual({
      conditions: { date_decommissionnement: OBSOLETE },
      objet: { cle: 'A1', nom: 'Boutique', documentation: '', statut: 'obsolete', date_decommissionnement: '2027-01-01' },
    })
    await user.selectOptions(screen.getByRole('combobox', { name: 'statut saisi' }), 'actif')
    await waitFor(() => expect(row('date_decommissionnement')).toBeNull())
    expect(JSON.parse(screen.getByTestId('data').textContent ?? '')).toEqual({ statut: 'actif', date_decommissionnement: '2027-01-01' })
  })

  it('critère 3 : condition en erreur : champ affiché, avec avertissement et message', () => {
    stubEvaluation()
    render(<Sheet initial={{ statut: 'actif' }} conditions={{ cachees: [], erreurs: { date_decommissionnement: 'la condition doit rendre vrai ou faux' } }} />)
    // Le champ vide reste replié, mais pas caché : on peut l'ouvrir.
    expect(screen.getByRole('option', { name: 'date_decommissionnement' })).toBeInTheDocument()
  })

  it('critère 3 : en erreur et renseigné, l’avertissement porte le message du moteur', () => {
    stubEvaluation()
    render(
      <Sheet initial={{ statut: 'actif', date_decommissionnement: 'x' }} conditions={{ cachees: [], erreurs: { date_decommissionnement: 'la condition doit rendre vrai ou faux' } }} readOnly />,
    )
    expect(within(row('date_decommissionnement')!).getByRole('img', { name: 'Condition d’affichage en erreur : la condition doit rendre vrai ou faux' })).toBeInTheDocument()
  })

  it('critère 4 : deux changements rapides, réponses dans le désordre : l’affichage suit le dernier', async () => {
    const pending: { body: Body; resolve: (v: unknown) => void }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) => {
        if (url !== '/api/jslt-conditions') return Promise.resolve(respond({}))
        return new Promise((resolve) => pending.push({ body: JSON.parse(String(init?.body)) as Body, resolve }))
      }),
    )
    render(<Sheet initial={{ statut: 'actif', date_decommissionnement: 'x' }} conditions={HIDDEN} />)
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: 'statut saisi' }), 'obsolete')
    await waitFor(() => expect(pending).toHaveLength(1))
    await user.type(screen.getByRole('textbox', { name: 'date saisie' }), 'y')
    await user.selectOptions(screen.getByRole('combobox', { name: 'statut saisi' }), 'actif')
    await waitFor(() => expect(pending).toHaveLength(2))
    expect(pending[1].body.objet).toMatchObject({ statut: 'actif', date_decommissionnement: 'xy' })
    // La plus récente (actif : cachée) arrive d'abord, l'ancienne (obsolete) ensuite.
    await act(async () => pending[1].resolve(respond(answer(pending[1].body))))
    await act(async () => pending[0].resolve(respond(answer(pending[0].body))))
    expect(row('date_decommissionnement')).toBeNull()
  })

  it('critère 4 : revenir à l’objet de départ pendant un appel : la réponse en retard est ignorée', async () => {
    const pending: { body: Body; resolve: (v: unknown) => void }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) => {
        if (url !== '/api/jslt-conditions') return Promise.resolve(respond({}))
        return new Promise((resolve) => pending.push({ body: JSON.parse(String(init?.body)) as Body, resolve }))
      }),
    )
    render(<Sheet initial={{ statut: 'actif', date_decommissionnement: 'x' }} conditions={HIDDEN} />)
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: 'statut saisi' }), 'obsolete')
    await waitFor(() => expect(pending).toHaveLength(1))
    await user.selectOptions(screen.getByRole('combobox', { name: 'statut saisi' }), 'actif')
    await act(async () => pending[0].resolve(respond(answer(pending[0].body))))
    expect(row('date_decommissionnement')).toBeNull()
    expect(pending).toHaveLength(1)
  })

  it('route indisponible : l’état précédent reste, avertissement discret', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => (url === '/api/jslt-conditions' ? Promise.reject(new TypeError('Failed to fetch')) : Promise.resolve(respond({})))),
    )
    render(<Sheet initial={{ statut: 'actif', date_decommissionnement: 'x' }} conditions={HIDDEN} />)
    await userEvent.setup().selectOptions(screen.getByRole('combobox', { name: 'statut saisi' }), 'obsolete')
    expect(await screen.findByText('Conditions d’affichage indisponibles : l’affichage peut ne pas suivre la saisie.')).toBeInTheDocument()
    expect(row('date_decommissionnement')).toBeNull()
  })

  it('création (sans état du serveur) : évaluée dès l’ouverture, cachée en attendant', async () => {
    const fetch = stubEvaluation()
    render(<Sheet initial={{ statut: 'obsolete', date_decommissionnement: 'x' }} />)
    expect(row('date_decommissionnement')).toBeNull()
    await waitFor(() => expect(row('date_decommissionnement')).not.toBeNull())
    expect(evaluations(fetch)).toHaveLength(1)
  })

  it('critère 5 : référentiel : cellule vide dans la liste, champ absent du panneau de valeur', async () => {
    const model: RefModel = { title: 'Apps', type: 'object', 'x-key': ['code'], required: ['code'], properties: { code: { type: 'string' }, ...SCHEMA.properties } }
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) => {
        if (url === '/api/jslt-conditions') return Promise.resolve(respond(answer(JSON.parse(String(init?.body)) as Body)))
        if (url.endsWith('/valeurs/verification')) return Promise.resolve(respond({ ok: true, problems: [] }))
        return Promise.resolve(
          respond({
            values: [
              { code: 'A1', statut: 'actif', date_decommissionnement: '2027-01-01' },
              { code: 'A2', statut: 'obsolete', date_decommissionnement: '2026-06-30' },
            ],
            count: 2,
            conditions: [HIDDEN, SHOWN],
          }),
        )
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ValuesTab spaceId="s1" branchId="b1" name="apps" model={model} readOnly={false} settings={SETTINGS} onErrorCount={() => undefined} />
      </QueryClientProvider>,
    )
    const a1 = (await screen.findByRole('cell', { name: 'A1' })).closest('tr')!
    const a2 = screen.getByRole('cell', { name: 'A2' }).closest('tr')!
    expect(within(a1).getAllByRole('cell').map((c) => c.textContent)).toEqual(['A1', 'actif', '', ''])
    expect(within(a2).getAllByRole('cell').map((c) => c.textContent)).toEqual(['A2', 'obsolete', '2026-06-30', ''])
    await userEvent.setup().click(within(a1).getByRole('cell', { name: 'A1' }))
    const panel = screen.getByRole('dialog', { name: /A1/ })
    expect(within(panel).queryByTestId('pg-row-date_decommissionnement')).toBeNull()
    expect(within(panel).getByTestId('pg-row-statut')).toBeInTheDocument()
  })
})
