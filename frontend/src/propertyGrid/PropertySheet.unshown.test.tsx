import { render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { PropertySheet } from './PropertySheet'
import { sectionsOf, sheetUiSchema } from './uischema'

// Ticket D11, défaut A : une erreur sur une propriété que la fiche ne rend pas (masquée
// dans les grilles, cachée par sa condition) ne bloque plus « Enregistrer » sans rien
// dire : la fiche la nomme en tête, avec son message.

function lastErrors(onErrors: ReturnType<typeof vi.fn>): string[] {
  return [...(onErrors.mock.calls.at(-1)![0] as Set<string>)]
}

describe('PropertySheet : erreurs des propriétés non affichées', () => {
  it('une propriété masquée en erreur est nommée en tête de fiche', async () => {
    const schema = {
      type: 'object',
      properties: {
        libelle: { type: 'string' },
        synchronise_le: { type: 'string', format: 'date-time', 'x-masquee': true },
        controle_le: { type: 'string', format: 'date', 'x-masquee': true },
      },
    }
    const data = { libelle: 'Caisse', synchronise_le: '2026-11-24T10:00:00', controle_le: '2026-13-45' }
    const uischema = sheetUiSchema(sectionsOf(schema, null, null, 'Sans catégorie'))
    const onErrors = vi.fn()
    render(
      <PropertySheet schema={schema} uischema={uischema} data={data} saved={data} readOnly={false} label="fiche" onChange={() => undefined} onErrors={onErrors} />,
    )
    await waitFor(() => expect(onErrors).toHaveBeenCalled())
    // La valeur acceptée par le serveur ne compte plus en erreur (défaut B) ; la date
    // impossible, elle, est nommée.
    expect(lastErrors(onErrors)).toEqual(['controle_le'])
    expect(screen.queryByTestId('pg-row-controle_le')).toBeNull()
    expect(screen.getByTestId('pg-row-libelle')).toBeInTheDocument()
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('controle_le')
    expect(alert).toHaveTextContent('Une propriété non affichée')
    expect(alert).not.toHaveTextContent('synchronise_le')
  })

  it('une propriété cachée par sa condition en erreur est nommée avec son libellé', async () => {
    const schema = { type: 'object', properties: { statut: { type: 'string' }, quantite: { type: 'integer' } } }
    const data = { statut: 'actif', quantite: '12,5' }
    const uischema = sheetUiSchema(sectionsOf(schema, null, null, 'Sans catégorie'), (name) => (name === 'quantite' ? 'Quantité' : name))
    const onErrors = vi.fn()
    render(
      <PropertySheet
        schema={schema}
        uischema={uischema}
        data={data}
        saved={data}
        readOnly={false}
        label="fiche"
        onChange={() => undefined}
        onErrors={onErrors}
        visibility={{ hidden: ['quantite'], errors: {}, unavailable: false }}
      />,
    )
    await waitFor(() => expect(onErrors).toHaveBeenCalled())
    expect(lastErrors(onErrors)).toEqual(['quantite'])
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText('quantite')).toBeInTheDocument()
    expect(alert).toHaveTextContent('Quantité (quantite)')
  })

  it('une propriété affichée en erreur garde son message sous le champ, sans bandeau', async () => {
    const schema = { type: 'object', properties: { quantite: { type: 'integer' } } }
    const data = { quantite: '12,5' }
    const uischema = sheetUiSchema(sectionsOf(schema, null, null, 'Sans catégorie'))
    const onErrors = vi.fn()
    const { container } = render(
      <PropertySheet schema={schema} uischema={uischema} data={data} saved={data} readOnly={false} label="fiche" onChange={() => undefined} onErrors={onErrors} />,
    )
    await waitFor(() => expect(onErrors).toHaveBeenCalled())
    expect(lastErrors(onErrors)).toEqual(['quantite'])
    await waitFor(() => expect(container.querySelector('.pg-error')).not.toBeNull())
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
