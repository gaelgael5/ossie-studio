import { render, screen } from '@testing-library/react'
import { type JsonSchema, SchemaFieldsEditor, fr } from 'jsonjoy-builder'
import { describe, expect, it, vi } from 'vitest'

// L'éditeur visuel de Miles (fichier vendu tel quel, ticket c3e24590) exige React 19.
// Ce test le rend avec la version de React de l'application, sur un modèle à tableau
// d'objets et clé composée.
describe('éditeur visuel JSONJoy de Miles avec React 19 (tickets 829a86a7, c3e24590)', () => {
  it('affiche les propriétés, y compris imbriquées', () => {
    const schema = {
      type: 'object',
      'x-key': ['pays', 'canal'],
      required: ['pays', 'canal'],
      properties: {
        pays: { type: 'string' },
        canal: { type: 'string' },
        paliers: {
          type: 'array',
          items: { type: 'object', properties: { montant_min: { type: 'number' } } },
        },
      },
    } as JsonSchema
    const onChange = vi.fn()
    render(<SchemaFieldsEditor value={schema} onChange={onChange} locale={fr} />)
    expect(screen.getAllByText('pays').length).toBeGreaterThan(0)
    expect(screen.getAllByText('canal').length).toBeGreaterThan(0)
    expect(screen.getAllByText('paliers').length).toBeGreaterThan(0)
  })
})
