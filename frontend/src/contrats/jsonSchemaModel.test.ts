import { describe, expect, it } from 'vitest'
import { ancestorIds, buildSchemaTree, filterSchemaTree, highlightParts, resolvePointer, typeLabel, walk, type SchemaNode } from './jsonSchemaModel'

// Modèle de la lecture facile d'un JSON Schema : arborescence, `$ref` internes suivis,
// `allOf` fusionné, variantes, renvois externes et récursifs arrêtés.

const names = (node: SchemaNode) => node.children.map((c) => c.name || `${c.variant?.kind}:${c.variant?.index}`)
const find = (root: SchemaNode, id: string) => walk(root).find((n) => n.id === id)!

describe('buildSchemaTree', () => {
  it('document qui n’est pas un objet : pas d’arbre', () => {
    expect(buildSchemaTree('texte', 'Schéma')).toBeNull()
    expect(buildSchemaTree([1], 'Schéma')).toBeNull()
  })

  it('racine nommée par son titre, sinon par le nom donné', () => {
    expect(buildSchemaTree({ title: 'Commande' }, 'Schéma')!.name).toBe('Commande')
    expect(buildSchemaTree({ type: 'object' }, 'Schéma')!.name).toBe('Schéma')
  })

  it('suit les `$ref` internes : l’objet décrit dans `$defs` a ses propriétés sous lui', () => {
    const tree = buildSchemaTree(
      {
        type: 'object',
        required: ['livraison'],
        properties: {
          livraison: { $ref: '#/$defs/Adresse', description: 'Où livrer' },
          lignes: { type: 'array', items: { $ref: '#/definitions/Ligne' } },
        },
        $defs: { Adresse: { type: 'object', required: ['ville'], properties: { rue: { type: 'string' }, ville: { type: 'string' } } } },
        definitions: { Ligne: { type: 'object', properties: { sku: { type: 'string' } } } },
      },
      'Schéma',
    )!
    const livraison = find(tree, '/livraison')
    expect(livraison.required).toBe(true)
    expect(typeLabel(livraison)).toBe('Adresse')
    // La description posée à côté du `$ref` prime.
    expect(livraison.schema.description).toBe('Où livrer')
    expect(names(livraison)).toEqual(['rue', 'ville'])
    expect(find(tree, '/livraison/ville').required).toBe(true)
    const lignes = find(tree, '/lignes')
    expect(typeLabel(lignes)).toBe('Ligne[]')
    expect(names(lignes)).toEqual(['sku'])
    expect(find(tree, '/lignes/sku').trail).toEqual(['Schéma', 'lignes', 'sku'])
  })

  it('`$ref` hors du fichier ou introuvable : montré, non suivi', () => {
    const tree = buildSchemaTree(
      { properties: { a: { $ref: 'https://exemple.test/a.json' }, b: { $ref: '#/$defs/Absent' } } },
      'Schéma',
    )!
    expect(find(tree, '/a').refUnresolved).toBe(true)
    expect(find(tree, '/b').refUnresolved).toBe(true)
    expect(find(tree, '/a').children).toEqual([])
  })

  it('schéma récursif : l’arbre s’arrête au renvoi déjà ouvert', () => {
    const tree = buildSchemaTree(
      { $ref: '#/$defs/Personne', $defs: { Personne: { type: 'object', properties: { nom: { type: 'string' }, parent: { $ref: '#/$defs/Personne' } } } } },
      'Schéma',
    )!
    expect(names(tree)).toEqual(['nom', 'parent'])
    const parent = find(tree, '/parent')
    expect(parent.cycle).toBe(true)
    expect(parent.children).toEqual([])
  })

  it('`allOf` fusionné ; `oneOf` en variantes', () => {
    const tree = buildSchemaTree(
      {
        allOf: [{ $ref: '#/$defs/Base' }, { required: ['b'], properties: { b: { type: 'integer', minimum: 1 } } }],
        properties: { paiement: { oneOf: [{ $ref: '#/$defs/Carte' }, { type: 'object', properties: { iban: { type: 'string' } } }] } },
        $defs: { Base: { properties: { a: { type: 'string' } } }, Carte: { title: 'Carte', properties: { numero: { type: 'string' } } } },
      },
      'Schéma',
    )!
    expect(names(tree)).toEqual(['paiement', 'a', 'b'])
    expect(find(tree, '/b').required).toBe(true)
    const paiement = find(tree, '/paiement')
    expect(names(paiement)).toEqual(['oneOf:0', 'oneOf:1'])
    expect(names(paiement.children[0])).toEqual(['numero'])
    expect(names(paiement.children[1])).toEqual(['iban'])
  })

  it('nom de propriété avec une barre : un seul niveau, ancêtres justes', () => {
    const tree = buildSchemaTree({ properties: { 'a/b': { properties: { c: {} } } } }, 'Schéma')!
    const c = walk(tree).find((n) => n.name === 'c')!
    expect(ancestorIds(c.id)).toEqual(['', '/a%2Fb'])
  })

  it('profondeur maximale : la branche s’arrête, marquée tronquée', () => {
    let schema: Record<string, unknown> = { type: 'string' }
    for (let i = 0; i < 20; i += 1) schema = { type: 'object', properties: { n: schema } }
    const deepest = walk(buildSchemaTree(schema, 'Schéma')!).pop()!
    expect(deepest.truncated).toBe(true)
    expect(deepest.trail.length).toBe(13)
  })
})

describe('resolvePointer', () => {
  it('décode ~1, ~0 et les caractères encodés ; refuse ce qui sort du fichier', () => {
    const root = { $defs: { 'a/b': { x: 1 }, 'c~d': { y: 1 }, 'é t': { z: 1 } } }
    expect(resolvePointer(root, '#/$defs/a~1b')).toEqual({ x: 1 })
    expect(resolvePointer(root, '#/$defs/c~0d')).toEqual({ y: 1 })
    expect(resolvePointer(root, '#/$defs/%C3%A9%20t')).toEqual({ z: 1 })
    expect(resolvePointer(root, 'autre.json#/x')).toBeNull()
    expect(resolvePointer(root, '#/$defs/%E0%A4%A')).toBeNull()
  })
})

describe('filterSchemaTree', () => {
  const tree = buildSchemaTree(
    {
      title: 'Commande',
      type: 'object',
      properties: {
        id: { type: 'string', description: 'Identifiant de la commande' },
        client: { type: 'object', properties: { prénom: { type: 'string' }, ville: { type: 'string', title: 'Ville de livraison' } } },
        lignes: { type: 'array', items: { type: 'object', properties: { sku: { type: 'string' } } } },
      },
    },
    'Schéma',
  )!

  it('saisie vide : pas de filtre', () => {
    expect(filterSchemaTree(tree, '   ')).toBeNull()
  })

  it('cherche le nom sans casse ni accents et garde les ancêtres', () => {
    const f = filterSchemaTree(tree, 'PRENOM')!
    expect([...f.matches]).toEqual(['/client/pr%C3%A9nom'])
    expect(f.keep).toEqual(new Set(['', '/client', '/client/pr%C3%A9nom']))
  })

  it('cherche aussi dans le titre, la description et le type', () => {
    expect([...filterSchemaTree(tree, 'livraison')!.matches]).toEqual(['/client/ville'])
    expect([...filterSchemaTree(tree, 'identifiant')!.matches]).toEqual(['/id'])
    expect([...filterSchemaTree(tree, 'object[]')!.matches]).toEqual(['/lignes'])
  })

  it('opérateurs de la liste des contrats, racine jamais comptée', () => {
    expect(filterSchemaTree(tree, 'sku | ville')!.matches.size).toBe(2)
    expect(filterSchemaTree(tree, 'zzz')!.matches.size).toBe(0)
    expect(filterSchemaTree(tree, 'commande')!.matches).toEqual(new Set(['/id']))
  })
})

describe('highlightParts', () => {
  it('marque sans casse ni accents en gardant le texte d’origine', () => {
    expect(highlightParts('Prénom client', ['prenom'])).toEqual([
      { text: 'Prénom', hit: true },
      { text: ' client', hit: false },
    ])
  })
  it('sans mot : texte inchangé', () => {
    expect(highlightParts('abc', [])).toEqual([{ text: 'abc', hit: false }])
  })
})
