import { afterEach, describe, expect, it, vi } from 'vitest'
import { modelExportLoader, standaloneSvg } from './svgExport'

// Le composant hors écran du SVG d'Ossie (repli quand le composant n'annonce pas `svg`) : une
// doublure qui garde ce qu'elle reçoit (ticket 1b3f33e3 : le style du trait par type).
const archimate = { steps: [] as string[], styles: [] as unknown[] }
vi.mock('./urbanArchimate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./urbanArchimate')>()),
  ARCHIMATE_TAG: 'x-archimate-svg',
  loadUrbanArchimate: async () => {
    if (customElements.get('x-archimate-svg')) return
    customElements.define(
      'x-archimate-svg',
      class extends HTMLElement {
        readOnly = false
        noUntranslatedMark = false
        setRelationStyles(styles: unknown) {
          archimate.steps.push('styles')
          archimate.styles.push(styles)
        }
        loadModel() {
          archimate.steps.push('load')
          return Promise.resolve({ warnings: [] })
        }
        setCurrentVue() {
          return Promise.resolve()
        }
        get editor() {
          const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
          const layer = document.createElementNS('http://www.w3.org/2000/svg', 'g') as SVGGElement
          svg.append(layer)
          document.body.append(svg)
          Object.assign(layer, { getBBox: () => ({ x: 0, y: 0, width: 100, height: 40 }) })
          return { getDiagram: () => ({ get: () => ({ getActiveLayer: () => layer }) }) }
        }
      },
    )
  },
}))

// Ticket aa46a2bf : le SVG du dessin d'une vue, fichier autonome lisible hors d'Ossie.

const NS = 'http://www.w3.org/2000/svg'
const MARKER = 'opened-end-#4f626e-abc'

function drawing() {
  const svg = document.createElementNS(NS, 'svg')
  svg.innerHTML =
    `<defs><marker id="${MARKER}"><path d="M 1 5 L 11 10"/></marker></defs>` +
    '<g class="layer-root">' +
    '<g class="djs-group"><g class="djs-element djs-shape" data-element-id="n-1"><g class="djs-visual">' +
    '<rect width="140" height="60" style="fill: rgb(255, 255, 255);"/><text class="djs-label"><tspan>Écrit la commande &amp; co</tspan></text>' +
    '</g><rect class="djs-hit djs-hit-all" width="140" height="60"/></g></g>' +
    '<g class="djs-group"><g class="djs-element djs-connection" data-element-id="c-1"><g class="djs-visual">' +
    `<path d="M0,0L10,10" style="marker-end: url(&quot;#${MARKER}&quot;);"/>` +
    '</g><path class="djs-hit djs-hit-stroke" d="M0,0L10,10"/></g></g>' +
    '</g>'
  document.body.append(svg)
  return { layer: svg.querySelector('g.layer-root') as SVGGElement, defs: svg.querySelector('defs') }
}

describe('standaloneSvg', () => {
  it('rend un XML valide, un élément par nœud, sans les zones de clic, marqueurs renommés', () => {
    const { layer, defs } = drawing()
    const text = standaloneSvg(layer, defs, { x: 40, y: 20, width: 740, height: 220 })
    expect(text.startsWith('<?xml version="1.0" encoding="UTF-8"?>')).toBe(true)
    const parsed = new DOMParser().parseFromString(text, 'image/svg+xml')
    expect(parsed.getElementsByTagName('parsererror')).toHaveLength(0)
    const root = parsed.documentElement
    expect(root.getAttribute('viewBox')).toBe('20 0 780 260')
    expect(root.getAttribute('version')).toBe('1.1')
    expect(parsed.querySelectorAll('.djs-shape')).toHaveLength(1)
    expect(parsed.querySelectorAll('.djs-hit')).toHaveLength(0)
    expect(text).toContain('Écrit la commande &amp; co')
    // `#` refusé dans un id XML : renommé, et la référence suit.
    expect(parsed.querySelector('marker')?.getAttribute('id')).toBe('opened-end-_4f626e-abc')
    expect(text).toContain('#opened-end-_4f626e-abc')
    expect(text).not.toContain(MARKER)
  })

  it('garde le cartouche « Légende » et les pastilles, dessinés dans la couche active (ticket 87a8eec1)', () => {
    // urban-archimate 0.17.0 dessine le cartouche dans la couche active (classe `ua-legende`)
    // et les pastilles dans le bloc de l'élément : ni l'un ni l'autre n'est une zone de clic.
    const { layer, defs } = drawing()
    layer.insertAdjacentHTML(
      'beforeend',
      '<g class="ua-legende"><rect width="120" height="40"/><circle r="5" fill="#2e7d32"/><text>Groupe applicatif</text></g>',
    )
    layer.querySelector('.djs-visual')?.insertAdjacentHTML('beforeend', '<circle class="ua-pastille" r="4" fill="#2e7d32"/>')
    const parsed = new DOMParser().parseFromString(standaloneSvg(layer, defs, { x: 0, y: 0, width: 900, height: 300 }), 'image/svg+xml')
    expect(parsed.querySelector('.ua-legende')?.textContent).toBe('Groupe applicatif')
    expect(parsed.querySelectorAll('.djs-shape circle')).toHaveLength(1)
  })
})

// Ticket 1b3f33e3 : le SVG d'Ossie d'une vue (repli du standard d'export) dessine les relations
// avec le style de leur type, donné au composant avant le chargement.
describe('SVG d’un modèle par Ossie : style du trait des relations par type', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    archimate.steps.length = 0
    archimate.styles.length = 0
  })

  it('lit la table dans la liste des types et la donne avant le chargement', async () => {
    vi.stubGlobal('requestAnimationFrame', (run: FrameRequestCallback) => setTimeout(() => run(0), 0))
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string) => {
        let body: unknown = {}
        if (path.endsWith('/modeles/librairie/hydrate')) body = { id: 'MOD-LIB', vues: [{ id: 'V1', nom: 'Ventes' }] }
        else if (path.endsWith('/cartographie/types'))
          body = {
            readonly: false,
            types: [
              { slug: 'application', title: 'Application', archimate: 'ApplicationComponent', style: null },
              { slug: 'flux', title: 'Flux', archimate: 'Flow', style: { motif: 'plein', epaisseur: 3 } },
            ],
          }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
      }),
    )
    const made = await modelExportLoader('s1', 'b1', 'librairie')({
      format: 'svg',
      genre: 'view',
      version: '1.1',
      view: 'V1',
      by: 'ossie',
      options: {},
    })
    expect(made.filename).toBe('librairie.svg')
    expect(archimate.styles).toEqual([{ flux: { motif: 'plein', epaisseur: 3 } }])
    expect(archimate.steps).toEqual(['styles', 'load'])
  })
})
