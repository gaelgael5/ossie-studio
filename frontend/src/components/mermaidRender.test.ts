import DOMPurify from 'dompurify'
import { describe, expect, it, vi } from 'vitest'

// Mermaid ne se dessine pas dans jsdom (mesures de texte) : le module est remplacé par un
// rendu qui nettoie son libellé comme Mermaid le fait (DOMPurify, instance par défaut) et
// pose une forme image.
vi.mock('mermaid', () => ({
  default: {
    initialize: () => undefined,
    render: async () => {
      const label = DOMPurify.sanitize('<img src="https://example.org/m.png" alt="schéma">')
      return {
        svg: `<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div>${label}</div></foreignObject><image href="http://192.0.2.9/forme.png" x="0" y="0" height="20"/></svg>`,
      }
    },
  },
}))

import { renderMermaid } from './mermaidRender'

describe('renderMermaid : médias distants (ticket 06cf8e16)', () => {
  it('une image d’un libellé ou d’une forme devient un lien', async () => {
    const svg = await renderMermaid('graph TD; A-->B')
    const doc = new DOMParser().parseFromString(svg, 'text/html')
    expect(doc.querySelector('img, image')).toBeNull()
    expect([...doc.querySelectorAll('a')].map((a) => a.getAttribute('href'))).toEqual([
      'https://example.org/m.png',
      'http://192.0.2.9/forme.png',
    ])
  })
})
