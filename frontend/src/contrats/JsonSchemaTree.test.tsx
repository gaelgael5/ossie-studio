import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { JsonSchemaTree } from './JsonSchemaTree'
import '../i18n'

// Recherche dans l'arbre d'un schéma : branches sans correspondance masquées, parents ouverts.
const DOCUMENT = {
  title: 'Commande',
  type: 'object',
  properties: {
    id: { type: 'string', description: 'Identifiant de la commande' },
    client: { type: 'object', properties: { ville: { type: 'string' }, email: { type: 'string' } } },
    total: { type: 'number' },
  },
}

describe('JsonSchemaTree : recherche', () => {
  it('ouvre les parents des correspondances, masque le reste, compte et surligne', async () => {
    render(<JsonSchemaTree document={DOCUMENT} />)
    const tree = screen.getByRole('tree')
    expect(within(tree).queryByText('ville')).toBeNull()
    await userEvent.type(screen.getByRole('searchbox'), 'VILLE')
    expect(within(tree).getByText('ville')).toBeInTheDocument()
    expect(within(tree).getByText('client')).toBeInTheDocument()
    expect(within(tree).queryByText('email')).toBeNull()
    expect(within(tree).queryByText('total')).toBeNull()
    expect(screen.getByRole('status')).toHaveTextContent('1 résultat')
    expect(tree.querySelector('mark')?.textContent).toBe('ville')
  })

  it('cherche dans la description', async () => {
    render(<JsonSchemaTree document={DOCUMENT} />)
    await userEvent.type(screen.getByRole('searchbox'), 'identifiant')
    expect(within(screen.getByRole('tree')).getByText('id')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('1 résultat')
  })

  it('message quand rien ne correspond, arbre d’origine une fois vidé', async () => {
    render(<JsonSchemaTree document={DOCUMENT} />)
    const box = screen.getByRole('searchbox')
    await userEvent.type(box, 'zzz')
    expect(screen.getByRole('status')).toHaveTextContent('Aucune propriété ne correspond.')
    expect(within(screen.getByRole('tree')).queryByText('total')).toBeNull()
    await userEvent.clear(box)
    expect(screen.queryByRole('status')).toBeNull()
    const tree = screen.getByRole('tree')
    expect(within(tree).getByText('total')).toBeInTheDocument()
    expect(within(tree).queryByText('ville')).toBeNull()
  })
})
