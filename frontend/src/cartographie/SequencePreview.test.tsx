import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SequencePreview, previewColumns } from './SequencePreview'

// La vignette d'une séquence : icônes des participants (feature 23c300db) et écart entre
// participants (feature 150a1bcb). Exemples inventés (boutique en ligne).

const DRAWN = (shape: string) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">${shape}</svg>`
const participants = [
  { id: 'client', label: 'Client', type: 'actor' as const, icon: 'personne' },
  { id: 'boutique', label: 'Boutique', type: 'participant' as const },
]

describe('vignette d’une séquence', () => {
  it('un participant avec une icône la montre à la place de sa boîte, son nom dessous', () => {
    const { container } = render(
      <SequencePreview
        preview={{ participants, messages: [], more: false, icons: { personne: DRAWN('<circle cx="12" cy="8" r="4" fill="currentColor"/>') } }}
      />,
    )
    const icon = container.querySelector('.carto-seq-preview-icon svg')
    expect(icon?.getAttribute('width')).toBe('12')
    expect(icon?.querySelector('circle')?.getAttribute('fill')).toBe('currentColor')
    // Le client n'a plus son bonhomme, la boutique garde sa boîte.
    expect(container.querySelectorAll('.carto-seq-preview-actor')).toHaveLength(0)
    expect(container.querySelectorAll('.carto-seq-preview-box')).toHaveLength(1)
  })

  it('une icône hors du catalogue de l’aperçu : le dessin ordinaire', () => {
    const { container } = render(<SequencePreview preview={{ participants, messages: [], more: false, icons: {} }} />)
    expect(container.querySelector('.carto-seq-preview-icon')).toBeNull()
    expect(container.querySelectorAll('.carto-seq-preview-actor')).toHaveLength(1)
  })

  it('le script d’un SVG ne passe pas dans la page', () => {
    const svg = DRAWN('<script>alert(1)</script><circle cx="12" cy="8" r="4"/>')
    const { container } = render(<SequencePreview preview={{ participants, messages: [], more: false, icons: { personne: svg } }} />)
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('.carto-seq-preview-icon circle')).not.toBeNull()
  })

  it('l’écart suit le réglage : à 0 les boîtes se touchent, à 200 elles s’écartent', () => {
    const labels = ['Client', 'Boutique', 'Stock']
    const space = (gap: number) => {
      const [a, b] = previewColumns(labels, 300, gap)
      return b.x - b.w / 2 - (a.x + a.w / 2)
    }
    expect(space(0)).toBeCloseTo(0)
    expect(space(200)).toBeGreaterThan(space(42))
    // Toujours dans la vignette, centré.
    const columns = previewColumns(labels, 300, 400)
    expect(columns[0].x - columns[0].w / 2).toBeGreaterThanOrEqual(8 - 1e-9)
    expect(columns[2].x + columns[2].w / 2).toBeLessThanOrEqual(292 + 1e-9)
  })
})
