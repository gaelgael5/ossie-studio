import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// Ticket docflow 035c5fe0 : un seul worker, créé au premier diagramme ; le SVG nettoyé
// avant d'entrer dans la page ; un worker bloqué est remplacé. jsdom n'a pas de Worker :
// une doublure répond ce qu'on lui dit.

type Reply = (data: { id: number; request: unknown }) => unknown

const created: FakeWorker[] = []
let reply: Reply = () => undefined

class FakeWorker {
  onmessage: ((event: { data: unknown }) => void) | null = null
  onerror: ((event: { message: string }) => void) | null = null
  terminated = false
  constructor(
    readonly url: URL,
    readonly options: unknown,
  ) {
    created.push(this)
  }
  postMessage(data: { id: number; request: unknown }) {
    const outcome = reply(data)
    if (outcome !== undefined) queueMicrotask(() => this.onmessage?.({ data: { id: data.id, outcome } }))
  }
  terminate() {
    this.terminated = true
  }
}

beforeEach(() => {
  vi.resetModules()
  created.length = 0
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
})
