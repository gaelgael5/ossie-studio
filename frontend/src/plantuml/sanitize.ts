// Nettoyage du SVG produit par le moteur PlantUML (ticket docflow 035c5fe0), avant de
// l'insérer dans la page. Le texte d'un diagramme vient d'un dépôt tiers : il peut porter
// un lien `javascript:`, une image distante, un script… DOMPurify retire scripts,
// `foreignObject` et attributs `on…` ; les crochets ci-dessous retirent en plus toute
// référence à une ressource extérieure (image, `<use>`, `url(…)` d'un style ou d'un
// attribut, `@import`) : l'afficher ferait une requête vers l'extérieur.
//
// Une instance propre (`DOMPurify(window)`) : les crochets ne touchent pas celle de Mermaid.

import createDOMPurify from 'dompurify'

const purify = createDOMPurify(window)

// Une référence locale : un fragment du même SVG (`#id`), ou une image embarquée (`data:`).
const LOCAL_REFERENCE = /^\s*(#|data:image\/)/i
// `url(…)` dont la cible n'est pas un fragment du document.
const REMOTE_URL = /url\(\s*(['"]?)(?!\s*#)[^)]*\1\s*\)/gi
const IMPORT = /@import[^;]*;?/gi

let removed = 0

function withoutRemote(value: string): string {
  return value.replace(IMPORT, () => {
    removed += 1
    return ''
  }).replace(REMOTE_URL, () => {
    removed += 1
    return 'none'
  })
}

purify.addHook('uponSanitizeElement', (node, event) => {
  if (event.tagName === 'style' && node.textContent) node.textContent = withoutRemote(node.textContent)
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
  if (event.attrValue.includes('url(') || event.attrValue.includes('@import')) {
    event.attrValue = withoutRemote(event.attrValue)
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
    FORBID_TAGS: ['foreignObject', 'script'],
    ADD_ATTR: ['target'],
  })
  return { svg: clean, removed }
}
