import { describe, expect, it } from 'vitest'
import { createEngine, errorOfImage, guardNetwork, svgTexts, withoutSdlShapes } from './engine'
import { encodePng, installDomShim } from './domShim'

// Ticket docflow 035c5fe0 : les pièces du lecteur qui ne demandent pas le moteur.

describe('garde du réseau du worker', () => {
  it('refuse et note fetch, XMLHttpRequest, WebSocket, EventSource et importScripts', async () => {
    const scope: Record<string, unknown> = {}
    const attempts = guardNetwork(scope)
    await expect((scope.fetch as (u: string) => Promise<unknown>)('https://example.org/a')).rejects.toThrow(/refused/)
    const Xhr = scope.XMLHttpRequest as new () => { open(m: string, u: string): void }
    expect(() => new Xhr().open('GET', 'https://example.org/b')).toThrow(/refused/)
    const Socket = scope.WebSocket as new (u: string) => unknown
    expect(() => new Socket('wss://example.org/c')).toThrow(/refused/)
    const Source = scope.EventSource as new (u: string) => unknown
    expect(() => new Source('https://example.org/d')).toThrow(/refused/)
    expect(() => (scope.importScripts as (u: string) => void)('https://example.org/e.js')).toThrow(/refused/)
    expect(attempts).toEqual([
      'https://example.org/a',
      'https://example.org/b',
      'wss://example.org/c',
      'https://example.org/d',
      'https://example.org/e.js',
    ])
  })
})

describe('image d’erreur du moteur : un message court, jamais l’image', () => {
  it('erreur de syntaxe, avec sa ligne', () => {
    const texts = ['PlantUML version 1.2026.10', '[From string (line 5) ]', '@startuml', 'Syntax Error? (Assumed diagram type: class)']
    expect(errorOfImage(texts)).toEqual({ code: 'syntax', line: 5, params: { detail: '', kind: 'class' } })
  })

  it('include impossible, genre non reconnu, thème absent', () => {
    expect(errorOfImage(['(line 2) cannot include macros.iuml'])).toEqual({
      code: 'include_failed',
      line: 2,
      params: { target: 'macros.iuml' },
    })
    expect(errorOfImage(['Diagram not supported by this release of PlantUML', 'directive @startchronology is not recognized'])).toEqual(
      { code: 'kind_not_recognized', line: 0, params: { directive: '@startchronology' } },
    )
    expect(errorOfImage(['Cannot load theme sobre']).code).toBe('theme_missing')
  })

  it('les textes d’un SVG, entités décodées', () => {
    expect(svgTexts('<svg><text x="1">A &amp; B</text><g><text>C&#160;D</text></g></svg>')).toEqual(['A & B', 'C D'])
  })
})

describe('formes SDL d’une activité', () => {
  it('redessinées en actions simples ; une action sur plusieurs lignes reste', () => {
    const out = withoutSdlShapes(':Recevoir la commande|\nif (payée ?) then\n  :Préparer>\n  :Envoyer <color red>vite</color>\nendif')
    expect(out.count).toBe(2)
    expect(out.text).toBe(':Recevoir la commande;\nif (payée ?) then\n  :Préparer;\n  :Envoyer <color red>vite</color>\nendif')
  })
})

describe('DOM du worker', () => {
  it('construit et sérialise un SVG comme le moteur le fait', () => {
    const scope: Record<string, unknown> = {}
    installDomShim(scope, 'http://localhost/')
    const doc = scope.document as {
      createElementNS(ns: string, name: string): {
        setAttribute(n: string, v: string): void
        setAttributeNS(ns: string, n: string, v: string): void
        appendChild<T>(c: T): T
        textContent: string
        ownerDocument: { createProcessingInstruction(t: string, d: string): unknown }
      }
    }
    const svg = doc.createElementNS('http://www.w3.org/2000/svg', 'svg')
    const text = doc.createElementNS('http://www.w3.org/2000/svg', 'text')
    text.setAttribute('x', '1')
    text.textContent = 'Panier < 3 & "promo"'
    svg.appendChild(text)
    const link = doc.createElementNS('http://www.w3.org/2000/svg', 'a')
    link.setAttributeNS('http://www.w3.org/1999/xlink', 'xlink:href', 'https://example.org/?a=1&b=2')
    svg.appendChild(link)
    svg.appendChild(svg.ownerDocument.createProcessingInstruction('plantuml-src', 'abc'))
    const Serializer = scope.XMLSerializer as new () => { serializeToString(n: unknown): string }
    expect(new Serializer().serializeToString(svg)).toBe(
      '<svg xmlns="http://www.w3.org/2000/svg"><text x="1">Panier &lt; 3 &amp; "promo"</text>' +
        '<a xlink:href="https://example.org/?a=1&amp;b=2"/><?plantuml-src abc?></svg>',
    )
    const Parser = scope.DOMParser as new () => { parseFromString(s: string): { documentElement: { tagName: string } | null } }
    expect(new Parser().parseFromString('<svg viewBox="0 0 1 1"><path d="M0 0"/></svg>').documentElement?.tagName).toBe('svg')
  })

  it('un sprite bitmap devient un PNG lisible', async () => {
    const url = encodePng(2, 1, new Uint8ClampedArray([255, 0, 0, 255, 0, 0, 255, 255]))
    const bytes = Uint8Array.from(atob(url.replace('data:image/png;base64,', '')), (c) => c.charCodeAt(0))
    expect([...bytes.slice(0, 8)]).toEqual([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
    // IHDR : 2 × 1, RVBA 8 bits.
    expect([...bytes.slice(16, 26)]).toEqual([0, 0, 0, 2, 0, 0, 0, 1, 8, 6])
    // IDAT : un flux zlib valide, qui redonne la ligne (filtre 0 puis les pixels).
    const at = 33
    const length = new DataView(bytes.buffer).getUint32(at)
    expect(String.fromCharCode(...bytes.slice(at + 4, at + 8))).toBe('IDAT')
    const body = new Response(bytes.slice(at + 8, at + 8 + length)).body as ReadableStream<Uint8Array>
    const stream = body.pipeThrough(new DecompressionStream('deflate'))
    const pixels = new Uint8Array(await new Response(stream).arrayBuffer())
    expect([...pixels]).toEqual([0, 255, 0, 0, 255, 0, 0, 255, 255])
  })
})

describe('début annoncé d’un rendu', () => {
  // Ticket docflow 748ad20a : la page mesure le délai d'un rendu à partir de cette
  // annonce ; elle vient après le chargement du moteur et après les rendus précédents.
  it('après le chargement du moteur, et chaque rendu à son tour', async () => {
    const events: string[] = []
    let releaseEngine: () => void = () => undefined
    const engineLoaded = new Promise<void>((done) => (releaseEngine = done))
    const fakeEngine = {
      renderToString(lines: string[], ok: (svg: string) => void) {
        events.push(`rendu ${lines.find((l) => l.startsWith('A'))}`)
        ok('<svg xmlns="http://www.w3.org/2000/svg"><text>A</text></svg>')
      },
    }
    const engine = createEngine(
      {},
      {
        viz: async () => ({}),
        engine: async () => {
          await engineLoaded
          events.push('moteur chargé')
          return fakeEngine
        },
        library: async () => undefined,
        support: async () => undefined,
      },
      'http://localhost/',
    )
    const request = (name: string) => ({ text: `@startuml\n${name} -> B\n@enduml`, origin: 'docs/a.puml', includes: [] })
    const first = engine.render(request('A1'), () => events.push('début A1'))
    const second = engine.render(request('A2'), () => events.push('début A2'))
    await Promise.resolve()
    expect(events).toEqual([])
    releaseEngine()
    await Promise.all([first, second])
    expect(events).toEqual(['moteur chargé', 'début A1', 'rendu A1 -> B', 'début A2', 'rendu A2 -> B'])
  })
})
