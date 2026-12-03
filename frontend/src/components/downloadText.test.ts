import { afterEach, describe, expect, it, vi } from 'vitest'
import { baseName, downloadText } from './downloadText'

// Télécharger un contrat ou un document déjà chargé dans la page.

afterEach(() => vi.restoreAllMocks())

describe('downloadText', () => {
  it('construit un fichier au nom donné avec le texte, puis libère l’adresse', async () => {
    const blobs: Blob[] = []
    URL.createObjectURL = vi.fn((blob: Blob) => {
      blobs.push(blob)
      return 'blob:x'
    })
    URL.revokeObjectURL = vi.fn()
    const clicked: string[] = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(this.download)
    })
    downloadText('openapi.yaml', 'openapi: 3.0.0\n')
    expect(clicked).toEqual(['openapi.yaml'])
    expect(await blobs[0]?.text()).toBe('openapi: 3.0.0\n')
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:x')
  })

  it('le nom d’un fichier à partir de son chemin dans le dépôt', () => {
    expect(baseName('docs/specs/openapi_v2.yaml')).toBe('openapi_v2.yaml')
    expect(baseName('schema.graphql')).toBe('schema.graphql')
  })
})
