import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ASSET, CREATE, DELETE, DIAGRAM, REVIEW, RULES, UPDATE, diagramKind, kindAllows } from './kindRights'
import { ProfileKindRights } from './pages/ProfileKindRights'
import type { KindRightsValue } from './pages/ProfileKindRights'
import { creatableKinds } from './themes/CreateElement'

// Genres du ticket 6aee9bd6 : domaine, dataset, asset et chaque type de diagramme, dans la
// même grille et avec la même règle que la cartographie (ticket e33f145d).

const CLASSES = diagramKind('classes')
const BPMN = diagramKind('bpmn')

function mockFetch(routes: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      const found = path in routes
      return Promise.resolve({
        ok: found,
        status: found ? 200 : 404,
        text: () => Promise.resolve(JSON.stringify(found ? routes[path] : {})),
      })
    }),
  )
}

function wrap(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

afterEach(() => vi.unstubAllGlobals())

const writes = (capability: string) => ({ create: capability, update: capability, delete: capability })

// Ce que rend `GET /api/profiles/kinds` : les lignes viennent du registre du serveur. « gantt »
// n'est connu nulle part dans l'écran (critère 7).
const KINDS = {
  genres: [
    {
      genre: DIAGRAM,
      actions: [CREATE, UPDATE, DELETE],
      typed: true,
      fallback: writes('cartographie:write'),
      kinds: [
        { kind: BPMN, label: 'Processus BPMN', spaces: [], actions: [CREATE, UPDATE, DELETE], fallback: writes('cartographie:write') },
        { kind: CLASSES, label: 'Diagramme de classes / datasets', spaces: [], actions: [UPDATE], fallback: writes('curation:write') },
        { kind: diagramKind('gantt'), label: 'Diagramme de Gantt', spaces: [], actions: [CREATE, UPDATE, DELETE] },
      ],
    },
    {
      genre: ASSET,
      actions: [CREATE, UPDATE, DELETE, REVIEW, RULES],
      typed: false,
      fallback: { ...writes('curation:write'), review: 'curation:review', rules: 'curation:rules' },
      kinds: [{ kind: ASSET, label: 'Asset de curation', spaces: [] }],
    },
  ],
}

function Grid({ onValue }: { onValue: (v: KindRightsValue) => void }) {
  const [value, setValue] = useState<KindRightsValue>({})
  return (
    <ProfileKindRights
      value={value}
      capabilities={new Set(['curation:write'])}
      onChange={(next) => {
        setValue(next)
        onValue(next)
      }}
    />
  )
}

describe('kindAllows (genres du ticket 6aee9bd6)', () => {
  it('le repli propre d’un type passe avant celui du genre', () => {
    const state = { defaults: { [DIAGRAM]: [] }, type_defaults: { [CLASSES]: [UPDATE] }, kinds: {} }
    expect(kindAllows(state, CLASSES, UPDATE)).toBe(true)
    expect(kindAllows(state, BPMN, CREATE)).toBe(false)
    const named = { ...state, kinds: { [CLASSES]: [] } }
    expect(kindAllows(named, CLASSES, UPDATE)).toBe(false)
  })
})

describe('ProfileKindRights (genres du ticket 6aee9bd6)', () => {
  it('un type de diagramme enregistré au serveur apparaît sans rien changer à l’écran', async () => {
    mockFetch({ '/api/profiles/kinds': KINDS })
    wrap(<Grid onValue={() => undefined} />)
    expect(await screen.findByText('Diagramme de Gantt')).toBeInTheDocument()
    // Les lignes connues sont traduites ; relire et gérer les règles sont des colonnes d'Asset.
    expect(screen.getByText('Processus BPMN')).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Relire / valider' })).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Gérer les règles' })).toBeInTheDocument()
  })

  it('le diagramme de classes suit son propre repli et n’offre que « modifier »', async () => {
    mockFetch({ '/api/profiles/kinds': KINDS })
    const values: KindRightsValue[] = []
    const user = userEvent.setup()
    wrap(<Grid onValue={(v) => values.push(v)} />)
    const label = 'Diagramme de classes / datasets'
    const set = await screen.findByRole('checkbox', { name: `Régler les droits sur ${label}` })
    // Une seule case : créer et supprimer sont « sans objet » pour ce type.
    const cells = screen.getAllByRole('checkbox', { name: new RegExp(` : ${label.replace(/[/]/g, '\\/')}$`) })
    expect(cells).toHaveLength(1)
    // `curation:write` coché : le repli du diagramme de classes le donne, pas celui des
    // diagrammes de la cartographie.
    expect((cells[0] as HTMLInputElement).checked).toBe(true)
    const bpmn = screen.getAllByRole('checkbox', { name: / : Processus BPMN$/ })
    expect(bpmn.map((c) => (c as HTMLInputElement).checked)).toEqual([false, false, false])
    await user.click(set)
    expect(values.at(-1)).toEqual({ [CLASSES]: [UPDATE] })
  })
})

describe('creatableKinds (création depuis un thème)', () => {
  it('un diagramme suit « ajouter » sur son type plutôt que la capacité', () => {
    const can = (kind: string, action: string) => kind === BPMN && action === CREATE
    const kinds = creatableKinds(['documentation:write'], can)
    expect(kinds).toContain('processus')
    expect(kinds).not.toContain('decision')
    expect(kinds).toContain('document')
    // Sans droits par genre fournis, la capacité comme avant.
    expect(creatableKinds(['cartographie:write'])).toContain('decision')
  })
})
