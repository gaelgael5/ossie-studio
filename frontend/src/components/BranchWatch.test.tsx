import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BranchWatch } from '../apiClient'
import { OutdatedWatchesIndicator, WatchBadge, WatchPanel } from './BranchWatch'

// Surveillance des branches distantes (ticket ccb505f1) : badge, bloc « Surveillance »
// et indicateur global de l'en-tête.

const WATCH: BranchWatch = {
  forge: 'github',
  enabled: true,
  interval_minutes: 240,
  min_interval_minutes: 15,
  default_interval_minutes: 240,
  needs_feed_token: false,
  feed_token_ready: false,
  connection_label: 'github',
  repository: 'octo/app',
  branch: 'main',
  status: 'ok',
  error_code: null,
  last_checked_at: '2026-12-03T08:00:00Z',
  next_check_at: '2026-12-03T12:00:00Z',
  known_commit: 'a'.repeat(40),
  remote_commit: 'b'.repeat(40),
  behind_by: 2,
  outdated: true,
  can_edit: true,
}

type Reply = { status?: number; body: unknown }
type Call = { method: string; url: string; body?: string }

function stubFetch(route: (method: string, url: string) => Reply): Call[] {
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, url, body: init?.body as string | undefined })
      const reply = route(method, url)
      const status = reply.status ?? 200
      return Promise.resolve({
        ok: status < 400,
        status,
        text: () => Promise.resolve(JSON.stringify(reply.body)),
      })
    }),
  )
  return calls
}

function wrap(node: ReactNode) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>,
  )
}

const SOURCE_TARGET = { kind: 'source' as const, spaceId: 's1', branchId: 'b1', slug: 'app' }

afterEach(() => vi.unstubAllGlobals())

describe('WatchBadge', () => {
  it('affiche « À mettre à jour » et le nombre de commits quand la forge le donne', () => {
    const base = { enabled: true, status: 'ok' as const, error_code: null }
    const { rerender } = wrap(<WatchBadge watch={{ ...base, outdated: true, behind_by: 2 }} />)
    expect(screen.getByText('À mettre à jour (2 commits)')).toBeInTheDocument()
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <WatchBadge watch={{ ...base, outdated: true, behind_by: null }} />
      </QueryClientProvider>,
    )
    // Azure DevOps ne rend que la tête : « en retard », sans nombre.
    expect(screen.getByText('À mettre à jour')).toBeInTheDocument()
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <WatchBadge watch={{ ...base, outdated: false }} />
      </QueryClientProvider>,
    )
    expect(screen.queryByText(/À mettre à jour/)).not.toBeInTheDocument()
  })
})

describe('WatchPanel', () => {
  it('sans droit de modifier : bloc en lecture seule, le badge et la cause restent visibles', async () => {
    stubFetch(() => ({
      body: { ...WATCH, can_edit: false, status: 'error', error_code: 'forge_branch_not_found' },
    }))
    wrap(<WatchPanel target={SOURCE_TARGET} />)
    expect(await screen.findByText('Lecture seule : vous n’avez pas le droit de modifier la surveillance.')).toBeInTheDocument()
    expect(screen.getByText('À mettre à jour (2 commits)')).toBeInTheDocument()
    expect(
      screen.getByText('Échec de la vérification : branche introuvable (supprimée ou renommée).'),
    ).toBeInTheDocument()
    expect(screen.getByLabelText('Surveiller la branche')).toBeDisabled()
    expect(screen.getByLabelText('Intervalle de vérification (minutes)')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Vérifier maintenant' })).not.toBeInTheDocument()
  })

  it('un intervalle sous le minimum est refusé, avec le minimum affiché', async () => {
    const calls = stubFetch((method) =>
      method === 'PUT'
        ? { status: 400, body: { error: 'watch_interval_too_short', error_args: { minimum: 15 } } }
        : { body: { ...WATCH, outdated: false, behind_by: 0 } },
    )
    const user = userEvent.setup()
    wrap(<WatchPanel target={SOURCE_TARGET} />)
    const interval = await screen.findByLabelText('Intervalle de vérification (minutes)')
    expect(screen.getByText('Au moins 15 minutes ; 240 par défaut (4 heures).')).toBeInTheDocument()
    await user.clear(interval)
    await user.type(interval, '10')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(
      await screen.findByText('L’intervalle de vérification doit être d’au moins 15 minutes.'),
    ).toBeInTheDocument()
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.url).toBe('/api/spaces/s1/branches/b1/sources/app/watch')
    expect(JSON.parse(put.body!)).toEqual({ enabled: true, interval_minutes: 10 })
  })

  it('intervalle « 7.5 » refusé par le contrôle de forme du serveur : message traduit qui nomme le champ (c8d91e9d)', async () => {
    stubFetch((method) =>
      method === 'PUT'
        ? {
            status: 422,
            body: { error: 'invalid_request', error_args: { problems: [{ field: 'interval_minutes', type: 'int_from_float' }] } },
          }
        : { body: { ...WATCH, outdated: false, behind_by: 0 } },
    )
    const user = userEvent.setup()
    wrap(<WatchPanel target={SOURCE_TARGET} />)
    const interval = await screen.findByLabelText('Intervalle de vérification (minutes)')
    await user.clear(interval)
    await user.type(interval, '7.5')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Requête invalide : valeur refusée pour « interval_minutes ».')).toBeInTheDocument()
    expect(screen.queryByText(/Une erreur est survenue/)).not.toBeInTheDocument()
  })

  const GITLAB: BranchWatch = {
    ...WATCH,
    forge: 'gitlab',
    enabled: false,
    needs_feed_token: true,
    feed_token_ready: true,
    connection_label: 'Forge interne',
    status: 'never_checked',
    remote_commit: null,
    outdated: false,
  }

  it('GitLab : le jeton de flux est celui de la connexion de l’espace, le flux n’en choisit aucun (fd8c350e)', async () => {
    const calls = stubFetch((method) => ({ body: method === 'PUT' ? { ...GITLAB, enabled: true } : GITLAB }))
    const user = userEvent.setup()
    wrap(<WatchPanel target={SOURCE_TARGET} />)
    expect(await screen.findByText('Posé sur la connexion « Forge interne ».')).toBeInTheDocument()
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
    await user.click(screen.getByLabelText('Surveiller la branche'))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Surveillance enregistrée.')).toBeInTheDocument()
    const put = calls.find((c) => c.method === 'PUT')!
    expect(JSON.parse(put.body!)).toEqual({ enabled: true, interval_minutes: 240 })
  })

  it('GitLab sans jeton de flux sur la connexion : le dit, et le refus du serveur est traduit (fd8c350e)', async () => {
    stubFetch((method) =>
      method === 'PUT'
        ? { status: 400, body: { error: 'invalid_request', error_args: { fields: ['watch_feed_token_required'] } } }
        : { body: { ...GITLAB, feed_token_ready: false } },
    )
    const user = userEvent.setup()
    wrap(<WatchPanel target={SOURCE_TARGET} />)
    expect(
      await screen.findByText(
        'La connexion « Forge interne » n’a pas de jeton de flux : la surveillance ne peut pas lire GitLab.',
      ),
    ).toBeInTheDocument()
    await user.click(screen.getByLabelText('Surveiller la branche'))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(
      await screen.findByText(
        'La connexion de l’espace n’a pas de jeton de flux GitLab : un administrateur de l’espace doit le poser dans les connexions de l’espace.',
      ),
    ).toBeInTheDocument()
  })

  it('espace : « Vérifier maintenant » et « Mettre à jour depuis la forge », gestes volontaires', async () => {
    const calls = stubFetch((_method, url) => ({
      body: url.endsWith('/update') ? { ...WATCH, outdated: false, behind_by: 0 } : WATCH,
    }))
    const user = userEvent.setup()
    wrap(<WatchPanel target={{ kind: 'space', spaceId: 's1' }} />)
    await user.click(await screen.findByRole('button', { name: 'Vérifier maintenant' }))
    await user.click(screen.getByRole('button', { name: 'Mettre à jour depuis la forge' }))
    expect(await screen.findByText('L’espace est à jour avec sa branche de base.')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.url)).toEqual([
      '/api/spaces/s1/watch/check',
      '/api/spaces/s1/watch/update',
    ])
  })
})

describe('OutdatedWatchesIndicator', () => {
  it('compte les éléments à mettre à jour et y mène', async () => {
    stubFetch(() => ({
      body: {
        count: 2,
        watches: [
          {
            kind: 'source',
            space_id: 's1',
            space_name: 'Modèle',
            source_slug: 'app',
            label: 'API App',
            repository: 'octo/app',
            branch: 'main',
            behind_by: 1,
            last_checked_at: null,
          },
          {
            kind: 'space',
            space_id: 's2',
            space_name: 'Autre',
            source_slug: '',
            label: 'Autre',
            repository: 'octo/autre',
            branch: 'work/principale',
            behind_by: null,
            last_checked_at: null,
          },
        ],
      },
    }))
    const user = userEvent.setup()
    wrap(<OutdatedWatchesIndicator />)
    const button = await screen.findByRole('button', { name: '2 éléments à mettre à jour' })
    expect(button).toHaveTextContent('2')
    await user.click(button)
    expect(screen.getByRole('menuitem', { name: /Source API App · Modèle/ })).toHaveAttribute(
      'href',
      '/sources/app?espace=s1',
    )
    expect(screen.getByRole('menuitem', { name: /Espace Autre \(branche de base\)/ })).toHaveAttribute(
      'href',
      '/spaces/s2',
    )
  })

  it('caché quand rien n’est à mettre à jour', async () => {
    const calls = stubFetch(() => ({ body: { count: 0, watches: [] } }))
    const { container } = wrap(<OutdatedWatchesIndicator />)
    await vi.waitFor(() => expect(calls).toHaveLength(1))
    expect(container).toBeEmptyDOMElement()
  })
})
