import { describe, expect, it } from 'vitest'
import { referencedName } from './urbanDmn'

// Ticket cfd71bdf : le nom d'un objet référencé par une décision se cherche par son type et
// sa clé ; la clé seule ne sert qu'en repli, quand elle ne désigne qu'un objet (règle du
// serveur pour retrouver un objet).
const CRM_APP = { cle: 'CRM', nom: 'CRM', type: 'application' }
const CRM_FICHE = { cle: 'CRM', nom: 'Fiche client CRM', type: 'objet-metier' }
const CLIENT = { cle: 'OBJ-CLIENT', nom: 'Client final', type: 'document-metier' }

describe('referencedName', () => {
  it('même clé dans deux types : le nom de l’objet de ce type (critère 1)', () => {
    expect(referencedName([CRM_APP, CRM_FICHE], { cle: 'CRM', type: 'objet-metier' })).toBe('Fiche client CRM')
    expect(referencedName([CRM_APP, CRM_FICHE], { cle: 'CRM', type: 'application' })).toBe('CRM')
  })

  it('type absent ou inconnu, clé présente dans un seul type : repli sur la clé seule (critère 2)', () => {
    expect(referencedName([CRM_FICHE, CLIENT], { cle: 'CRM' })).toBe('Fiche client CRM')
    expect(referencedName([CRM_FICHE, CLIENT], { cle: 'CRM', type: 'autre-espace' })).toBe('Fiche client CRM')
  })

  it('type absent ou inconnu, clé présente dans deux types : aucun nom imposé (critère 2)', () => {
    expect(referencedName([CRM_APP, CRM_FICHE], { cle: 'CRM' })).toBeUndefined()
    expect(referencedName([CRM_APP, CRM_FICHE], { cle: 'CRM', type: 'autre-espace' })).toBeUndefined()
  })

  it('objet absent de la liste : aucun nom', () => {
    expect(referencedName([CLIENT], { cle: 'CRM', type: 'application' })).toBeUndefined()
  })
})
