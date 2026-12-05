import { describe, expect, it } from 'vitest'
import { standaloneSvg } from './svgExport'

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
})
