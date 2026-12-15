import { describe, expect, it } from 'vitest'
import { sanitizeSvg } from './sanitize'

// Ticket docflow 035c5fe0 : le SVG du moteur est nettoyé avant d'entrer dans la page. Un
// diagramme vient d'un dépôt tiers : il ne doit ni exécuter de code, ni faire partir une
// requête vers l'extérieur à l'affichage.

const TRAPPED = `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" onload="alert(1)">
<style>@import url(https://example.org/piege.css); .a { fill: url(https://example.org/f.svg#g); } .b { fill: url(#local); }</style>
<script>alert(2)</script>
<foreignObject width="10" height="10"><div>piège</div></foreignObject>
<g onclick="alert(3)"><rect width="5" height="5" style="fill: url('https://example.org/x.svg#p')" filter="url(#ombre)"/></g>
<image href="https://example.org/espion.png" width="1" height="1"/>
<image xlink:href="//example.org/espion2.png" width="1" height="1"/>
<image href="data:image/png;base64,iVBORw0KGgo=" width="1" height="1"/>
<use href="https://example.org/sprites.svg#icone"/>
<use href="#local"/>
<a href="javascript:alert(4)"><text>piège</text></a>
<a href="https://example.org/doc"><text>Documentation</text></a>
<text x="1" y="2">Commande</text>
</svg>`

describe('sanitizeSvg', () => {
  const { svg, removed } = sanitizeSvg(TRAPPED)

  it('retire scripts, foreignObject, attributs on… et liens javascript:', () => {
    expect(svg).not.toMatch(/<script/i)
    expect(svg).not.toMatch(/foreignObject/i)
    expect(svg).not.toMatch(/\son\w+=/i)
    expect(svg).not.toContain('javascript:')
  })

  it('retire toute référence extérieure : image, use, url() d’un style, @import', () => {
    expect(svg).not.toContain('example.org/espion')
    expect(svg).not.toContain('sprites.svg')
    expect(svg).not.toContain('piege.css')
    expect(svg).not.toContain('f.svg')
    expect(svg).not.toContain('x.svg')
    // `<use>` est retiré entier par DOMPurify : il n'est pas compté.
    expect(removed).toBe(5)
  })

  it('garde le dessin : textes, références locales, images embarquées, liens de documentation', () => {
    expect(svg).toContain('Commande')
    expect(svg).toContain('url(#local)')
    expect(svg).toContain('url(#ombre)')
    expect(svg).toContain('data:image/png;base64')
    expect(svg).toMatch(/<a [^>]*href="https:\/\/example\.org\/doc"[^>]*target="_blank"/)
    expect(svg).toContain('rel="noopener noreferrer"')
  })

  it('un SVG sans piège n’est pas compté', () => {
    expect(sanitizeSvg('<svg xmlns="http://www.w3.org/2000/svg"><text>A</text></svg>').removed).toBe(0)
  })
})
