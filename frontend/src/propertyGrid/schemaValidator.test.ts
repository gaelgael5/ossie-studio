import { createAjv } from '@jsonforms/core'
import { afterEach, describe, expect, it } from 'vitest'

import { createSchemaValidator, type SchemaError } from './schemaValidator'

// Ticket 5085ef67 : la politique de contenu de l'écran interdit d'évaluer du code
// (`script-src` sans 'unsafe-eval'). Ce banc rend `Function` inutilisable, comme le
// navigateur sous cette politique : AJV y échoue, le validateur de l'écran passe.
const realFunction = globalThis.Function
function forbidEval() {
  globalThis.Function = function blocked() {
    throw new EvalError('unsafe-eval interdit')
  } as unknown as FunctionConstructor
}
afterEach(() => {
  globalThis.Function = realFunction
})

const BOOK = {
  type: 'object',
  properties: {
    titre: { type: 'string', minLength: 3 },
    prix: { type: 'number', minimum: 0 },
    genre: { type: 'string', enum: ['roman', 'essai'] },
    parution: { type: 'string', format: 'date' },
    'nom complet': { type: 'string', maxLength: 2 },
    auteurs: { type: 'array', items: { $ref: '#/$defs/auteur' } },
    couleur: { type: 'string', format: 'color' },
  },
  required: ['titre', 'isbn'],
  $defs: { auteur: { type: 'object', properties: { nom: { type: 'string' } }, required: ['nom'] } },
}

/** Ce que la fiche et JSON Forms lisent d'une erreur. */
function shape(errors: SchemaError[] | null | undefined) {
  return (errors ?? [])
    .map((e) => [e.instancePath, e.keyword, JSON.stringify(e.params.missingProperty ?? e.params.additionalProperty ?? e.params.limit ?? null)].join(' '))
    .sort()
}

describe('validateur de schéma sans code évalué', () => {
  it("AJV évalue du code : sous la politique de contenu, il échoue", () => {
    const ajv = createAjv({ allErrors: true })
    forbidEval()
    expect(() => ajv.compile({ type: 'object', properties: { a: { type: 'number' } } })).toThrow()
  })

  it('valide sans jamais construire de fonction', () => {
    const validator = createSchemaValidator()
    validator.addFormat('color', true)
    forbidEval()
    const validate = validator.compile(BOOK)
    expect(validate({ titre: 'Dune', isbn: 'x' })).toBe(true)
    expect(validate({ titre: 'a', prix: -1 })).toBe(false)
    expect(validate.errors?.length).toBeGreaterThan(0)
  })

  it('rend les mêmes erreurs qu’AJV (chemin, mot-clé, paramètre)', () => {
    const data = {
      titre: 'a',
      prix: -1,
      genre: 'poésie',
      parution: '2026-13-45',
      'nom complet': 'abc',
      auteurs: [{ nom: 'Herbert' }, {}],
      couleur: '#zzz',
      vide: undefined,
    }
    const ajv = createAjv({ allErrors: true })
    ajv.addFormat('color', true)
    const reference = ajv.compile(BOOK)
    reference(data)
    const validator = createSchemaValidator()
    validator.addFormat('color', true)
    const validate = validator.compile(BOOK)
    expect(validate(data)).toBe(false)
    expect(shape(validate.errors)).toEqual(shape(reference.errors as unknown as SchemaError[]))
    expect(shape(validate.errors)).toEqual([
      ' required "isbn"',
      '/auteurs/1 required "nom"',
      '/genre enum null',
      '/nom complet maxLength 2',
      '/parution format null',
      '/prix minimum 0',
      '/titre minLength 3',
    ])
  })

  it('donne le schéma parent de chaque erreur, à travers un $ref', () => {
    const validate = createSchemaValidator().compile(BOOK)
    validate({ titre: 'Dune', isbn: 'x', auteurs: [{ nom: 3 }] })
    const [error] = validate.errors ?? []
    expect(error.instancePath).toBe('/auteurs/0/nom')
    expect(error.keyword).toBe('type')
    expect(error.parentSchema).toBe(BOOK.$defs.auteur.properties.nom)
  })

  it('une propriété en trop est refusée une fois, comme chez AJV', () => {
    const schema = { type: 'object', properties: { a: { type: 'string' } }, additionalProperties: false }
    const validate = createSchemaValidator().compile(schema)
    expect(validate({ a: 'x', b: 1 })).toBe(false)
    expect(validate.errors?.map((e) => [e.instancePath, e.keyword, e.params.additionalProperty])).toEqual([['', 'additionalProperties', 'b']])
  })

  it('valide ponctuellement (validate) et accepte une donnée absente', () => {
    const validator = createSchemaValidator()
    expect(validator.validate({ type: 'number' }, 'a')).toBe(false)
    expect(validator.errors?.[0].keyword).toBe('type')
    expect(validator.validate({ type: 'number' }, 2)).toBe(true)
    expect(validator.errors).toBeNull()
    expect(validator.compile({ type: 'object' })(undefined)).toBe(true)
  })

  it('refuse d’accepter tel quel un format qu’il vérifie déjà', () => {
    expect(() => createSchemaValidator().addFormat('date', true)).toThrow()
  })

  it('ne modifie pas le schéma reçu (pas de clé ajoutée visible)', () => {
    const schema = { type: 'object', properties: { a: { $ref: '#/$defs/x' } }, $defs: { x: { type: 'string' } } }
    const before = JSON.stringify(schema)
    createSchemaValidator().compile(schema)({ a: 1 })
    expect(JSON.stringify(schema)).toBe(before)
    expect(Object.keys(schema.properties.a)).toEqual(['$ref'])
  })
})
