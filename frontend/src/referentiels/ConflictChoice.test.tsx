import { describe, expect, it } from 'vitest'
import { valueLabel } from './ConflictChoice'

// Le nom d'une valeur en conflit dans l'avis de l'onglet Valeurs (décision de Gael,
// ticket 24b501cf) : l'onglet lui-même est éprouvé dans `ValuesTab.test.tsx`.

describe('valueLabel — nom court d’une valeur en conflit', () => {
  it('avec une clé : ses champs, dans l’ordre de la clé', () => {
    expect(valueLabel({ mode: 'site', pays: 'BE', libelle: 'x' }, ['pays', 'mode'], ['libelle'])).toBe('BE · site')
  })

  it('sans clé : les deux premières colonnes renseignées', () => {
    expect(valueLabel({ libelle: 'alpha', note: '', rang: 0 }, [], ['libelle', 'rang', 'autre'])).toBe('alpha · 0')
  })

  it('rien à montrer : un tiret plutôt qu’un nom vide', () => {
    expect(valueLabel({ libelle: '' }, [], ['libelle'])).toBe('—')
  })
})
