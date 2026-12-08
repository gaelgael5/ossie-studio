import { describe, expect, it } from 'vitest'
import { pastedName } from './ContractPaste'

describe('pastedName', () => {
  it('nomme le contenu collé d’après sa forme', () => {
    expect(pastedName('  {"openapi": "3.0.0"}')).toBe('contrat.json')
    expect(pastedName('openapi: 3.0.0\ninfo: {}')).toBe('contrat.yaml')
    expect(pastedName('<?xml version="1.0"?><definitions/>')).toBe('contrat.wsdl')
    expect(pastedName('type Query {\n  clients: [Client]\n}')).toBe('contrat.graphql')
    expect(pastedName('info:\n  title: x')).toBe('contrat.yaml')
  })
})
