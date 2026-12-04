import { describe, expect, it } from 'vitest'
import { themeGroups } from './groups'
import { themeElementPath, themePath, themeSlugOfPath } from './paths'
import { readView, writeView } from './view'

// Adresses et vue du menu « Thèmes » (ticket eae7f3df) : l'écran propre de chaque élément,
// la vue de l'écran d'un thème dans l'URL, les répertoires par type.

describe('themeElementPath — l’écran propre d’un élément', () => {
  it('chaque type mène à son écran, d’après l’identité de la référence', () => {
    const path = (type: string, id: string) => themeElementPath({ type, id })
    expect(path('carto_objet', 'application/APP-CRM')).toBe('/cartographie/objets/application/APP-CRM')
    expect(path('carto_modele', 'vue-client')).toBe('/cartographie/modeles/vue-client')
    expect(path('sequence', 'SEQ-COMMANDE')).toBe('/cartographie/sequences/SEQ-COMMANDE')
    expect(path('processus', 'PRC-FACTURER')).toBe('/cartographie/processus/PRC-FACTURER')
    expect(path('decision', 'DEC-REMISE')).toBe('/cartographie/decisions/DEC-REMISE')
    expect(path('documentation', 'architecture/guide')).toBe('/documentation?doc=architecture%2Fguide')
  })

  it('une référence d’un type inconnu ne mène nulle part', () => {
    expect(themeElementPath({ type: 'inconnu', id: 'x' })).toBeNull()
  })

  it('l’écran d’un thème et le thème d’un chemin du dépôt', () => {
    expect(themePath('parcours-client')).toBe('/themes/parcours-client')
    expect(themeSlugOfPath('themes/parcours-client/manifest.yaml')).toBe('parcours-client')
    expect(themeSlugOfPath('themes/parcours-client')).toBe('parcours-client')
    expect(themeSlugOfPath('themes/Notes.txt')).toBeNull()
    expect(themeSlugOfPath('documentation/guide.md')).toBeNull()
  })
})

describe('la vue de l’écran d’un thème dans l’URL', () => {
  it('se lit et s’écrit sans toucher aux paramètres des autres', () => {
    const params = new URLSearchParams('retour=abc&q=crm&replie=sequence,carto_objet&doc=notes')
    expect(readView(params)).toEqual({ text: 'crm', closed: ['sequence', 'carto_objet'], doc: 'notes', layout: 'tiles' })
    const next = writeView(params, { text: '', closed: ['processus', 'carto_objet'], doc: '', layout: 'tiles' })
    expect(next.toString()).toBe('retour=abc&replie=carto_objet%2Cprocessus')
    // Les vignettes par défaut : seule la liste s'écrit dans l'URL.
    expect(writeView(new URLSearchParams(), { text: '', closed: [], doc: '', layout: 'list' }).toString()).toBe('affichage=liste')
    expect(readView(new URLSearchParams('affichage=liste')).layout).toBe('list')
    expect(writeView(new URLSearchParams(), readView(new URLSearchParams())).toString()).toBe('')
  })
})

describe('themeGroups — les répertoires par type', () => {
  const element = (type: string, id: string, title: string) => ({ type, id, title, exists: true })
  const theme = {
    elements: [
      element('documentation', 'wiki', 'Wiki'),
      element('carto_objet', 'application/APP-ERP', 'ERP'),
      element('carto_objet', 'application/APP-CRM', 'CRM'),
      { type: 'inconnu', id: 'x', title: '', exists: false },
    ],
    documents: [{ slug: 'notes', title: 'Notes', path: 'themes/t/notes.md', state: null }],
  }

  it('dans l’ordre du format, triés par titre ; les documents locaux avec les documents', () => {
    const groups = themeGroups(theme)
    expect(groups.map((group) => group.type)).toEqual(['carto_objet', 'documentation', 'autre'])
    expect(groups[0].rows.map((row) => row.title)).toEqual(['CRM', 'ERP'])
    expect(groups[1].rows.map((row) => `${row.kind}:${row.title}`)).toEqual(['local:Notes', 'element:Wiki'])
    // Sans titre, l'identité en tient lieu.
    expect(groups[2].rows.map((row) => row.title)).toEqual(['x'])
  })

  it('le filtre lit le titre et l’identité, sans casse ni accents ; un répertoire sans résultat disparaît', () => {
    expect(themeGroups(theme, 'app-erp').map((group) => group.rows.map((row) => row.title))).toEqual([['ERP']])
    expect(themeGroups(theme, 'NOTES').map((group) => group.type)).toEqual(['documentation'])
    expect(themeGroups(theme, 'introuvable')).toEqual([])
  })
})
