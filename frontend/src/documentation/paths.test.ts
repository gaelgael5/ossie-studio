import { describe, expect, it } from 'vitest'
import { documentIdOfFile, documentationDocPath, documentationFilePage } from './paths'

describe('adresses de la Documentation', () => {
  it('retrouve le document d’un fichier, quelle que soit sa nature', () => {
    expect(documentIdOfFile('documentation/guide.md')).toBe('guide')
    expect(documentIdOfFile('documentation/a/b/guide.extend.yaml')).toBe('a/b/guide')
    expect(documentIdOfFile('documentation/a/wiki.link.yaml')).toBe('a/wiki')
  })

  it('ignore ce qui n’est pas un document', () => {
    expect(documentIdOfFile('documentation/a/repertoire.yaml')).toBeNull()
    expect(documentIdOfFile('documentation/README.md')).toBeNull()
    expect(documentIdOfFile('contrats/a/documents/guide.md')).toBeNull()
  })

  it('mène à l’écran ouvert sur le document', () => {
    expect(documentationDocPath('a/guide')).toBe('/documentation?doc=a%2Fguide')
    expect(documentationFilePage('documentation/a/guide.md')).toBe('/documentation?doc=a%2Fguide')
    expect(documentationFilePage('definitions/x.yaml')).toBeNull()
  })
})
