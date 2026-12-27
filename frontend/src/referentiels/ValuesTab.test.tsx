import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ValuesTab } from './ValuesTab'
import type { RefModel } from './modelRules'
import { readDraftView, writeDraftView } from '../draftView'
import type { ReactNode } from 'react'
import { UnsavedProvider, useSaveShortcut } from './unsaved'

const BASE = '/api/spaces/s1/branches/b1/referentiels/degressifs/valeurs'
const MODEL: RefModel = {
  title: 'Dégressifs',
  type: 'object',
  'x-key': ['pays', 'canal'],
  required: ['pays', 'canal'],
  properties: {
    pays: { type: 'string' },
    canal: { type: 'string', enum: ['web', 'magasin'] },
    paliers: {
      type: 'array',
      items: {
        type: 'object',
        required: ['montant_min', 'reduction_pct'],
        properties: { montant_min: { type: 'number' }, reduction_pct: { type: 'integer' } },
      },
    },
  },
}
const VALUES = [
  { pays: 'BE', canal: 'web' },
  { pays: 'FR', canal: 'web', paliers: [{ montant_min: 1, reduction_pct: 2 }] },
]

type Problem = { path: string; code: string; detail: string; index: number; field: string }

function setup(
  options: {
    values?: Record<string, unknown>[]
    readOnly?: boolean
    verify?: (values: Record<string, unknown>[]) => Problem[]
  } = {},
) {
  const calls: { method: string; path: string; body?: string }[] = []
  const values = options.values ?? VALUES
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === BASE && method === 'GET') body = { values, count: values.length }
      else if (path === `${BASE}/verification`) {
        const sent = JSON.parse(String(init?.body)).values
        const problems = options.verify ? options.verify(sent) : []
        body = { ok: problems.length === 0, problems }
      } else if (path === BASE && method === 'PUT') body = { ...JSON.parse(String(init?.body)), revision: 'draft:2' }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const onErrorCount = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ValuesTab
        spaceId="s1"
        branchId="b1"
        name="degressifs"
        model={MODEL}
        readOnly={options.readOnly ?? false}
        onErrorCount={onErrorCount}
      />
    </QueryClientProvider>,
  )
  return { calls, onErrorCount }
}

function lastPut(calls: { method: string; body?: string }[]) {
  const put = [...calls].reverse().find((c) => c.method === 'PUT')
  return put ? (JSON.parse(put.body!).values as Record<string, unknown>[]) : null
}

afterEach(() => vi.unstubAllGlobals())

describe('Référentiels — onglet Valeurs (ticket fbe04555)', () => {
  it('tableau : colonnes de la clé repérées, tableaux résumés', async () => {
    setup()
    expect(await screen.findByText('BE')).toBeInTheDocument()
    expect(screen.getAllByText('CLÉ')).toHaveLength(2)
    expect(screen.getByText('1 élément ›')).toBeInTheDocument()
    expect(screen.getByText('aucun')).toBeInTheDocument()
  })

  it('ajouter une valeur à deux éléments, puis enregistrer (ordre gardé)', async () => {
    const { calls } = setup()
    await screen.findByText('BE')
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter' }))
    const panel = screen.getByRole('dialog', { name: 'Nouvelle valeur' })
    // Lecture d'abord (epic « Property grid ») : un clic ouvre le champ de la ligne.
    await user.click(within(panel).getByRole('button', { name: 'Modifier pays' }))
    await user.type(within(panel).getByRole('textbox', { name: 'pays' }), 'DE{Enter}')
    await user.click(within(panel).getByRole('button', { name: 'Modifier canal' }))
    await user.click(within(panel).getByRole('radio', { name: 'magasin' }))
    // Un tableau d'objets se déplie sur place ; ses éléments en retrait.
    await user.click(within(panel).getByRole('button', { name: /0 élément/ }))
    await user.click(within(panel).getByRole('button', { name: '+ Ajouter un élément' }))
    await user.click(within(panel).getByRole('button', { name: '+ Ajouter un élément' }))
    const fill = async (name: string, index: number, value: string) => {
      await user.click(within(panel).getAllByRole('button', { name: `Modifier ${name}` })[index])
      await user.type(within(panel).getByRole('textbox', { name }), `${value}{Enter}`)
    }
    await fill('montant_min', 0, '30')
    await fill('reduction_pct', 0, '5')
    await fill('montant_min', 1, '1')
    await fill('reduction_pct', 1, '2')
    // Réordonner : le second élément passe en premier.
    await user.click(within(panel).getByRole('button', { name: 'Monter l’élément 1' }))
    await user.click(within(panel).getByRole('button', { name: 'Appliquer à la valeur' }))
    expect(screen.getByText('1 modification non enregistrée.')).toBeInTheDocument()
    expect(screen.getByText('nouvelle')).toBeInTheDocument()
    const save = screen.getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await user.click(save)
    await waitFor(() => expect(lastPut(calls)).not.toBeNull())
    expect(lastPut(calls)).toEqual([
      ...VALUES,
      {
        pays: 'DE',
        canal: 'magasin',
        paliers: [
          { montant_min: 1, reduction_pct: 2 },
          { montant_min: 30, reduction_pct: 5 },
        ],
      },
    ])
  })

  it('clé déjà présente : erreur sur les champs de la clé, enregistrement bloqué', async () => {
    const { calls } = setup({
      verify: (values) =>
        values.length > 2
          ? [{ path: 'FR+web', code: 'key_duplicate', detail: 'FR+web', index: 2, field: '' }]
          : [],
    })
    await screen.findByText('BE')
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter' }))
    const panel = screen.getByRole('dialog', { name: 'Nouvelle valeur' })
    await user.click(within(panel).getByRole('button', { name: 'Modifier pays' }))
    await user.type(within(panel).getByRole('textbox', { name: 'pays' }), 'FR{Enter}')
    await user.click(within(panel).getByRole('button', { name: 'Modifier canal' }))
    await user.click(within(panel).getByRole('radio', { name: 'web' }))
    expect(await within(panel).findAllByText('clé déjà présente')).toHaveLength(2)
    await user.click(within(panel).getByRole('button', { name: 'Appliquer à la valeur' }))
    expect(await screen.findByText('erreur')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    expect(lastPut(calls)).toBeNull()
  })

  it('élément de tableau incomplet : erreur sur la cellule', async () => {
    setup({
      verify: (values) =>
        values.some((v) => Array.isArray(v.paliers) && v.paliers.length === 2)
          ? [
              {
                path: 'FR+web › paliers[1] › reduction_pct',
                code: 'value_required',
                detail: '',
                index: 1,
                field: 'paliers[1] › reduction_pct',
              },
            ]
          : [],
    })
    await screen.findByText('FR')
    const user = userEvent.setup()
    await user.click(screen.getByText('FR'))
    const panel = screen.getByRole('dialog', { name: 'Valeur FR · web' })
    // Clé figée sur une valeur existante : la ligne ne s'ouvre pas.
    expect(within(panel).queryByRole('button', { name: 'Modifier pays' })).not.toBeInTheDocument()
    expect(within(panel).getByTestId('pg-row-pays')).toHaveTextContent('FR')
    await user.click(within(panel).getByRole('button', { name: /1 élément/ }))
    await user.click(within(panel).getByRole('button', { name: '+ Ajouter un élément' }))
    await user.click(within(panel).getAllByRole('button', { name: 'Modifier montant_min' })[1])
    await user.type(within(panel).getByRole('textbox', { name: 'montant_min' }), '5{Enter}')
    await waitFor(() => expect(within(panel).getByTestId('pg-row-paliers.1.reduction_pct')).toHaveTextContent('requis'))
  })

  it('« Annuler les modifications » : rien n’est écrit', async () => {
    const { calls } = setup()
    await screen.findByText('BE')
    const user = userEvent.setup()
    await user.click(screen.getByText('BE'))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    expect(screen.getByText('supprimée')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Annuler les modifications' }))
    expect(screen.queryByText('supprimée')).not.toBeInTheDocument()
    expect(lastPut(calls)).toBeNull()
  })

  it('supprimer une valeur : partie à l’enregistrement', async () => {
    const { calls } = setup()
    await screen.findByText('BE')
    const user = userEvent.setup()
    await user.click(screen.getByText('BE'))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    const save = screen.getByRole('button', { name: 'Enregistrer' })
    await waitFor(() => expect(save).toBeEnabled())
    await user.click(save)
    await waitFor(() => expect(lastPut(calls)).toEqual([VALUES[1]]))
  })

  it('plusieurs centaines de valeurs : pagination et recherche', async () => {
    const many = Array.from({ length: 320 }, (_, i) => ({ pays: `P${String(i).padStart(3, '0')}`, canal: 'web' }))
    setup({ values: many })
    expect(await screen.findByText('Page 1 / 7 — 320 valeur(s)')).toBeInTheDocument()
    expect(screen.getAllByRole('row')).toHaveLength(51)
    const user = userEvent.setup()
    await user.type(screen.getByLabelText('Rechercher'), 'P31')
    expect(screen.getAllByRole('row')).toHaveLength(11)
  })

  it('lecture seule : ni ajout ni enregistrement', async () => {
    setup({ readOnly: true })
    await screen.findByText('BE')
    expect(screen.queryByRole('button', { name: '+ Ajouter' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
  })

  it('un tableau dans un élément se déplie sur place, en retrait (ticket 68a5bd56)', async () => {
    const nested: RefModel = {
      ...MODEL,
      properties: {
        ...MODEL.properties,
        paliers: {
          type: 'array',
          items: {
            type: 'object',
            properties: {
              montant_min: { type: 'number' },
              zones: { type: 'array', items: { type: 'object', properties: { code: { type: 'string' } } } },
            },
          },
        },
      },
    }
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        const method = init?.method ?? 'GET'
        let body: unknown = {}
        if (path === BASE && method === 'GET')
          body = { values: [{ pays: 'FR', canal: 'web', paliers: [{ montant_min: 1 }, { montant_min: 5, zones: [{ code: 'Z1' }] }] }], count: 1 }
        else if (path === `${BASE}/verification`) body = { ok: true, problems: [] }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ValuesTab spaceId="s1" branchId="b1" name="degressifs" model={nested} readOnly={false} onErrorCount={() => undefined} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.click(await screen.findByText('FR'))
    const panel = screen.getByRole('dialog', { name: 'Valeur FR · web' })
    await user.click(within(panel).getByRole('button', { name: /2 éléments/ }))
    await user.click(within(panel).getByRole('button', { name: /1 élément/ }))
    expect(within(panel).getByTestId('pg-row-paliers.1.zones.0.code')).toHaveTextContent('Z1')
    expect(within(panel).getByTestId('pg-row-pays')).toHaveTextContent('FR')
  })
})


// --- Epic « Property grid » (ticket 68a5bd56) : panneau de valeur en lecture d'abord -------

const RICH: RefModel = {
  title: 'Entrepôts',
  type: 'object',
  'x-key': ['code'],
  required: ['code'],
  properties: {
    code: { type: 'string' },
    secteur: { type: 'string', enum: ['nord', 'sud'] },
    niveau: { type: 'integer', minimum: 1, maximum: 5 },
    surface: { type: 'integer', minimum: 0, maximum: 1000 },
    actif: { type: 'boolean' },
    langues: { type: 'array', items: { type: 'string' } },
    ouverture: { type: 'string', format: 'date' },
    allees: { type: 'array', items: { type: 'object', properties: { numero: { type: 'integer' } } } },
  },
}
const ENTREPOT = { code: 'ENT1', secteur: 'nord', niveau: 3, surface: 120, actif: true, langues: ['fr'], ouverture: '2026-01-15', allees: [{ numero: 1 }, { numero: 2 }, { numero: 3 }] }

function setupRich(options: { readOnly?: boolean } = {}) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      let body: unknown = {}
      if (path === BASE && method === 'GET') body = { values: [ENTREPOT], count: 1 }
      else if (path === `${BASE}/verification`) body = { ok: true, problems: [] }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ValuesTab spaceId="s1" branchId="b1" name="degressifs" model={RICH} readOnly={options.readOnly ?? false} onErrorCount={() => undefined} />
    </QueryClientProvider>,
  )
}

describe('Référentiels — panneau de valeur en lecture d’abord (ticket 68a5bd56)', () => {
  it('lecture : aucun champ ; un clic n’ouvre que sa ligne ; clé marquée et figée (critères 1 et 4)', async () => {
    setupRich()
    const user = userEvent.setup()
    await user.click(await screen.findByText('ENT1'))
    const panel = screen.getByRole('dialog', { name: 'Valeur ENT1' })
    expect(within(panel).queryByRole('textbox')).not.toBeInTheDocument()
    expect(within(panel).queryAllByRole('region')).toEqual([])
    expect(within(panel).getByTestId('pg-row-code')).toHaveTextContent('code *')
    expect(within(panel).queryByRole('button', { name: 'Modifier code' })).not.toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Modifier ouverture' }))
    expect(within(panel).getByLabelText('ouverture')).toHaveValue('2026-01-15')
    expect(within(panel).getAllByRole('button', { name: /^Modifier / }).length).toBeGreaterThan(3)
  })

  it('contrôles déduits du modèle : énumération, entier borné, booléen, tableau (critère 2)', async () => {
    setupRich()
    const user = userEvent.setup()
    await user.click(await screen.findByText('ENT1'))
    const panel = screen.getByRole('dialog', { name: 'Valeur ENT1' })
    await user.click(within(panel).getByRole('button', { name: 'Modifier secteur' }))
    expect(within(panel).getByRole('radiogroup', { name: 'secteur' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(within(panel).getByRole('button', { name: 'Modifier niveau' }))
    expect(within(panel).getByRole('radiogroup', { name: 'niveau' })).toHaveTextContent('3 / 5')
    await user.keyboard('{Escape}')
    await user.click(within(panel).getByRole('button', { name: 'Modifier actif' }))
    expect(within(panel).getByRole('switch', { name: 'actif' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(within(panel).getByRole('button', { name: 'Modifier langues' }))
    expect(within(panel).getByRole('textbox', { name: 'Ajouter à langues' })).toBeInTheDocument()
  })

  it('hors des bornes : message sous le champ, compteur, enregistrement refusé (critère 3)', async () => {
    setupRich()
    const user = userEvent.setup()
    await user.click(await screen.findByText('ENT1'))
    const panel = screen.getByRole('dialog', { name: 'Valeur ENT1' })
    await user.click(within(panel).getByRole('button', { name: 'Modifier surface' }))
    const field = within(panel).getByRole('textbox', { name: 'surface' })
    await user.clear(field)
    await user.type(field, '5000{Enter}')
    await waitFor(() => expect(within(panel).getByTestId('pg-row-surface')).toHaveTextContent('Au plus 1000.'))
    expect(await within(panel).findByText('1 modification · 1 erreur')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('un tableau d’objets de 3 éléments : « 3 éléments », dépliable (critère 5)', async () => {
    setupRich()
    const user = userEvent.setup()
    await user.click(await screen.findByText('ENT1'))
    const panel = screen.getByRole('dialog', { name: 'Valeur ENT1' })
    const fold = within(panel).getByRole('button', { name: /3 éléments/ })
    expect(fold).toHaveAttribute('aria-expanded', 'false')
    await user.click(fold)
    expect(within(panel).getByTestId('pg-row-allees.2.numero')).toHaveTextContent('3')
  })

  it('lecture seule : aucun champ ne s’ouvre (critère 6)', async () => {
    setupRich({ readOnly: true })
    const user = userEvent.setup()
    await user.click(await screen.findByText('ENT1'))
    const panel = screen.getByRole('dialog', { name: 'Valeur ENT1' })
    expect(within(panel).queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
    expect(within(panel).getByTestId('pg-row-niveau')).toHaveTextContent('3 / 5')
  })
})

// --- Modifications en attente et relecture de la liste (ticket 24b501cf) --------------------
// Le compagnon, un import ou un autre onglet écrit dans le référentiel pendant une saisie :
// l'écran relit une liste différente. Ce qui attend « Enregistrer » ne doit ni disparaître,
// ni s'appliquer à une autre valeur, ni écraser ce qui vient d'ailleurs.

const COUNTRIES: RefModel = {
  title: 'Pays',
  type: 'object',
  'x-key': ['code'],
  required: ['code'],
  properties: { code: { type: 'string' }, libelle: { type: 'string' } },
}
// Un référentiel sans clé : une valeur n'y a que son contenu pour identité.
const NOTES: RefModel = { title: 'Notes', type: 'object', properties: { libelle: { type: 'string' } } }
const BE = { code: 'BE', libelle: 'Belgique' }
const FR = { code: 'FR', libelle: 'France' }
const AT = { code: 'AT', libelle: 'Autriche' }

/** L'onglet dans la garde des modifications, avec Ctrl+S, comme dans la page. */
function ShortcutHost({ children }: { children: ReactNode }) {
  useSaveShortcut(() => 'values')
  return <>{children}</>
}

function setupLive(initial: Record<string, unknown>[], model: RefModel = COUNTRIES, shortcut = false) {
  // La liste côté serveur : rendue par GET, remplacée par PUT. `failReads` : GET en erreur.
  // `hold` retient la réponse du PUT jusqu'à `release()` ; `refuse` la rend en erreur (bug C13).
  const server = {
    values: initial, puts: [] as Record<string, unknown>[][], failReads: false,
    hold: false, refuse: false, release: () => undefined as void,
  }
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      let body: unknown = {}
      if (path === BASE && method === 'GET' && server.failReads) {
        return Promise.resolve({ ok: false, status: 502, text: () => Promise.resolve(JSON.stringify({ error: 'workdir_unavailable' })) })
      }
      if (path === BASE && method === 'GET') body = { values: server.values, count: server.values.length }
      else if (path === `${BASE}/verification`) body = { ok: true, problems: [] }
      else if (path === BASE && method === 'PUT') {
        const sent = JSON.parse(String(init?.body)).values as Record<string, unknown>[]
        server.puts.push(sent)
        const written = () => {
          if (server.refuse) {
            return { ok: false, status: 409, text: () => Promise.resolve(JSON.stringify({ error: 'draft_conflict' })) }
          }
          server.values = sent
          return { ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ values: sent, count: sent.length, revision: 'draft:2' })) }
        }
        if (!server.hold) return Promise.resolve(written())
        return new Promise((resolve) => {
          server.release = () => resolve(written())
        })
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const tab = <ValuesTab spaceId="s1" branchId="b1" name="degressifs" model={model} readOnly={false} onErrorCount={() => undefined} />
  render(
    <QueryClientProvider client={client}>
      {shortcut ? (
        <UnsavedProvider>
          <ShortcutHost>{tab}</ShortcutHost>
        </UnsavedProvider>
      ) : (
        tab
      )}
    </QueryClientProvider>,
  )
  /** Une écriture venue d'ailleurs, puis ce que fait le volet du compagnon : tout relire. */
  const elsewhere = async (values: Record<string, unknown>[]) => {
    server.values = values
    await act(async () => {
      await client.invalidateQueries()
    })
  }
  return { server, elsewhere }
}

type User = ReturnType<typeof userEvent.setup>

const rowOf = (text: string) => screen.getByText(text).closest('tr') as HTMLElement
const saveValues = () => screen.getByRole('button', { name: 'Enregistrer' })

async function setLibelle(user: User, text: string) {
  const panel = screen.getByRole('dialog')
  await user.click(within(panel).getByRole('button', { name: 'Modifier libelle' }))
  const field = within(panel).getByRole('textbox', { name: 'libelle' })
  await user.clear(field)
  await user.type(field, `${text}{Enter}`)
}
const applyValue = (user: User) => user.click(screen.getByRole('button', { name: 'Appliquer à la valeur' }))

async function addCountry(user: User, code: string) {
  await user.click(screen.getByRole('button', { name: '+ Ajouter' }))
  const panel = screen.getByRole('dialog', { name: 'Nouvelle valeur' })
  await user.click(within(panel).getByRole('button', { name: 'Modifier code' }))
  await user.type(within(panel).getByRole('textbox', { name: 'code' }), `${code}{Enter}`)
  await applyValue(user)
}

describe('Référentiels — onglet Valeurs : modifications en attente et relecture (ticket 24b501cf)', () => {
  it('une valeur ajoutée, non enregistrée, reste quand la liste change ailleurs ; la valeur venue d’ailleurs est là et l’écran le dit (critère 1)', async () => {
    const { elsewhere } = setupLive([BE, FR])
    await screen.findByText('BE')
    const user = userEvent.setup()
    await addCountry(user, 'DE')
    expect(await screen.findByText('DE')).toBeInTheDocument()
    await elsewhere([BE, FR, { code: 'IT', libelle: 'Italie' }])
    expect(await screen.findByText('IT')).toBeInTheDocument()
    expect(screen.getByText('DE')).toBeInTheDocument()
    expect(within(rowOf('DE')).getByText('nouvelle')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('1 modification non enregistrée.')
    expect(screen.getByRole('alert')).toHaveTextContent('La liste a changé ailleurs pendant votre saisie')
  })

  it('une valeur modifiée et une valeur supprimée restent à leur valeur, même décalées ; « Enregistrer » envoie aussi la valeur venue d’ailleurs, puis la table est celle du serveur (critères 2, 3 et 6)', async () => {
    const { server, elsewhere } = setupLive([BE, FR])
    const user = userEvent.setup()
    await user.click(await screen.findByText('FR'))
    await setLibelle(user, 'République')
    await applyValue(user)
    await user.click(screen.getByText('BE'))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    // Insérée en tête : BE et FR changent de rang.
    await elsewhere([AT, BE, FR])
    expect(await screen.findByText('AT')).toBeInTheDocument()
    expect(within(rowOf('FR')).getByText('République')).toBeInTheDocument()
    expect(within(rowOf('FR')).getByText('modifiée')).toBeInTheDocument()
    expect(within(rowOf('BE')).getByText('supprimée')).toBeInTheDocument()
    expect(within(rowOf('AT')).queryByText(/modifiée|supprimée|nouvelle/)).not.toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('2 modifications non enregistrées.')
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0]).toEqual([AT, { code: 'FR', libelle: 'République' }])
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument())
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText('BE')).not.toBeInTheDocument()
    expect(screen.getAllByText('République')).toHaveLength(1)
    expect(within(rowOf('FR')).queryByText('modifiée')).not.toBeInTheDocument()
  })

  it('au retour de « Enregistrer », la valeur ajoutée n’est à aucun moment montrée deux fois ni retirée de la table', async () => {
    const { server } = setupLive([BE, FR])
    await screen.findByText('BE')
    const user = userEvent.setup()
    await addCountry(user, 'DE')
    await waitFor(() => expect(saveValues()).toBeEnabled())
    // Chaque rendu de la table est vu : la liste relue et l'ajout encore en attente ne
    // doivent pas coexister, même le temps d'un rendu.
    const seen: number[] = []
    const observer = new MutationObserver(() => seen.push(screen.queryAllByText('DE').length))
    observer.observe(document.body, { childList: true, subtree: true, characterData: true })
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument())
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50))
    })
    observer.disconnect()
    expect(seen.length).toBeGreaterThan(0)
    expect(Math.max(...seen)).toBe(1)
    expect(Math.min(...seen)).toBe(1)
    expect(screen.getAllByText('DE')).toHaveLength(1)
  })

  it('la même valeur modifiée ici et ailleurs : la saisie reste, la ligne et l’avis le signalent ; rouvrir et appliquer la garde en le sachant (critère 4)', async () => {
    const { server, elsewhere } = setupLive([BE, FR])
    const user = userEvent.setup()
    await user.click(await screen.findByText('FR'))
    await setLibelle(user, 'République')
    await applyValue(user)
    await elsewhere([BE, { code: 'FR', libelle: 'Frankreich' }])
    await waitFor(() => expect(within(rowOf('FR')).getByText('modifiée ailleurs')).toBeInTheDocument())
    expect(within(rowOf('FR')).getByText('République')).toBeInTheDocument()
    expect(screen.queryByText('Frankreich')).not.toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('1 valeur modifiée ou supprimée ici a aussi changé ailleurs')
    // La personne rouvre la valeur, voit ce qui diffère de la version du serveur, et applique.
    await user.click(screen.getByText('FR'))
    expect(within(screen.getByRole('dialog')).getByText('1 modification')).toBeInTheDocument()
    await applyValue(user)
    expect(within(rowOf('FR')).queryByText('modifiée ailleurs')).not.toBeInTheDocument()
    expect(screen.getByRole('alert')).not.toHaveTextContent('a aussi changé ailleurs')
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0]).toEqual([BE, { code: 'FR', libelle: 'République' }])
  })

  it('supprimée ici et modifiée ailleurs, modifiée ici et supprimée ailleurs : signalées, rien n’est perdu (critère 4)', async () => {
    const { elsewhere } = setupLive([AT, BE, FR])
    const user = userEvent.setup()
    await user.click(await screen.findByText('BE'))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    await user.click(screen.getByText('FR'))
    await setLibelle(user, 'République')
    await applyValue(user)
    await elsewhere([AT, { code: 'BE', libelle: 'België' }])
    await waitFor(() => expect(within(rowOf('BE')).getByText('modifiée ailleurs')).toBeInTheDocument())
    expect(within(rowOf('BE')).getByText('supprimée')).toBeInTheDocument()
    expect(within(rowOf('BE')).getByText('België')).toBeInTheDocument()
    expect(within(rowOf('République')).getByText('supprimée ailleurs')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('2 valeurs modifiées ou supprimées ici ont aussi changé ailleurs')
    expect(screen.getByRole('status')).toHaveTextContent('2 modifications non enregistrées.')
  })

  it('panneau ouvert pendant la relecture : « Appliquer » va à la valeur ouverte, pas à celle qui a pris son rang (critère 5)', async () => {
    const { server, elsewhere } = setupLive([BE, FR])
    const user = userEvent.setup()
    await user.click(await screen.findByText('FR'))
    await setLibelle(user, 'République')
    // Insérée en tête : le rang de FR est maintenant celui de BE.
    await elsewhere([AT, BE, FR])
    await screen.findByText('AT')
    await applyValue(user)
    expect(within(rowOf('FR')).getByText('République')).toBeInTheDocument()
    expect(within(rowOf('BE')).getByText('Belgique')).toBeInTheDocument()
    expect(within(rowOf('BE')).queryByText('modifiée')).not.toBeInTheDocument()
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0]).toEqual([AT, BE, { code: 'FR', libelle: 'République' }])
  })

  it('panneau ouvert sur une valeur modifiée ailleurs entre-temps : la saisie est appliquée à cette valeur, et signalée (critères 4 et 5)', async () => {
    const { elsewhere } = setupLive([BE, FR])
    const user = userEvent.setup()
    await user.click(await screen.findByText('FR'))
    await setLibelle(user, 'République')
    await elsewhere([BE, { code: 'FR', libelle: 'Frankreich' }])
    await applyValue(user)
    expect(within(rowOf('FR')).getByText('République')).toBeInTheDocument()
    expect(within(rowOf('FR')).getByText('modifiée ailleurs')).toBeInTheDocument()
    expect(within(rowOf('BE')).queryByText(/modifiée/)).not.toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('1 valeur modifiée ou supprimée ici a aussi changé ailleurs')
  })

  it('panneau ouvert sur une valeur supprimée ailleurs : un message le dit, rien n’est écrit (critère 5)', async () => {
    const { elsewhere } = setupLive([AT, BE, FR])
    const user = userEvent.setup()
    await user.click(await screen.findByText('BE'))
    await setLibelle(user, 'Flandre')
    await elsewhere([AT, FR])
    expect(await screen.findByRole('alert')).toHaveTextContent('Cette valeur n’existe plus dans la liste')
    // La saisie reste lisible, mais ne peut plus être appliquée.
    expect(within(screen.getByRole('dialog')).getByText('Flandre')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Appliquer à la valeur' })).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(within(rowOf('AT')).getByText('Autriche')).toBeInTheDocument()
    expect(within(rowOf('FR')).getByText('France')).toBeInTheDocument()
  })

  it('référentiel sans clé, panneau ouvert pendant la relecture : la valeur ouverte reçoit la saisie malgré son nouveau rang (critère 5)', async () => {
    const { server, elsewhere } = setupLive([{ libelle: 'alpha' }, { libelle: 'beta' }], NOTES)
    const user = userEvent.setup()
    await user.click(await screen.findByText('beta'))
    await setLibelle(user, 'gamma')
    await elsewhere([{ libelle: 'zero' }, { libelle: 'alpha' }, { libelle: 'beta' }])
    await screen.findByText('zero')
    await applyValue(user)
    expect(within(rowOf('gamma')).getByText('modifiée')).toBeInTheDocument()
    expect(within(rowOf('alpha')).queryByText('modifiée')).not.toBeInTheDocument()
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0]).toEqual([{ libelle: 'zero' }, { libelle: 'alpha' }, { libelle: 'gamma' }])
  })

  it('référentiel sans clé, valeur ouverte remplacée ailleurs : un message le dit, aucune autre ligne n’est touchée (critère 5)', async () => {
    const { elsewhere } = setupLive([{ libelle: 'alpha' }, { libelle: 'beta' }], NOTES)
    const user = userEvent.setup()
    await user.click(await screen.findByText('beta'))
    await setLibelle(user, 'gamma')
    await elsewhere([{ libelle: 'alpha' }, { libelle: 'bêta' }])
    expect(await screen.findByRole('alert')).toHaveTextContent('Cette valeur n’existe plus dans la liste')
    expect(screen.queryByRole('button', { name: 'Appliquer à la valeur' })).not.toBeInTheDocument()
    expect(screen.queryByText('modifiée')).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('sans modification en attente, la table suit le serveur sans rien annoncer ; « Annuler les modifications » rend la liste du serveur (critère 6)', async () => {
    const { server, elsewhere } = setupLive([BE, FR])
    await screen.findByText('BE')
    await elsewhere([AT, BE, FR])
    expect(await screen.findByText('AT')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    const user = userEvent.setup()
    await addCountry(user, 'DE')
    await elsewhere([AT, FR])
    await waitFor(() => expect(screen.queryByText('BE')).not.toBeInTheDocument())
    expect(screen.getByRole('alert')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Annuler les modifications' }))
    expect(screen.queryByText('DE')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.getByText('AT')).toBeInTheDocument()
    expect(screen.getByText('FR')).toBeInTheDocument()
    expect(server.puts).toEqual([])
  })

  it('une autre branche n’est pas une relecture : ce qui attendait sur la précédente ne s’applique pas à sa liste', async () => {
    const lists: Record<string, Record<string, unknown>[]> = { b1: [BE, FR], b2: [AT, BE] }
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string) => {
        const branch = /branches\/(b\d)\//.exec(path)?.[1] ?? ''
        const body = path.endsWith('/verification') ? { ok: true, problems: [] } : { values: lists[branch], count: lists[branch].length }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const tab = (branchId: string) => (
      <QueryClientProvider client={client}>
        <ValuesTab spaceId="s1" branchId={branchId} name="degressifs" model={COUNTRIES} readOnly={false} onErrorCount={() => undefined} />
      </QueryClientProvider>
    )
    const view = render(tab('b1'))
    const user = userEvent.setup()
    await user.click(await screen.findByText('BE'))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    expect(screen.getByRole('status')).toHaveTextContent('1 modification non enregistrée.')
    view.rerender(tab('b2'))
    expect(await screen.findByText('AT')).toBeInTheDocument()
    // BE existe aussi sur l'autre branche : la suppression en attente ne l'y suit pas.
    expect(within(rowOf('BE')).queryByText('supprimée')).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('enregistré, mais la relecture de la liste échoue : ce qui attendait reste à l’écran au lieu de sembler perdu', async () => {
    const { server } = setupLive([BE, FR])
    await screen.findByText('BE')
    const user = userEvent.setup()
    await addCountry(user, 'DE')
    await waitFor(() => expect(saveValues()).toBeEnabled())
    server.failReads = true
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    await waitFor(() => expect(saveValues()).toBeEnabled())
    expect(screen.getByText('DE')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('1 modification non enregistrée.')
  })

  it('liste vide, puis une clé accentuée : la valeur ajoutée et celle venue d’ailleurs partent ensemble (critère 7)', async () => {
    const { server, elsewhere } = setupLive([])
    expect(await screen.findByText('Aucune valeur pour l’instant.')).toBeInTheDocument()
    const user = userEvent.setup()
    await addCountry(user, 'ÉG')
    await elsewhere([{ code: 'CÔ', libelle: 'Côte d’Ivoire' }])
    expect(await screen.findByText('CÔ')).toBeInTheDocument()
    // La valeur à clé accentuée, modifiée ici, garde sa saisie quand la liste change encore.
    await user.click(screen.getByText('CÔ'))
    await setLibelle(user, 'Côte-d’Ivoire')
    await applyValue(user)
    await elsewhere([{ code: 'CÔ', libelle: 'Côte d’Ivoire' }, AT])
    await screen.findByText('AT')
    expect(within(rowOf('CÔ')).getByText('Côte-d’Ivoire')).toBeInTheDocument()
    expect(within(rowOf('CÔ')).queryByText('modifiée ailleurs')).not.toBeInTheDocument()
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0]).toEqual([{ code: 'CÔ', libelle: 'Côte-d’Ivoire' }, AT, { code: 'ÉG' }])
  })

  it('plusieurs centaines de valeurs : une suppression en attente hors de la page affichée survit à la relecture (critère 7)', async () => {
    const many = Array.from({ length: 320 }, (_, i) => ({ code: `P${String(i).padStart(3, '0')}`, libelle: `pays ${i}` }))
    const { server, elsewhere } = setupLive(many)
    const user = userEvent.setup()
    await user.click(await screen.findByText('P007'))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    await user.click(screen.getByRole('button', { name: 'Suivante' }))
    expect(screen.queryByText('P007')).not.toBeInTheDocument()
    await elsewhere([{ code: 'A000', libelle: 'ajoutée ailleurs' }, ...many])
    expect(await screen.findByText('Page 2 / 7 — 321 valeur(s)')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('1 modification non enregistrée.')
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0]).toHaveLength(320)
    expect(server.puts[0].map((v) => v.code)).not.toContain('P007')
    expect(server.puts[0][0]).toEqual({ code: 'A000', libelle: 'ajoutée ailleurs' })
  })
})

// Décision de Gael (9 décembre 2026, ticket 24b501cf) : pour chaque valeur en conflit
// (modifiée ailleurs, supprimée ailleurs), la personne choisit sa version ou celle du
// serveur ; « Enregistrer » attend ce choix.
const choice = (text: string) => within(rowOf(text)).getByRole('group', { name: 'Version à garder' })
const keepMine = (user: User, text: string) => user.click(within(choice(text)).getByRole('button', { name: 'Garder ma version' }))
const takeServer = (user: User, text: string) =>
  user.click(within(choice(text)).getByRole('button', { name: 'Prendre celle du serveur' }))
/** Laisse passer la vérification en continu (300 ms) : un bouton encore grisé l'est alors
 *  pour le conflit, pas pour une vérification en attente. */
async function verified() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 400))
  })
}

describe('Référentiels — onglet Valeurs : trancher chaque conflit avant d’enregistrer (décision de Gael, ticket 24b501cf)', () => {
  /** FR modifiée ici (« République »), puis modifiée ailleurs (« Frankreich »). */
  async function modifiedBothSides() {
    const context = setupLive([BE, FR])
    const user = userEvent.setup()
    await user.click(await screen.findByText('FR'))
    await setLibelle(user, 'République')
    await applyValue(user)
    await context.elsewhere([BE, { code: 'FR', libelle: 'Frankreich' }])
    await waitFor(() => expect(within(rowOf('FR')).getByText('modifiée ailleurs')).toBeInTheDocument())
    return { ...context, user }
  }

  it('modifiée ici et ailleurs : « Enregistrer » attend le choix ; « Garder ma version » l’envoie', async () => {
    const { server, user } = await modifiedBothSides()
    await verified()
    expect(saveValues()).toBeDisabled()
    expect(screen.getByRole('alert')).toHaveTextContent('choisissez votre version ou celle du serveur avant d’enregistrer')
    await keepMine(user, 'FR')
    // Le choix n'ouvre pas la valeur.
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(within(rowOf('FR')).queryByText('modifiée ailleurs')).not.toBeInTheDocument()
    expect(within(rowOf('FR')).getByText('République')).toBeInTheDocument()
    expect(screen.getByRole('alert')).not.toHaveTextContent('a aussi changé ailleurs')
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0]).toEqual([BE, { code: 'FR', libelle: 'République' }])
  })

  it('modifiée ici et ailleurs : « Prendre celle du serveur » abandonne la saisie, plus rien à enregistrer', async () => {
    const { server, user } = await modifiedBothSides()
    await takeServer(user, 'FR')
    expect(within(rowOf('FR')).getByText('Frankreich')).toBeInTheDocument()
    expect(screen.queryByText('République')).not.toBeInTheDocument()
    expect(within(rowOf('FR')).queryByText('modifiée')).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Version à garder' })).not.toBeInTheDocument()
    await verified()
    expect(saveValues()).toBeDisabled()
    expect(server.puts).toHaveLength(0)
  })

  it('valeur ouverte dans le panneau : « Prendre celle du serveur » ferme le panneau avec la saisie abandonnée', async () => {
    const { user } = await modifiedBothSides()
    await user.click(screen.getByText('FR'))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    // Le panneau montre aussi « FR » : la ligne se cherche dans la table.
    const line = within(screen.getByRole('table')).getByText('FR').closest('tr') as HTMLElement
    await user.click(within(line).getByRole('button', { name: 'Prendre celle du serveur' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(within(rowOf('FR')).getByText('Frankreich')).toBeInTheDocument()
  })

  it('deux conflits (supprimée ici / modifiée ailleurs, modifiée ici / supprimée ailleurs) : « Enregistrer » attend le dernier choix', async () => {
    const { server, elsewhere } = setupLive([AT, BE, FR])
    const user = userEvent.setup()
    await user.click(await screen.findByText('BE'))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    await user.click(screen.getByText('FR'))
    await setLibelle(user, 'République')
    await applyValue(user)
    await elsewhere([AT, { code: 'BE', libelle: 'België' }])
    await waitFor(() => expect(within(rowOf('République')).getByText('supprimée ailleurs')).toBeInTheDocument())
    // Garder ma suppression de BE : un conflit reste.
    await keepMine(user, 'België')
    expect(within(rowOf('België')).getByText('supprimée')).toBeInTheDocument()
    expect(within(rowOf('België')).queryByText('modifiée ailleurs')).not.toBeInTheDocument()
    await verified()
    expect(saveValues()).toBeDisabled()
    // Prendre la version du serveur pour FR : elle n'y est plus, la ligne disparaît.
    await takeServer(user, 'République')
    expect(screen.queryByText('République')).not.toBeInTheDocument()
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0]).toEqual([AT])
  })

  /** 320 valeurs ; P007 modifiée ici, puis modifiée ailleurs. */
  async function conflictInLongList() {
    const many = Array.from({ length: 320 }, (_, i) => ({ code: `P${String(i).padStart(3, '0')}`, libelle: `pays ${i}` }))
    const context = setupLive(many)
    const user = userEvent.setup()
    await user.click(await screen.findByText('P007'))
    await setLibelle(user, 'modifié ici')
    await applyValue(user)
    await context.elsewhere(many.map((v) => (v.code === 'P007' ? { ...v, libelle: 'modifié ailleurs' } : v)))
    await waitFor(() => expect(within(rowOf('P007')).getByText('modifiée ailleurs')).toBeInTheDocument())
    return { ...context, user }
  }
  const inNotice = () => within(screen.getByRole('alert'))

  it('valeur en conflit hors de la page affichée : l’avis la nomme et permet de garder sa version (critère 7)', async () => {
    const { server, user } = await conflictInLongList()
    await user.click(screen.getByRole('button', { name: 'Suivante' }))
    expect(screen.queryByText('P007')).not.toBeInTheDocument()
    expect(inNotice().getByText('« P007 »')).toBeInTheDocument()
    await user.click(inNotice().getByRole('button', { name: 'Garder ma version' }))
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0].find((v) => v.code === 'P007')).toEqual({ code: 'P007', libelle: 'modifié ici' })
  })

  it('valeur en conflit masquée par la recherche : l’avis permet de prendre celle du serveur', async () => {
    const { server, user } = await conflictInLongList()
    await user.type(screen.getByRole('searchbox', { name: 'Rechercher' }), 'P1')
    expect(screen.queryByText('P007')).not.toBeInTheDocument()
    await user.click(inNotice().getByRole('button', { name: 'Prendre celle du serveur' }))
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    await verified()
    expect(saveValues()).toBeDisabled()
    expect(server.puts).toHaveLength(0)
  })

  it('Ctrl+S n’enregistre pas tant qu’un conflit n’est pas tranché, puis enregistre', async () => {
    const { server, elsewhere } = setupLive([BE, FR], COUNTRIES, true)
    const user = userEvent.setup()
    await user.click(await screen.findByText('FR'))
    await setLibelle(user, 'République')
    await applyValue(user)
    await elsewhere([BE, { code: 'FR', libelle: 'Frankreich' }])
    await waitFor(() => expect(within(rowOf('FR')).getByText('modifiée ailleurs')).toBeInTheDocument())
    await verified()
    await user.keyboard('{Control>}s{/Control}')
    await verified()
    expect(server.puts).toHaveLength(0)
    await keepMine(user, 'FR')
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.keyboard('{Control>}s{/Control}')
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0]).toEqual([BE, { code: 'FR', libelle: 'République' }])
  })

  it('modifiée ici, supprimée ailleurs, « Garder ma version » : la valeur devient nouvelle et l’enregistrement la recrée', async () => {
    const { server, elsewhere } = setupLive([BE, FR])
    const user = userEvent.setup()
    await user.click(await screen.findByText('FR'))
    await setLibelle(user, 'République')
    await applyValue(user)
    await elsewhere([BE])
    await waitFor(() => expect(within(rowOf('République')).getByText('supprimée ailleurs')).toBeInTheDocument())
    await keepMine(user, 'République')
    expect(within(rowOf('République')).getByText('nouvelle')).toBeInTheDocument()
    expect(within(rowOf('République')).queryByText('supprimée ailleurs')).not.toBeInTheDocument()
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
    expect(server.puts[0]).toEqual([BE, { code: 'FR', libelle: 'République' }])
  })
})

describe('Référentiels — onglet Valeurs en vue « Publiée » (ticket 8c590ff2)', () => {
  it('la vérification automatique des valeurs ne fait pas repasser la vue en « Fusionnée »', async () => {
    writeDraftView('b1', 'published')
    const calls: { method: string; path: string }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        const method = init?.method ?? 'GET'
        calls.push({ method, path })
        const body = path.endsWith('/verification') ? { ok: true, problems: [] } : { values: VALUES, count: VALUES.length }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ValuesTab spaceId="s1" branchId="b1" name="degressifs" model={MODEL} readOnly onErrorCount={vi.fn()} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('BE')).toBeInTheDocument()
    // La vérification est une lecture : calculée, elle aussi, sur la branche publiée (ticket edb24b54).
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path === `${BASE}/verification?view=published`)).toBe(true),
    )
    expect(readDraftView('b1')).toBe('published')
    // Les valeurs lues sont celles de la branche publiée.
    expect(calls.find((c) => c.method === 'GET')?.path).toContain('view=published')
    window.localStorage.clear()
  })
})

// Bug C13 (cause commune n° 4, ticket 83b95514) : une valeur appliquée pendant qu'un
// enregistrement est en cours était effacée au retour.
describe('Référentiels — onglet Valeurs : saisie pendant un enregistrement (bug C13)', () => {
  async function savingWith(server: ReturnType<typeof setupLive>['server'], user: User) {
    server.hold = true
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(1))
  }
  async function released(server: ReturnType<typeof setupLive>['server']) {
    server.hold = false
    await act(async () => server.release())
    // Le bouton reprend son nom une fois l'envoi et la relecture finis.
    await screen.findByRole('button', { name: 'Enregistrer' })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30))
    })
  }

  it('une modification appliquée pendant l’envoi reste en attente, « Enregistrer » l’envoie ensuite', async () => {
    const { server } = setupLive([BE, FR])
    await screen.findByText('BE')
    const user = userEvent.setup()
    await addCountry(user, 'DE')
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await savingWith(server, user)
    await user.click(screen.getByText('FR'))
    await setLibelle(user, 'République')
    await applyValue(user)
    await released(server)
    expect(within(rowOf('FR')).getByText('République')).toBeInTheDocument()
    expect(within(rowOf('FR')).getByText('modifiée')).toBeInTheDocument()
    expect(screen.getAllByText('DE')).toHaveLength(1)
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(2))
    expect(server.puts[1]).toEqual([BE, { code: 'FR', libelle: 'République' }, { code: 'DE' }])
  })

  it('une suppression et un ajout appliqués pendant l’envoi restent en attente', async () => {
    const { server } = setupLive([BE, FR])
    await screen.findByText('BE')
    const user = userEvent.setup()
    await user.click(screen.getByText('FR'))
    await setLibelle(user, 'République')
    await applyValue(user)
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await savingWith(server, user)
    await user.click(screen.getByText('BE'))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    await addCountry(user, 'AT')
    await released(server)
    expect(within(rowOf('BE')).getByText('supprimée')).toBeInTheDocument()
    expect(screen.getAllByText('AT')).toHaveLength(1)
    expect(within(rowOf('FR')).queryByText('modifiée')).not.toBeInTheDocument()
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(2))
    expect(server.puts[1]).toEqual([{ code: 'FR', libelle: 'République' }, { code: 'AT' }])
  })

  it('la valeur qui vient d’être ajoutée, modifiée pendant l’envoi : montrée une fois, sa modification en attente', async () => {
    const { server } = setupLive([BE, FR])
    await screen.findByText('BE')
    const user = userEvent.setup()
    await addCountry(user, 'DE')
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await savingWith(server, user)
    await user.click(screen.getByText('DE'))
    await setLibelle(user, 'Allemagne')
    await applyValue(user)
    // À aucun rendu la valeur n'est montrée deux fois (liste relue et ajout en attente).
    const seen: number[] = []
    const observer = new MutationObserver(() => seen.push(screen.queryAllByText('DE').length))
    observer.observe(document.body, { childList: true, subtree: true, characterData: true })
    await released(server)
    observer.disconnect()
    expect(seen.length).toBeGreaterThan(0)
    expect(Math.max(...seen)).toBe(1)
    expect(screen.getAllByText('DE')).toHaveLength(1)
    expect(within(rowOf('DE')).getByText('Allemagne')).toBeInTheDocument()
    expect(screen.queryByText('modifiée ailleurs')).not.toBeInTheDocument()
    await waitFor(() => expect(saveValues()).toBeEnabled())
    await user.click(saveValues())
    await waitFor(() => expect(server.puts).toHaveLength(2))
    expect(server.puts[1]).toEqual([BE, FR, { code: 'DE', libelle: 'Allemagne' }])
  })

  it('enregistrement refusé : tout reste en attente, y compris ce qui a été appliqué pendant l’envoi', async () => {
    const { server } = setupLive([BE, FR])
    await screen.findByText('BE')
    const user = userEvent.setup()
    await addCountry(user, 'DE')
    await waitFor(() => expect(saveValues()).toBeEnabled())
    server.refuse = true
    await savingWith(server, user)
    await user.click(screen.getByText('FR'))
    await setLibelle(user, 'République')
    await applyValue(user)
    await released(server)
    expect(screen.getAllByText('DE')).toHaveLength(1)
    expect(within(rowOf('FR')).getByText('République')).toBeInTheDocument()
    expect(saveValues()).toBeEnabled()
  })
})
