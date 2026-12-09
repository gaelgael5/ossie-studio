import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from './i18n'
import { api } from './apiClient'
import type { CollectJobStatus, CollectReport } from './apiClient'
import { ApiRequestError } from './errors'
import { useSourceCollect } from './useSourceCollect'

const REPORT: CollectReport = {
  source_commit: 'abc', added: 3, modified: 0, deleted: 0, unchanged: 0, read: 3, retained: 3,
  duration_ms: 10, errors: [],
} as CollectReport

/** Une réponse que le test décide de rendre (ou de refuser) plus tard. */
function deferred<T>() {
  let resolve: (value: T) => void = () => undefined
  let reject: (error: unknown) => void = () => undefined
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function setup(initial: { spaceId: string; slug: string }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const hook = renderHook((p: { spaceId: string; slug: string }) => useSourceCollect(p.spaceId, 'b1', p.slug), {
    wrapper,
    initialProps: initial,
  })
  return { client, ...hook }
}

beforeAll(async () => {
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.restoreAllMocks())

describe('useSourceCollect : l’état reste à la source collectée (ticket 1efe3364)', () => {
  it('collecte lancée sur a, fiche passée à b avant la réponse : rien de a sur b, le compte rendu va à a', async () => {
    vi.spyOn(api, 'getCollectStatus').mockResolvedValue({ state: 'idle' })
    const post = deferred<CollectReport | CollectJobStatus>()
    vi.spyOn(api, 'collectSource').mockReturnValue(post.promise)
    const { client, result, rerender } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.state).toBe('idle'))
    act(() => result.current.start(false))
    await waitFor(() => expect(result.current.running).toBe(true))
    rerender({ spaceId: 's1', slug: 'b' })
    expect(result.current.running).toBe(false)
    await act(async () => post.resolve(REPORT))
    expect(client.getQueryData(['collect-status', 's1', 'b1', 'b'])).not.toMatchObject({ state: 'done' })
    expect(client.getQueryData(['collect-status', 's1', 'b1', 'a'])).toEqual({ state: 'done', report: REPORT })
    expect(result.current.report).toBeNull()
    // Retour sur a : son compte rendu.
    rerender({ spaceId: 's1', slug: 'a' })
    expect(result.current.report).toEqual(REPORT)
  })

  it('collecte de a en échec : l’erreur ne s’affiche pas sur b, mais sur a au retour', async () => {
    vi.spyOn(api, 'getCollectStatus').mockResolvedValue({ state: 'idle' })
    const post = deferred<CollectReport | CollectJobStatus>()
    vi.spyOn(api, 'collectSource').mockReturnValue(post.promise)
    const { client, result, rerender } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.state).toBe('idle'))
    act(() => result.current.start(false))
    rerender({ spaceId: 's1', slug: 'b' })
    await act(async () => post.reject(new ApiRequestError({ error: 'source_not_found' }, 404)))
    await waitFor(() => expect(client.getMutationCache().getAll()[0]?.state.status).toBe('error'))
    rerender({ spaceId: 's1', slug: 'b' })
    expect(result.current.messages).toEqual([])
    rerender({ spaceId: 's1', slug: 'a' })
    expect(result.current.messages).toHaveLength(1)
  })

  it('changement d’espace avant la réponse : rien de a dans le nouvel espace', async () => {
    vi.spyOn(api, 'getCollectStatus').mockResolvedValue({ state: 'idle' })
    const post = deferred<CollectReport | CollectJobStatus>()
    vi.spyOn(api, 'collectSource').mockReturnValue(post.promise)
    const { client, result, rerender } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.state).toBe('idle'))
    act(() => result.current.start(false))
    rerender({ spaceId: 's2', slug: 'a' })
    expect(result.current.running).toBe(false)
    await act(async () => post.resolve(REPORT))
    expect(client.getQueryData(['collect-status', 's2', 'b1', 'a'])).not.toMatchObject({ state: 'done' })
    expect(client.getQueryData(['collect-status', 's1', 'b1', 'a'])).toEqual({ state: 'done', report: REPORT })
  })
})

// Ticket 16619dd5 : le serveur garde une heure l'état de la dernière collecte, avancement
// compris ; pendant les 20 s où le POST attend, la fiche montrait celui de la précédente.
describe('useSourceCollect : pendant l’attente du POST, rien de la collecte précédente (ticket 16619dd5)', () => {
  const OLD_PROGRESS = { step: 'end', done: ['fetch', 'parse', 'write'], scanned: 9, total: 9, processed: 9 }

  it('après une collecte réussie : ni ses étapes cochées, ni son heure, ni son compte rendu', async () => {
    // Même réponse à chaque interrogation : le serveur n'a pas encore créé la nouvelle tâche.
    const getStatus = vi.spyOn(api, 'getCollectStatus').mockResolvedValue({
      state: 'done', started_at: '2026-12-09T10:00:00Z', report: REPORT, progress: OLD_PROGRESS,
    } as CollectJobStatus)
    vi.spyOn(api, 'collectSource').mockReturnValue(deferred<CollectReport>().promise)
    const { result } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.state).toBe('done'))
    act(() => result.current.start(false))
    await waitFor(() => expect(result.current.running).toBe(true))
    expect(result.current.progress).toBeNull()
    expect(result.current.startedAt).toBeNull()
    expect(result.current.report).toBeNull()
    // L'état est interrogé pendant l'attente, et l'ancienne tâche relue reste ignorée.
    await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2), { timeout: 4000 })
    expect(result.current.progress).toBeNull()
  })

  it('après une collecte en échec : son message et ses étapes disparaissent dès le clic', async () => {
    vi.spyOn(api, 'getCollectStatus').mockResolvedValue({
      state: 'failed', started_at: '2026-12-09T10:00:00Z', progress: OLD_PROGRESS,
      error: { error: 'source_not_found', error_args: {}, status: 404 },
    } as CollectJobStatus)
    vi.spyOn(api, 'collectSource').mockReturnValue(deferred<CollectReport>().promise)
    const { result } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.messages).toHaveLength(1))
    act(() => result.current.start(false))
    await waitFor(() => expect(result.current.messages).toEqual([]))
    expect(result.current.progress).toBeNull()
    expect(result.current.state).not.toBe('failed')
  })

  it('sans collecte antérieure : l’avancement de la nouvelle tâche paraît sans attendre le POST', async () => {
    const NEW_PROGRESS = { step: 'parse', done: ['fetch'], scanned: 2, total: 9, processed: 1 }
    vi.spyOn(api, 'getCollectStatus')
      .mockResolvedValueOnce({ state: 'idle' })
      .mockResolvedValue({ state: 'running', started_at: '2026-12-09T11:00:00Z', progress: NEW_PROGRESS } as CollectJobStatus)
    vi.spyOn(api, 'collectSource').mockReturnValue(deferred<CollectReport>().promise)
    const { result } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.state).toBe('idle'))
    act(() => result.current.start(false))
    await waitFor(() => expect(result.current.progress).toEqual(NEW_PROGRESS), { timeout: 4000 })
    expect(result.current.startedAt).toBe('2026-12-09T11:00:00Z')
  })

  it('tâche déjà en cours au clic : son avancement reste affiché', async () => {
    const RUNNING = { step: 'parse', done: ['fetch'], scanned: 4, total: 9, processed: 2 }
    vi.spyOn(api, 'getCollectStatus').mockResolvedValue({
      state: 'running', started_at: '2026-12-09T11:00:00Z', progress: RUNNING,
    } as CollectJobStatus)
    vi.spyOn(api, 'collectSource').mockReturnValue(deferred<CollectReport>().promise)
    const { result } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.progress).toEqual(RUNNING))
    act(() => result.current.start(false))
    // Laisser TanStack publier l'état « en attente » de la mutation avant de lire.
    await act(() => new Promise((r) => setTimeout(r, 20)))
    expect(result.current.progress).toEqual(RUNNING)
    expect(result.current.startedAt).toBe('2026-12-09T11:00:00Z')
  })

  it('collecte courte sans collecte antérieure : le compte rendu de la réponse directe s’affiche', async () => {
    vi.spyOn(api, 'getCollectStatus').mockResolvedValue({ state: 'idle' })
    const post = deferred<CollectReport | CollectJobStatus>()
    vi.spyOn(api, 'collectSource').mockReturnValue(post.promise)
    const { result } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.state).toBe('idle'))
    act(() => result.current.start(false))
    await act(async () => post.resolve(REPORT))
    await waitFor(() => expect(result.current.report).toEqual(REPORT))
    expect(result.current.running).toBe(false)
  })
})

// Ticket 817c3baa : les lectures de l'explorateur raw sont fraîches 30 s ; la fin d'une
// collecte, qui change précisément la couche raw, doit les rendre périmées.
describe('useSourceCollect : la fin de collecte périme l’explorateur raw (ticket 817c3baa)', () => {
  const RAW_KEYS = [
    ['rawSources', 's1', 'b1'],
    ['rawTree', 's1', 'b1', 'a'],
    ['rawFolder', 's1', 'b1', 'a', ''],
    ['rawSearch', 's1', 'b1', 'x'],
    ['rawObject', 's1', 'b1', 'a', 'merged', 'f.json'],
    ['rawCollectChanges', 's1', 'b1', 'a', 'f.json'],
    ['review', 's1', 'b1', 'a'],
  ]
  function seedRaw(client: QueryClient) {
    for (const key of RAW_KEYS) client.setQueryData(key, { seeded: true })
  }
  const invalidated = (client: QueryClient) =>
    RAW_KEYS.filter((key) => client.getQueryState(key)?.isInvalidated).map((key) => key[0])

  it('réponse directe (collecte courte) : toutes les lectures raw sont périmées', async () => {
    vi.spyOn(api, 'getCollectStatus').mockResolvedValue({ state: 'idle' })
    const post = deferred<CollectReport | CollectJobStatus>()
    vi.spyOn(api, 'collectSource').mockReturnValue(post.promise)
    const { client, result } = setup({ spaceId: 's1', slug: 'a' })
    seedRaw(client)
    await waitFor(() => expect(result.current.state).toBe('idle'))
    act(() => result.current.start(false))
    await act(async () => post.resolve(REPORT))
    await waitFor(() => expect(invalidated(client)).toEqual(RAW_KEYS.map((k) => k[0])))
  })

  it('tâche longue suivie par interrogation : périmées au passage à « done »', async () => {
    vi.spyOn(api, 'getCollectStatus')
      .mockResolvedValueOnce({ state: 'running', started_at: '2026-12-09T11:00:00Z' } as CollectJobStatus)
      .mockResolvedValue({ state: 'done', started_at: '2026-12-09T11:00:00Z', report: REPORT } as CollectJobStatus)
    const { client, result } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.state).toBe('running'))
    seedRaw(client)
    await waitFor(() => expect(result.current.state).toBe('done'), { timeout: 4000 })
    await waitFor(() => expect(invalidated(client)).toEqual(RAW_KEYS.map((k) => k[0])))
  })

  it('collecte en échec : l’explorateur garde ses lectures', async () => {
    vi.spyOn(api, 'getCollectStatus')
      .mockResolvedValueOnce({ state: 'running', started_at: '2026-12-09T11:00:00Z' } as CollectJobStatus)
      .mockResolvedValue({
        state: 'failed', started_at: '2026-12-09T11:00:00Z',
        error: { error: 'source_not_found', error_args: {}, status: 404 },
      } as CollectJobStatus)
    const { client, result } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.state).toBe('running'))
    seedRaw(client)
    await waitFor(() => expect(result.current.state).toBe('failed'), { timeout: 4000 })
    expect(invalidated(client)).toEqual([])
  })
})

// Décision de Gael (ticket 3abe7ca7) : « Arrêter la collecte ».
describe('useSourceCollect : arrêter la collecte', () => {
  const RUNNING = { state: 'running', started_at: '2026-12-09T11:00:00Z' } as CollectJobStatus

  it('arrête la tâche de la source : l’état « arrêtée » vient de la réponse, sans message d’erreur', async () => {
    vi.spyOn(api, 'getCollectStatus').mockResolvedValue(RUNNING)
    const stop = vi
      .spyOn(api, 'stopCollect')
      .mockResolvedValue({ state: 'stopped', started_at: RUNNING.started_at, error: null } as CollectJobStatus)
    const { result } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.running).toBe(true))
    act(() => result.current.stop())
    await waitFor(() => expect(result.current.state).toBe('stopped'))
    expect(stop).toHaveBeenCalledWith('s1', 'b1', 'a')
    expect(result.current.running).toBe(false)
    expect(result.current.messages).toEqual([])
    expect(result.current.report).toBeNull()
  })

  it('arrêt refusé (inscription commencée) : le refus est dit, la collecte reste en cours', async () => {
    vi.spyOn(api, 'getCollectStatus').mockResolvedValue(RUNNING)
    vi.spyOn(api, 'stopCollect').mockRejectedValue(
      new ApiRequestError({ error: 'collect_stop_too_late' }, 409),
    )
    const { result } = setup({ spaceId: 's1', slug: 'a' })
    await waitFor(() => expect(result.current.running).toBe(true))
    act(() => result.current.stop())
    await waitFor(() => expect(result.current.messages).toHaveLength(1))
    expect(result.current.messages[0]).toContain('ne peut plus être arrêtée')
    expect(result.current.running).toBe(true)
  })
})
