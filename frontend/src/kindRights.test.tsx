import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CREATE, DELETE, UPDATE, VIEW, cartoKind, gestureState, kindAllows, useKindRights } from './kindRights'
import { ProfileKindRights } from './pages/ProfileKindRights'
import type { KindRightsValue } from './pages/ProfileKindRights'

const APP = cartoKind('application', false)
const FLUX = cartoKind('flux', true)
const t = ((key: string) => key) as unknown as TFunction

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

describe('kindAllows', () => {
  it('suit la clé nommée, sinon le repli du genre', () => {
    const state = { defaults: { 'cartographie-objet': [VIEW], 'cartographie-relation': [] }, kinds: { [APP]: [VIEW, UPDATE] } }
    expect(kindAllows(state, APP, UPDATE)).toBe(true)
    expect(kindAllows(state, APP, CREATE)).toBe(false)
    expect(kindAllows(state, cartoKind('serveur', false), VIEW)).toBe(true)
    expect(kindAllows(state, FLUX, CREATE)).toBe(false)
  })
})

describe('gestureState', () => {
  it('le verrou passe avant le droit, et un geste permis n’a pas de raison', () => {
    expect(gestureState(t, { allowed: true })).toEqual({ disabled: false, reason: null })
    expect(gestureState(t, { allowed: false })).toEqual({ disabled: true, reason: 'kindGestureNoRight' })
    expect(gestureState(t, { allowed: false, locked: 'Verrouillé' })).toEqual({ disabled: true, reason: 'Verrouillé' })
  })
})

function Probe() {
  const can = useKindRights('s1')
  return <p>{[can(APP, UPDATE), can(APP, DELETE), can(FLUX, CREATE)].map(String).join(',')}</p>
}

describe('useKindRights', () => {
  it('lit l’état du serveur pour l’espace', async () => {
    mockFetch({
      '/api/session': { authenticated: true, capabilities: ['cartographie:read'] },
      '/api/spaces/s1/kind-rights': { defaults: { 'cartographie-objet': [VIEW] }, kinds: { [APP]: [VIEW, UPDATE], [FLUX]: [CREATE] } },
    })
    wrap(<Probe />)
    await waitFor(() => expect(screen.getByText('true,false,true')).toBeInTheDocument())
  })

  it('sans réponse lisible, retombe sur les capacités de l’espace (`/me`)', async () => {
    mockFetch({
      '/api/session': { authenticated: true, capabilities: [] },
      '/api/spaces/s1/me': { capabilities: ['cartographie:read', 'cartographie:write'] },
    })
    wrap(<Probe />)
    await waitFor(() => expect(screen.getByText('true,true,true')).toBeInTheDocument())
  })

  it('sans réponse lisible, ne retombe jamais sur l’union des espaces (ticket 86c29891)', async () => {
    mockFetch({
      '/api/session': { authenticated: true, capabilities: [], space_capabilities: ['cartographie:write'] },
      '/api/spaces/s1/me': { capabilities: ['cartographie:read'] },
    })
    wrap(<Probe />)
    await new Promise((resolve) => setTimeout(resolve, 30))
    expect(screen.getByText('false,false,false')).toBeInTheDocument()
  })
})

const KINDS = {
  genres: [
    {
      genre: 'cartographie-objet',
      actions: [VIEW, CREATE, UPDATE, DELETE],
      typed: true,
      fallback: { view: 'cartographie:read', create: 'cartographie:write', update: 'cartographie:write', delete: 'cartographie:write' },
      kinds: [{ kind: APP, label: 'Application', spaces: ['modele'] }],
    },
  ],
}

function Grid({ initial, onValue }: { initial: KindRightsValue; onValue: (v: KindRightsValue) => void }) {
  const [value, setValue] = useState(initial)
  return (
    <ProfileKindRights
      value={value}
      capabilities={new Set(['cartographie:read'])}
      onChange={(next) => {
        setValue(next)
        onValue(next)
      }}
    />
  )
}

describe('ProfileKindRights', () => {
  it('règle une ligne à partir du repli, puis coche une action', async () => {
    mockFetch({ '/api/profiles/kinds': KINDS })
    const values: KindRightsValue[] = []
    const user = userEvent.setup()
    wrap(<Grid initial={{}} onValue={(v) => values.push(v)} />)
    const set = await screen.findByRole('checkbox', { name: 'Régler les droits sur Application' })
    // Non réglée : les actions montrent le repli (lecture seule), grisées.
    const actions = screen.getAllByRole('checkbox', { name: / : Application$/ })
    expect(actions.map((a) => (a as HTMLInputElement).checked)).toEqual([true, false, false, false])
    expect(actions.every((a) => (a as HTMLInputElement).disabled)).toBe(true)
    await user.click(set)
    expect(values.at(-1)).toEqual({ [APP]: [VIEW] })
    await user.click(screen.getAllByRole('checkbox', { name: / : Application$/ })[2])
    expect(values.at(-1)).toEqual({ [APP]: [VIEW, UPDATE] })
  })

  it('signale un réglage orphelin et permet de le retirer', async () => {
    mockFetch({ '/api/profiles/kinds': KINDS })
    const values: KindRightsValue[] = []
    const user = userEvent.setup()
    wrap(<Grid initial={{ 'cartographie-objet:disparu': [] }} onValue={(v) => values.push(v)} />)
    expect(await screen.findByText('cartographie-objet:disparu')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retirer' }))
    expect(values.at(-1)).toEqual({})
  })
})
