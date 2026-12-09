import { describe, expect, it } from 'vitest'
import { neighbours } from './RawExclusive'

// Ticket 81530fc2 : « précédent / suivant » suit la liste affichée, source comprise.
describe('neighbours', () => {
  const LIST = [
    { source: 'app', file: 'order.schema.yaml' },
    { source: 'crm', file: 'order.schema.yaml' },
    { source: 'crm', file: 'client.schema.yaml' },
  ]

  it('deux sources avec un fichier du même nom : chacun a ses propres voisins', () => {
    expect(neighbours(LIST, 'app', 'order.schema.yaml')).toEqual({ prev: null, next: LIST[1] })
    expect(neighbours(LIST, 'crm', 'order.schema.yaml')).toEqual({ prev: LIST[0], next: LIST[2] })
  })

  it('dernier : pas de suivant ; objet absent de la liste : ni l’un ni l’autre', () => {
    expect(neighbours(LIST, 'crm', 'client.schema.yaml')).toEqual({ prev: LIST[1], next: null })
    expect(neighbours(LIST, 'app', 'client.schema.yaml')).toEqual({ prev: null, next: null })
  })
})
