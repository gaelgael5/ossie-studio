import { describe, expect, it } from 'vitest'
import { decodeCss, sanitizeSvg } from './sanitize'

// Ticket docflow 035c5fe0 : le SVG du moteur est nettoyé avant d'entrer dans la page. Un
// diagramme vient d'un dépôt tiers : il ne doit ni exécuter de code, ni faire partir une
// requête vers l'extérieur à l'affichage.

const TRAPPED = `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" onload="alert(1)">
<style>@import url(https://example.org/piege.css); .a { fill: url(https://example.org/f.svg#g); } .b { fill: url(#local); }</style>
<script>alert(2)</script>
<foreignObject width="10" height="10"><div>piège</div></foreignObject>
<g onclick="alert(3)"><rect width="5" height="5" style="fill: url('https://example.org/x.svg#p')" filter="url(#ombre)"/></g>
<rect width="5" height="5" fill="url(#local)"/>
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
    // `<use>` est retiré entier par DOMPurify : il n'est pas compté. Le `<style>` compte
    // pour un, l'attribut style pour un, les deux images pour deux.
    expect(removed).toBe(4)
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

// Ticket docflow d1ad464f : le filtre lisait le CSS brut, sans décoder ses échappements ;
// et le `<style>` d'un SVG inséré dans la page s'applique à toute la page.
describe('sanitizeSvg : écritures CSS détournées', () => {
  const wrap = (body: string): string => `<svg xmlns="http://www.w3.org/2000/svg">${body}<text>Dessin</text></svg>`

  it.each([
    ['échappement de url()', String.raw`<rect style="fill: u\72l(https://example.org/a.png)"/>`],
    ['échappement avec espace final', String.raw`<rect style="fill: \75 rl(https://example.org/a.png)"/>`],
    ['commentaire dans la valeur', `<rect style="fill: /* x */ url(https://example.org/a.png)"/>`],
    ['image-set() sans url()', `<rect style="background: image-set('https://example.org/a.png' 1x)"/>`],
    ['image-set() préfixé et échappé', String.raw`<rect style="background: -webkit-\69mage-set('https://example.org/a.png' 1x)"/>`],
    ['attribut de présentation', String.raw`<rect fill="u\72l(https://example.org/a.png)"/>`],
  ])('%s : la référence est retirée', (_label, body) => {
    const { svg, removed } = sanitizeSvg(wrap(body))
    expect(svg).not.toContain('example.org')
    expect(removed).toBe(1)
    expect(svg).toContain('Dessin')
  })

  it.each([
    ['url() échappé', String.raw`<style>.a { fill: u\72l(https://example.org/a.png) }</style>`],
    ['@import échappé', String.raw`<style>@\69mport "https://example.org/a.css";</style>`],
    ['image-set()', `<style>.a { background: image-set('https://example.org/a.png' 1x) }</style>`],
  ])('<style> avec %s : retiré entier', (_label, body) => {
    const { svg, removed } = sanitizeSvg(wrap(body))
    expect(svg).not.toContain('example.org')
    expect(svg).not.toMatch(/<style/i)
    expect(removed).toBe(1)
  })

  it('un <style> du SVG ne change pas le style du reste de la page', () => {
    const page = document.createElement('p')
    page.textContent = 'Écran'
    document.body.appendChild(page)
    const host = document.createElement('div')
    host.innerHTML = sanitizeSvg(wrap('<style>p { display: none } body { background: red }</style>')).svg
    document.body.appendChild(host)
    try {
      expect(document.querySelectorAll('style')).toHaveLength(0)
      expect(getComputedStyle(page).display).not.toBe('none')
    } finally {
      host.remove()
      page.remove()
    }
  })

  it('garde les références locales et les styles sans ressource', () => {
    const { svg, removed } = sanitizeSvg(
      wrap('<rect style="fill:#FFFFFF;stroke:#181818;stroke-width:0.5;" filter="url( \'#ombre\' )"/><rect fill="url(#g)"/>'),
    )
    expect(removed).toBe(0)
    expect(svg).toContain('stroke:#181818')
    expect(svg).toContain('url(#g)')
    expect(svg).toContain("#ombre")
  })
})

describe('decodeCss', () => {
  it('décode les échappements et retire les commentaires', () => {
    expect(decodeCss(String.raw`u\72l(x) \75 rl(y) /* c */@\69mport \"`)).toBe('url(x) url(y) @import "')
  })
})
