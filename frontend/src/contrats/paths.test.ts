import { describe, expect, it } from 'vitest'
import { contratFilePage } from './paths'

describe('contratFilePage', () => {
  it('le fichier des métadonnées des colonnes ouvre son contrat (ticket f48544d8)', () => {
    // La page Publier range les erreurs des références sur ce fichier : sa ligne doit mener au
    // contrat, où l'on retire ou change la référence.
    expect(contratFilePage('contrats/librairie.ctr-livres.metadonnees.yaml')).toBe('/contrats/CTR-LIVRES')
  })
})
