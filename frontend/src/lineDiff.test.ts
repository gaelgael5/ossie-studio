import { describe, expect, it } from 'vitest'
import { lineDiff } from './lineDiff'

describe('lineDiff', () => {
  it('garde les lignes communes et marque ajouts et retraits', () => {
    expect(lineDiff('a\nb\nc\n', 'a\nx\nc\n')).toEqual([
      { kind: 'same', text: 'a' },
      { kind: 'del', text: 'b' },
      { kind: 'add', text: 'x' },
      { kind: 'same', text: 'c' },
    ])
  })

  it('un fichier créé ou supprimé : tout ajouté ou tout retiré', () => {
    expect(lineDiff(null, 'a\nb')).toEqual([
      { kind: 'add', text: 'a' },
      { kind: 'add', text: 'b' },
    ])
    expect(lineDiff('a', null)).toEqual([{ kind: 'del', text: 'a' }])
  })
})
