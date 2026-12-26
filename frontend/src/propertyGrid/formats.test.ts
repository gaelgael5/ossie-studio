import { describe, expect, it } from 'vitest'
import cases from './formats.cases.json'
import { controlOf, parseText } from './controls'
import { createSchemaValidator } from './schemaValidator'

// Ticket D11 : la fiche ne refuse plus une valeur que le serveur accepte, pour `date`,
// `date-time`, `uri` et `email`. Le même tableau est parcouru par le test du serveur
// (`backend/tests/test_referentiels_formats_ecran.py`).

type Case = { format: string; value: string; ecran: boolean; serveur: boolean; ecart?: string }
const CASES = (cases as { cases: Case[] }).cases

function accepted(format: string, value: unknown): boolean {
  const schema = { type: 'object', properties: { p: { type: 'string', format } } }
  return createSchemaValidator().validate(schema, value === undefined ? {} : { p: value })
}

describe('formats de la fiche', () => {
  it.each(CASES.map((c) => [c.format, c.value, c.ecran] as const))('%s %j : accepté = %s', (format, value, expected) => {
    expect(accepted(format, value)).toBe(expected)
  })

  it('même verdict que le serveur, sauf les écarts nommés', () => {
    const differ = CASES.filter((c) => c.ecran !== c.serveur)
    expect(differ.every((c) => typeof c.ecart === 'string' && c.ecart.length > 0)).toBe(true)
    expect(differ.map((c) => c.value)).toEqual(['2026-11-24 10:00:00Z'])
  })

  it('un champ vidé n’est plus une valeur : aucune erreur de format', () => {
    for (const format of ['date', 'date-time', 'uri', 'email']) {
      const schema = { type: 'string', format }
      expect(parseText(schema, '')).toBeUndefined()
      expect(accepted(format, undefined)).toBe(true)
    }
    expect(controlOf({ type: 'string', format: 'date-time' })).toBe('datetime')
  })

  it('un format qu’aucun côté ne connaît n’est pas vérifié', () => {
    expect(accepted('inconnu', 'n’importe quoi')).toBe(true)
  })
})
