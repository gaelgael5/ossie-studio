import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { DomainChangesNotice } from './DomainChangesNotice'
import type { DomainChange } from '../apiClient'

const change = (kind: DomainChange['kind'], name: string, before = '', after = ''): DomainChange => ({
  domain: 'ventes',
  dataset: 'Order',
  kind,
  name,
  before,
  after,
})

describe('DomainChangesNotice (ticket f4cf2f77)', () => {
  it('rien à signaler : rien d’affiché', () => {
    const { container } = render(<DomainChangesNotice changes={[]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('regroupe par domaine et dataset, avec un lien vers le domaine', () => {
    render(
      <MemoryRouter>
        <DomainChangesNotice
          changes={[
            change('field_removed', 'montant'),
            change('relationship_removed', 'Order_client'),
            change('datatype', 'id', 'Integer', 'String'),
          ]}
        />
      </MemoryRouter>,
    )
    const notice = screen.getByRole('status')
    expect(notice).toHaveTextContent('Domaines : 3 changements suivent l’asset')
    expect(notice).toHaveTextContent(
      'ventes · Order : champ « montant » retiré ; relation « Order_client » retirée ; type de « id » : Integer → String',
    )
    expect(screen.getByRole('link', { name: 'ventes' })).toHaveAttribute('href', '/domaines/ventes')
  })
})
