import { describe, expect, it } from 'vitest'
import { defaultTargets, looksLikeHeader, parseCells, pastedColumns, type PasteOptions } from './pasteColumns'

// Coller des colonnes depuis un tableur : le découpage du texte copié et ce qui en est
// compris. Exemple abstrait et inventé.

const OPTIONS: PasteOptions = {
  columnTypes: ['texte', 'entier', 'decimal', 'date', 'date-heure', 'booleen'],
  obligations: ['obligatoire', 'facultative', 'vide'],
  existing: ['Identifiant'],
  typeLabels: { decimal: 'Nombre décimal', 'date-heure': 'Date et heure', booleen: 'Booléen' },
}

describe('parseCells', () => {
  it('découpe par tabulations et lignes, sans les lignes vides', () => {
    expect(parseCells('A\tB\r\nC\tD\n\n\t\nE\n')).toEqual([['A', 'B'], ['C', 'D'], ['E']])
  })

  it('une cellule entre guillemets garde ses tabulations, retours et guillemets', () => {
    expect(parseCells('Code\t"Deux lignes\nde texte"\nX\t"Dit ""oui""\tici"')).toEqual([
      ['Code', 'Deux lignes\nde texte'],
      ['X', 'Dit "oui"\tici'],
    ])
  })

  it('un guillemet au milieu d’une cellule reste un caractère', () => {
    expect(parseCells('Pouce 5"\tB')).toEqual([['Pouce 5"', 'B']])
  })
})

describe('en-tête et colonnes collées', () => {
  it('reconnaît un en-tête, accents et casse ignorés', () => {
    const rows = parseCells('Libellé\tNom du champ\tTYPE\tTaille\tObligatoire ?\tAutre\nx\tC1\tTexte\t3\tO\ty')
    expect(looksLikeHeader(rows[0])).toBe(true)
    expect(defaultTargets(rows, true)).toEqual(['description', 'name', 'type', 'length', 'obligation', 'ignore'])
  })

  it('sans en-tête : l’ordre du tableau des colonnes de la fiche', () => {
    const rows = parseCells('C1\ttexte\t3\t\tO\tex\tdesc\tplus')
    expect(looksLikeHeader(rows[0])).toBe(false)
    expect(defaultTargets(rows, false)).toEqual(['name', 'type', 'length', 'format', 'obligation', 'example', 'description', 'ignore'])
  })
})

describe('pastedColumns', () => {
  it('reconnaît les types et obligations courants, et ce que l’écran affiche', () => {
    const rows = parseCells(
      ['C1\tString\t10\tOui', 'C2\tInteger\t\tN', 'C3\tNombre décimal\t\t', 'C4\tdatetime\t\tvide', 'C5\tBooléen\t\tobligatoire'].join('\n'),
    )
    const columns = pastedColumns(rows, false, ['name', 'type', 'length', 'obligation'], OPTIONS)
    expect(columns.map((c) => c.problems)).toEqual([[], [], [], [], []])
    expect(columns.map((c) => [c.column.name, c.column.type, c.column.length, c.column.obligation])).toEqual([
      ['C1', 'texte', 10, 'obligatoire'],
      ['C2', 'entier', null, 'facultative'],
      ['C3', 'decimal', null, 'facultative'],
      ['C4', 'date-heure', null, 'vide'],
      ['C5', 'booleen', null, 'obligatoire'],
    ])
  })

  it('sans colonne de type : du texte ; une colonne ignorée n’est pas lue', () => {
    const [pasted] = pastedColumns([['C1', 'quoi', 'Le code']], false, ['name', 'ignore', 'description'], OPTIONS)
    expect(pasted.column).toMatchObject({ name: 'C1', type: 'texte', obligation: 'facultative', description: 'Le code' })
    expect(pasted.problems).toEqual([])
  })

  it('rien n’est deviné : chaque valeur non reconnue est signalée', () => {
    const rows = parseCells(['\tTexte', 'Identifiant\tTexte', 'C2\tNumérique\t10 car.\tpeut-être', 'C2\tTexte'].join('\n'))
    const columns = pastedColumns(rows, false, ['name', 'type', 'length', 'obligation'], OPTIONS)
    expect(columns.map((c) => c.problems.map((p) => [p.code, p.value]))).toEqual([
      [['name_missing', '']],
      [['name_taken', 'Identifiant']],
      [
        ['type_unknown', 'Numérique'],
        ['length_invalid', '10 car.'],
        ['obligation_unknown', 'peut-être'],
      ],
      [['name_twice', 'C2']],
    ])
  })

  it('une longueur « précision,échelle » donne la longueur et le format, sans rien perdre', () => {
    const rows = parseCells(['Montant\tdecimal\t10,2\t', 'Taux\tdecimal\t5.3\t', 'Prix\tdecimal\t8,2\t0.00'].join('\n'))
    const columns = pastedColumns(rows, false, ['name', 'type', 'length', 'format'], OPTIONS)
    expect(columns.map((c) => [c.column.length, c.column.format, c.formatFromLength, c.problems.map((p) => p.code)])).toEqual([
      [10, '10,2', '10,2', []],
      [5, '5.3', '5.3', []],
      // Un format est déjà donné : la longueur n'est pas lue en silence.
      [null, '0.00', undefined, ['length_invalid']],
    ])
  })

  it('l’en-tête n’est pas une colonne', () => {
    const rows = parseCells('Nom\tType\nC1\tdate')
    expect(pastedColumns(rows, true, ['name', 'type'], OPTIONS).map((c) => c.column.name)).toEqual(['C1'])
  })
})
