import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// Ticket docflow 035c5fe0 : un seul worker, créé au premier diagramme ; le SVG nettoyé
// avant d'entrer dans la page ; un worker bloqué est remplacé. jsdom n'a pas de Worker :
// une doublure répond ce qu'on lui dit.

type Reply = (data: { id: number; request: unknown }) => unknown

const created: FakeWorker[] = []
let reply: Reply = () => undefined
// La durée du rendu de chaque demande, et celle du chargement du moteur au premier rendu.
let duration: (data: { id: number; request: unknown }) => number = () => 0
let loading = 0

// Comme le vrai worker : le moteur se charge au premier rendu, puis les rendus passent un
// par un ; chacun s'annonce quand il commence. Une réponse `undefined` : le rendu bloque.
class FakeWorker {
  onmessage: ((event: { data: unknown }) => void) | null = null
  onerror: ((event: { message: string }) => void) | null = null
  terminated = false
  private busy: Promise<void>
  constructor(
    readonly url: URL,
    readonly options: unknown,
  ) {
    created.push(this)
    this.busy = loading ? new Promise((done) => setTimeout(done, loading)) : Promise.resolve()
  }
  postMessage(data: { id: number; request: unknown }) {
    this.busy = this.busy.then(() => this.run(data))
  }
  private run(data: { id: number; request: unknown }): Promise<void> {
    if (this.terminated) return Promise.resolve()
    this.onmessage?.({ data: { id: data.id, started: true } })
    const outcome = reply(data)
    if (outcome === undefined) return new Promise(() => undefined)
    return new Promise((done) => {
      const answer = () => {
        if (!this.terminated) this.onmessage?.({ data: { id: data.id, outcome } })
        done()
      }
      const ms = duration(data)
      if (ms) setTimeout(answer, ms)
      else queueMicrotask(answer)
    })
  }
  terminate() {
    this.terminated = true
  }
}

beforeEach(() => {
  vi.resetModules()
  created.length = 0
  duration = () => 0
  loading = 0
  vi.stubGlobal('Worker', FakeWorker)
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const REQUEST = { text: '@startuml\nA -> B\n@enduml', origin: 'docs/a.puml', includes: [] }

describe('renderPlantUml', () => {
  it('un seul worker, en module, créé au premier rendu ; le SVG nettoyé', async () => {
    reply = () => ({
      svg: '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><image href="https://example.org/i.png"/><text>A</text></svg>',
      warnings: [],
    })
    const { renderPlantUml } = await import('./render')
    expect(created).toHaveLength(0)
    const outcome = await renderPlantUml(REQUEST)
    await renderPlantUml(REQUEST)
    expect(created).toHaveLength(1)
    expect(created[0].options).toEqual({ type: 'module' })
    expect(created[0].url.pathname).toMatch(/plantuml\.worker\.ts$/)
    expect('svg' in outcome && outcome.svg).not.toMatch(/script|example\.org/)
    expect(outcome.warnings).toEqual([{ code: 'remote_content_removed', line: 0, params: { count: 1 } }])
  })

  it('un worker qui ne répond pas est remplacé, le rendu rend « timeout »', async () => {
    vi.useFakeTimers()
    reply = () => undefined
    const { renderPlantUml } = await import('./render')
    const pending = renderPlantUml(REQUEST)
    await vi.advanceTimersByTimeAsync(30_000)
    expect(await pending).toEqual({ error: { code: 'timeout', line: 0, params: {} }, warnings: [] })
    expect(created[0].terminated).toBe(true)
    reply = () => ({ error: { code: 'unsupported_kind', line: 0, params: {} }, warnings: [] })
    vi.useRealTimers()
    const next = await renderPlantUml(REQUEST)
    expect(created).toHaveLength(2)
    expect('error' in next && next.error.code).toBe('unsupported_kind')
  })

  // Ticket docflow 748ad20a : les 30 secondes mesurent le rendu d'un diagramme, pas
  // le chargement du moteur ni l'attente derrière les rendus précédents.
  const DRAWN = { svg: '<svg xmlns="http://www.w3.org/2000/svg"><text>A</text></svg>', warnings: [] }
  const named = (name: string) => ({ ...REQUEST, origin: `docs/${name}.puml` })
  const nameOf = (data: { request: unknown }) => (data.request as { origin: string }).origin

  it('un rendu qui attend son tour derrière un rendu long n’expire pas', async () => {
    vi.useFakeTimers()
    reply = () => DRAWN
    duration = (data) => (nameOf(data) === 'docs/a.puml' ? 29_000 : 2_000)
    const { renderPlantUml } = await import('./render')
    const first = renderPlantUml(named('a'))
    const second = renderPlantUml(named('b'))
    await vi.advanceTimersByTimeAsync(31_000)
    expect('svg' in (await first)).toBe(true)
    expect('svg' in (await second)).toBe(true)
    expect(created).toHaveLength(1)
    expect(created[0].terminated).toBe(false)
  })

  it('le chargement du moteur ne compte pas dans le délai', async () => {
    vi.useFakeTimers()
    loading = 45_000
    reply = () => DRAWN
    duration = () => 1_000
    const { renderPlantUml } = await import('./render')
    const pending = renderPlantUml(REQUEST)
    await vi.advanceTimersByTimeAsync(46_000)
    expect('svg' in (await pending)).toBe(true)
    expect(created[0].terminated).toBe(false)
  })

  it('un rendu bloqué arrête le worker : les rendus en attente échouent en le disant', async () => {
    vi.useFakeTimers()
    reply = (data) => (nameOf(data) === 'docs/a.puml' ? undefined : DRAWN)
    const { renderPlantUml } = await import('./render')
    const blocked = renderPlantUml(named('a'))
    const queued = renderPlantUml(named('b'))
    await vi.advanceTimersByTimeAsync(30_000)
    expect(await blocked).toEqual({ error: { code: 'timeout', line: 0, params: {} }, warnings: [] })
    expect(await queued).toEqual({
      error: { code: 'engine_failed', line: 0, params: { detail: 'restarted after a timeout' } },
      warnings: [],
    })
    expect(created[0].terminated).toBe(true)
  })

  it('un worker qui ne peut pas charger le moteur : l’erreur est rendue, sans attente', async () => {
    vi.useFakeTimers()
    loading = 60_000
    const { renderPlantUml } = await import('./render')
    const pending = renderPlantUml(REQUEST)
    created[0].onerror?.({ message: 'engine fragment not found' })
    expect(await pending).toEqual({
      error: { code: 'engine_failed', line: 0, params: { detail: 'engine fragment not found' } },
      warnings: [],
    })
  })
})
