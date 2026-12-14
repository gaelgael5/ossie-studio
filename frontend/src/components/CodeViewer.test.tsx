import { describe, expect, it } from 'vitest'
import { codeLanguageOf } from './CodeViewer'

describe('codeLanguageOf : la coloration suit le type du fichier (Gael, 13/12/2026)', () => {
  it('GraphQL, XML (WSDL, XSD), diagrammes en texte simple, le reste en YAML', () => {
    expect(codeLanguageOf('raw/contrats/commandes/contrat.full.graphql')).toBe('graphql')
    expect(codeLanguageOf('schema.GraphQLS')).toBe('graphql')
    expect(codeLanguageOf('raw/contrats/articles/contrat.full.wsdl')).toBe('xml')
    expect(codeLanguageOf('types.xsd')).toBe('xml')
    expect(codeLanguageOf('raw/diagrams/doc.md/1.puml')).toBe('plaintext')
    expect(codeLanguageOf('raw/diagrams/doc.md/2.mmd')).toBe('plaintext')
    // JSON (Avro, introspection GraphQL) : la coloration YAML le lit, sans travailleur.
    expect(codeLanguageOf('contrat.full.avro.avsc')).toBe('yaml')
    expect(codeLanguageOf('contrat.full.graphql.json')).toBe('yaml')
    expect(codeLanguageOf('contrat.full.yaml')).toBe('yaml')
  })
})
