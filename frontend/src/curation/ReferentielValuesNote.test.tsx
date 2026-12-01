import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ReferentielValuesNote } from './ReferentielValuesNote'

const check = (missing: string[], unused: string[]) => ({
  referentiel: 'statuts',
  property: 'code',
  declared: ['NOUVELLE', 'LIVREE', ...missing],
  missing,
  unused,
})

describe('ReferentielValuesNote (ticket 4cbb5f50)', () => {
  it('écart dans les deux sens : absentes en avertissement, jamais utilisées en information', () => {
    render(<ReferentielValuesNote check={check(['EXPEDIEE'], ['ANNULEE', 'PERDUE'])} />)
    expect(screen.getByText('1 valeur déclarée absente du référentiel : EXPEDIEE')).toHaveClass('text-warn')
    expect(screen.getByText('2 valeurs du référentiel jamais utilisées : ANNULEE, PERDUE')).toHaveClass('muted')
  })

  it('tout est conforme', () => {
    render(<ReferentielValuesNote check={check([], [])} />)
    expect(screen.getByText('Les 2 valeurs déclarées existent dans le référentiel.')).toBeInTheDocument()
  })
})
