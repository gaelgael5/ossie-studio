import { describe, expect, it } from 'vitest'
import propertyNameCases from '../propertyNameCases.json'
import { PROPERTY_NAME, applySettings, propertySchemaOf, settingsOf, technicalName, technicalNames } from './propertySettings'

// Réglages d'une propriété dans l'Inspecteur d'un type (ticket 053d7451).
const CATS = { categories: [{ slug: 'planning', label: 'Planning' }], properties: { debut: 'planning' } }

describe('réglages d’une propriété', () => {
  it('se lisent dans le schéma : définition, contraintes, contrôle déduit, réglages non gérés', () => {
    expect(settingsOf('debut', { type: 'string', format: 'date', examples: ['2026-01-01'] }, true, 'planning')).toEqual({
      name: 'debut',
      type: 'string',
      required: true,
      format: 'date',
      display: 'text',
      category: 'planning',
      'x-indexed': false,
      control: 'date',
      'extra:examples': ['2026-01-01'],
    })
    expect(settingsOf('liste', { type: 'array', items: { type: 'string', enum: ['a', 'b'] } }, false, undefined)).toMatchObject({
      itemType: 'string',
      itemEnum: ['a', 'b'],
      control: 'chips',
    })
    expect(settingsOf('adresse', { type: 'object', properties: { ville: { type: 'string' } } }, false, undefined).properties).toBe(1)
  })

  it('un changement de type retire les contraintes sans objet, garde les réglages non gérés', () => {
    const current = { type: 'string', maxLength: 10, enum: ['a'], default: 'a', description: 'D', 'x-note': 1 }
    expect(propertySchemaOf(current, { type: 'integer', description: 'D' })).toEqual({ type: 'integer', description: 'D', 'x-note': 1 })
    expect(propertySchemaOf({ type: 'integer', minimum: 1, default: 2 }, { type: 'number', minimum: 1, default: 2 })).toEqual({
      type: 'number',
      minimum: 1,
      default: 2,
    })
    expect(propertySchemaOf({ type: 'string' }, { type: 'array', itemType: 'string', itemEnum: ['x'] })).toEqual({
      type: 'array',
      items: { type: 'string', enum: ['x'] },
    })
  })

  it('un réglage vidé est retiré ; les autres gardent leur place', () => {
    expect(Object.keys(propertySchemaOf({ type: 'integer', minimum: 1, maximum: 5 }, { type: 'integer', maximum: 9 }))).toEqual(['type', 'maximum'])
  })

  it('renommer garde la place, le caractère requis et la catégorie ; la catégorie ne touche pas au schéma', () => {
    const model = {
      type: 'object',
      required: ['niveau', 'debut'],
      properties: { niveau: { type: 'integer' }, debut: { type: 'string' }, fin: { type: 'string' } },
    }
    const out = applySettings(model, CATS, 'debut', { name: 'debut_x', type: 'string', required: true, category: 'planning' })
    expect(out.name).toBe('debut_x')
    expect(Object.keys(out.model.properties!)).toEqual(['niveau', 'debut_x', 'fin'])
    expect(out.model.required).toEqual(['niveau', 'debut_x'])
    expect(out.cats.properties).toEqual({ debut_x: 'planning' })
    const moved = applySettings(model, CATS, 'fin', { name: 'fin', type: 'string', required: false, category: 'planning' })
    expect(moved.model).toEqual(model)
    expect(moved.cats.properties).toEqual({ debut: 'planning', fin: 'planning' })
  })

  it('« Indexée » : cochée d’office sur plusieurs lignes, écrite seulement pour s’en écarter', () => {
    expect(settingsOf('notice', { type: 'string', 'x-multiline': true }, false, undefined)['x-indexed']).toBe(true)
    expect(settingsOf('rayon', { type: 'string' }, false, undefined)['x-indexed']).toBe(false)
    expect(settingsOf('actif', { type: 'boolean' }, false, undefined)).not.toHaveProperty('x-indexed')
    // Cochée sur une propriété d'une ligne : écrite.
    expect(propertySchemaOf({ type: 'string' }, { type: 'string', 'x-indexed': true })).toEqual({ type: 'string', 'x-indexed': true })
    // Décochée sur une propriété multiligne : écrite à faux.
    expect(propertySchemaOf({ type: 'string', 'x-multiline': true }, { type: 'string', 'x-multiline': true, 'x-indexed': false })).toEqual({
      type: 'string',
      'x-multiline': true,
      'x-indexed': false,
    })
    // Laissée telle quelle, elle suit « Plusieurs lignes » : rien n'est écrit.
    expect(propertySchemaOf({ type: 'string' }, { type: 'string', 'x-multiline': true, 'x-indexed': false })).toEqual({
      type: 'string',
      'x-multiline': true,
    })
    // Revenue à la règle : le mot-clé part.
    expect(propertySchemaOf({ type: 'string', 'x-indexed': true }, { type: 'string', 'x-multiline': true, 'x-indexed': true })).toEqual({
      type: 'string',
      'x-multiline': true,
    })
    // Un booléen n'a pas de texte à chercher.
    expect(propertySchemaOf({ type: 'string', 'x-indexed': true }, { type: 'boolean' })).toEqual({ type: 'boolean' })
  })

  it('ne plus être requise retire la liste vide', () => {
    const model = { type: 'object', required: ['debut'], properties: { debut: { type: 'string' } } }
    expect(applySettings(model, CATS, 'debut', { name: 'debut', type: 'string', required: false }).model.required).toBeUndefined()
  })
})

describe('technicalNames (bug 95ff4e41)', () => {
  it('« Process » devient `process`, le nom saisi passe en libellé, `required` suit', () => {
    const model = {
      type: 'object',
      properties: { nom: { type: 'string' }, Process: { type: 'string' }, 'Date de début': { type: 'string', title: 'Début' } },
      required: ['Process'],
    }
    const next = technicalNames(model)
    expect(Object.keys(next.properties as object)).toEqual(['nom', 'process', 'date_de_debut'])
    expect((next.properties as Record<string, Record<string, unknown>>).process).toEqual({ type: 'string', title: 'Process' })
    expect((next.properties as Record<string, Record<string, unknown>>).date_de_debut.title).toBe('Début')
    expect((next.properties as Record<string, Record<string, unknown>>).nom).toEqual({ type: 'string' })
    expect(next.required).toEqual(['process'])
  })

  it('laisse le nom tel quel si la forme technique est vide ou déjà prise', () => {
    const model = { properties: { process: { type: 'string' }, Process: { type: 'string' }, '9 9': { type: 'string' } } }
    expect(Object.keys(technicalNames(model).properties as object)).toEqual(['process', 'Process', '9 9'])
  })

  it('un modèle déjà conforme est rendu tel quel', () => {
    const model = { properties: { nom: { type: 'string' } } }
    expect(technicalNames(model)).toBe(model)
  })

  it('« Main d’œuvre » devient `main_d_oeuvre` ; un nom déjà technique ne bouge pas (bug e5f34151)', () => {
    const model = { properties: { main_d_uvre: { type: 'string' }, 'Main d’œuvre': { type: 'string' } } }
    const next = technicalNames(model)
    expect(Object.keys(next.properties as object)).toEqual(['main_d_uvre', 'main_d_oeuvre'])
    expect((next.properties as Record<string, Record<string, unknown>>).main_d_oeuvre.title).toBe('Main d’œuvre')
  })
})

// Bug e5f34151 (Gael, 06/12/2026) : les caractères suivent la règle unique des slugs ;
// le format reste celui d'un nom de propriété (tirets bas, commence par une lettre).
describe('technicalName (bug e5f34151)', () => {
  it('écrit œ, æ et ß en toutes lettres', () => {
    expect(technicalName('Cœur de métier')).toBe('coeur_de_metier')
    expect(technicalName('Ex æquo')).toBe('ex_aequo')
    expect(technicalName('Straße')).toBe('strasse')
  })

  it('sépare sur l’apostrophe, droite ou typographique', () => {
    expect(technicalName("Main d'œuvre")).toBe('main_d_oeuvre')
    expect(technicalName('Main d’œuvre')).toBe('main_d_oeuvre')
  })

  it('décompose comme un slug : « ² » → « 2 », « ﬁ » → « fi »', () => {
    expect(technicalName('n² total')).toBe('n2_total')
    expect(technicalName('ﬁche')).toBe('fiche')
  })

  it('reste vide pour un nom vide ou sans caractère exploitable', () => {
    expect(technicalName('')).toBe('')
    expect(technicalName('’’')).toBe('')
    expect(technicalName('???')).toBe('')
    expect(technicalName('123')).toBe('')
  })

  it('garde son format : tirets bas, première lettre, aucune coupe', () => {
    expect(technicalName('Date de début')).toBe('date_de_debut')
    expect(technicalName('date_de_debut')).toBe('date_de_debut')
    expect(technicalName('2e étage -')).toBe('e_etage')
    expect(technicalName('a'.repeat(200))).toBe('a'.repeat(200))
  })
})

// Le serveur nomme de la même façon la propriété ajoutée depuis une colonne d'import
// (`property_name`, `backend/src/ossie_studio/imports/columns.py`). La liste des cas est
// partagée : `backend/tests/test_import_property_names.py` la lit aussi.
describe('technicalName et le nom de propriété du serveur (bug e5f34151)', () => {
  it.each(propertyNameCases.sameName as [string, string][])('« %s » donne « %s », comme côté serveur', (label, name) => {
    expect(technicalName(label)).toBe(name)
    expect(name).toMatch(new RegExp(PROPERTY_NAME))
  })

  // Chaque côté garde son format quand le nom est vide ou ne commence pas par une
  // lettre : `colonne` ou le préfixe `c_` côté serveur ; ici un nom vide, ou sans ses
  // premiers chiffres.
  it.each(propertyNameCases.formatDiffers as [string, string, string][])(
    '« %s » : « %s » côté serveur, « %s » ici',
    (label, server, screen) => {
      expect(technicalName(label)).toBe(screen)
      expect(screen).not.toBe(server)
    },
  )
})
