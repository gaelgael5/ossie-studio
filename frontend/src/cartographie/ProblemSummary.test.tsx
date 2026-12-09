import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { groupProblems, ProblemSummary } from './ProblemSummary'

// Bug af5b30cf : 59 objets en refus donnaient 59 lignes identiques.
const TYPE = 'cartographie/types/sous-processus.schema.yaml'
const many = Array.from({ length: 59 }, (_, i) => ({
  path: `cartographie/objets/sous-processus/${i + 1}-1.yaml`,
  code: 'property_required',
  field: 'process',
}))

describe('ProblemSummary (bug af5b30cf)', () => {
  it('regroupe par propriété et par cause, garde l’ordre des objets', () => {
    const groups = groupProblems([...many, { path: many[0].path, code: 'property_invalid', field: 'niveau', detail: 'x' }, { path: TYPE, code: 'property_name_invalid', field: 'Process' }], TYPE)
    expect(groups.map((g) => [g.field, g.code, g.objects.length])).toEqual([
      ['process', 'property_required', 59],
      ['niveau', 'property_invalid', 1],
      ['Process', 'property_name_invalid', 0],
    ])
    expect(groups[0].objects.slice(0, 2)).toEqual(['1-1', '2-1'])
  })

  it('une ligne : nombre, 5 exemples, le reste replié', () => {
    render(<ProblemSummary problems={many} typePath={TYPE} />)
    const items = screen.getAllByRole('listitem')
    expect(items).toHaveLength(1)
    expect(items[0]).toHaveTextContent('process · propriété requise absente — 59 objets : 1-1, 2-1, 3-1, 4-1, 5-1')
    expect(screen.getByText('et 54 autres')).toBeInTheDocument()
  })
})

// Décision de Gael (ticket fdcd642c, question 2) : ces deux problèmes s'affichaient en code brut.
describe('ProblemSummary : fichiers illisibles (ticket fdcd642c)', () => {
  it('libelle un fichier d’objet et un fichier de type illisibles, jamais le code brut', () => {
    render(
      <ProblemSummary
        problems={[
          { path: 'cartographie/objets/application/app-1.yaml', code: 'object_unreadable', field: '' },
          { path: 'cartographie/types/application.schema.yaml', code: 'type_unreadable', field: '' },
        ]}
      />,
    )
    const [object, type] = screen.getAllByRole('listitem').map((li) => li.textContent ?? '')
    expect(object).toMatch(/^Fichier d’objet illisible/)
    expect(type).toMatch(/^Fichier de type illisible/)
    expect(`${object} ${type}`).not.toMatch(/object_unreadable|type_unreadable/)
  })
})
