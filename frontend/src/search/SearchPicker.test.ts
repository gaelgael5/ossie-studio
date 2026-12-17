import { describe, expect, it } from 'vitest'
import { descriptionExcerpt } from './SearchPicker'

// La description d'un élément proposé (ticket fef44da4) : un aperçu en texte simple.
describe('descriptionExcerpt', () => {
  it('retire la syntaxe Markdown courante et tient sur une ligne', () => {
    expect(descriptionExcerpt('# Titre\n\n- **un** point\n- voir [la fiche](https://example.com)\n> `code`')).toBe(
      'Titre un point voir la fiche code',
    )
  })

  it('garde les soulignés d’un identifiant, retire ceux de l’emphase', () => {
    expect(descriptionExcerpt('Le champ order_id est _obligatoire_.')).toBe('Le champ order_id est obligatoire.')
  })

  it('tronque une longue description ; vide ou absente : rien', () => {
    const long = descriptionExcerpt('mot '.repeat(200), 20)
    expect(long.length).toBeLessThanOrEqual(20)
    expect(long.endsWith('…')).toBe(true)
    expect(descriptionExcerpt(undefined)).toBe('')
    expect(descriptionExcerpt('   ')).toBe('')
  })
})
