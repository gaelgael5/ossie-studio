// Nettoyage du SVG produit par le moteur PlantUML (ticket docflow 035c5fe0), avant de
// l'insérer dans la page. Le texte d'un diagramme vient d'un dépôt tiers : il peut porter
// un lien `javascript:`, une image distante, un script… DOMPurify retire scripts,
// `foreignObject`, `<style>` et attributs `on…` ; les crochets ci-dessous retirent en plus
// toute référence à une ressource extérieure (image, `<use>`, `url(…)`, `image-set(…)` ou
// règle `@` d'un attribut, échappements CSS décodés) : l'afficher ferait une requête vers
// l'extérieur.
//
// Une instance propre (`DOMPurify(window)`) : les crochets ne touchent pas celle de Mermaid.

import createDOMPurify from 'dompurify'

const purify = createDOMPurify(window)

// Une référence locale : un fragment du même SVG (`#id`), ou une image embarquée (`data:`).
const LOCAL_REFERENCE = /^\s*(#|data:image\/)/i

/**
 * Le texte CSS tel que le navigateur le lit : commentaires retirés et échappements
 * décodés (`u\\72l(` est `url(`). Un filtre sur le texte brut se contourne par ces
 * écritures (ticket docflow d1ad464f).
 */
export function decodeCss(value: string): string {
  return value
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/\\(?:\r\n|[\n\r\f])/g, '')
    .replace(/\\([0-9a-f]{1,6})[ \t\n\r\f]?/gi, (_, hex: string) => {
      const code = parseInt(hex, 16)
      return code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : '\ufffd'
    })
    .replace(/\\(.)/g, '$1')
    .toLowerCase()
}

// Les écritures CSS qui font charger une ressource : `url(…)` (sauf un fragment du même
// document), `src(…)`, `image(…)`, `image-set(…)` (préfixées ou non), `cross-fade(…)`,
// `element(…)`. Les règles `@` (`@import`…) ne vivent que dans un `<style>`, retiré entier.
const FETCHING_FUNCTION = /(^|[^a-z0-9_-])(-[a-z]+-)?(src|image|image-set|cross-fade|element)\s*\(/
const URL_FUNCTION = /(^|[^a-z0-9_-])url\s*\(\s*(['"]?)\s*([^'")\s]*)/g

function fetchesRemote(value: string): boolean {
  const css = decodeCss(value)
  if (FETCHING_FUNCTION.test(css)) return true
  for (const match of css.matchAll(URL_FUNCTION)) {
    if (!match[3].startsWith('#')) return true
  }
  return false
}

let removed = 0

// Un `<style>` inséré dans la page s'applique à toute la page, pas au seul dessin : il est
// retiré entier (FORBID_TAGS). Le moteur n'en produit pas (styles en attributs, vérifié
// sur tout le corpus) : seul un SVG fabriqué en porte. Il compte comme contenu retiré.
purify.addHook('uponSanitizeElement', (_node, event) => {
  if (event.tagName === 'style') removed += 1
})

purify.addHook('uponSanitizeAttribute', (node, event) => {
  const name = event.attrName.toLowerCase()
  const tag = node.nodeName.toLowerCase()
  if ((name === 'href' || name === 'xlink:href') && tag !== 'a') {
    if (!LOCAL_REFERENCE.test(event.attrValue)) {
      removed += 1
      event.keepAttr = false
    }
    return
  }
  if (name === 'href' || name === 'xlink:href') return
  // Attribut `style` ou de présentation (`fill`, `filter`…) : lu comme du CSS. Une
  // valeur qui chargerait une ressource est retirée entière, après décodage.
  if (fetchesRemote(event.attrValue)) {
    removed += 1
    event.keepAttr = false
  }
})

// Un lien du diagramme s'ouvre à part, sans donner la main sur la page d'Ossie.
purify.addHook('afterSanitizeAttributes', (node) => {
  if (node.nodeName.toLowerCase() === 'a') {
    node.setAttribute('target', '_blank')
    node.setAttribute('rel', 'noopener noreferrer')
  }
})

/** Le SVG nettoyé, et le nombre de références extérieures retirées. */
export function sanitizeSvg(svg: string): { svg: string; removed: number } {
  removed = 0
  const clean = purify.sanitize(svg, {
    USE_PROFILES: { svg: true, svgFilters: true },
    FORBID_TAGS: ['foreignObject', 'script', 'style'],
    ADD_ATTR: ['target'],
  })
  return { svg: clean, removed }
}
