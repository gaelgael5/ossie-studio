import { describe, expect, it } from 'vitest'
import type { DocumentationDocument, DocumentationTheme, ThemeElement } from '../apiClient'
import { type TreeNode, buildTree, matchesFilters, nearestDirectory } from './tree'
import {
  countsAsDocument,
  isThemeDirectory,
  isVirtualId,
  leadsNowhere,
  natureOf,
  referencedDocumentId,
  themeElementId,
  themeEntries,
  themeLocalDocumentId,
} from './virtual'

// Répertoires thématiques (ticket 5c0bd047) : ce que l'écran ajoute à l'arborescence pour
// les thèmes — identités, rangement par type, nature d'une ligne, filtres.

const CRM: ThemeElement = {
  type: 'carto_objet',
  id: 'application/APP-CRM',
  title: 'CRM',
  exists: true,
  object_type: 'application',
  object_type_title: 'Application',
  relation: false,
}
const VUE: ThemeElement = { type: 'carto_modele', id: 'vue-client', title: 'Vue client', exists: true }
const REMISE: ThemeElement = { type: 'decision', id: 'DEC-REMISE', title: 'Accorder une remise', exists: true }
const REF_GUIDE: ThemeElement = { type: 'documentation', id: 'architecture/guide', title: 'Guide', exists: true, nature: 'raw_copy' }
const CASSEE: ThemeElement = { type: 'documentation', id: 'architecture/parti', title: '', exists: false }
const CACHEE: ThemeElement = { type: 'carto_objet', id: 'application/APP-SECRETE', title: '', exists: null }
const INCONNUE: ThemeElement = { type: 'inconnu', id: 'x/y', title: '', exists: false }

/** Le vrai document que « Guide » référence, tel que l'arborescence le connaît. */
const GUIDE: DocumentationDocument = {
  id: 'architecture/guide',
  directory: 'architecture',
  slug: 'guide',
  nature: 'raw_copy',
  title: 'Guide',
  path: 'documentation/architecture/guide.md',
  files: ['documentation/architecture/guide.md', 'documentation/architecture/guide.extend.yaml'],
  readonly: true,
  problems: [],
  state: 'modified',
  origin: { source: 'crm', path: 'guide.md', state: 'changed' },
}

const THEME: DocumentationTheme = {
  slug: 'parcours-client',
  label: 'Parcours client',
  // L'ordre du serveur : par type, puis par identité.
  elements: [CRM, CACHEE, VUE, REMISE, REF_GUIDE, CASSEE, INCONNUE],
  documents: [{ slug: 'notes', title: 'Notes de cadrage', path: 'themes/parcours-client/notes.md', state: 'created' }],
}

const TITLES = { root: 'Thèmes', type: (type: string) => `type:${type}` }
const entries = (themes: DocumentationTheme[] = [THEME]) => themeEntries(themes, [GUIDE], TITLES)
const line = (id: string) => entries().documents.find((d) => d.id === id)!
const HOME = '@themes/parcours-client'

function shape(nodes: TreeNode[]): unknown[] {
  return nodes.map((node) => (node.kind === 'directory' ? [node.id, node.count, shape(node.children)] : node.id))
}

describe('répertoires thématiques — ce que l’écran ajoute à l’arborescence (ticket 5c0bd047)', () => {
  it('aucun thème : rien, pas même le répertoire « Thèmes »', () => {
    expect(themeEntries([], [GUIDE], TITLES)).toEqual({ directories: [], documents: [] })
  })

  it('« Thèmes », un répertoire par thème (même vide), un répertoire par type qui a quelque chose', () => {
    const empty = { slug: 'vide', label: '', elements: [], documents: [] }
    const { directories } = entries([THEME, empty])
    expect(directories.map((d) => [d.id, d.parent, d.title, d.virtual, d.theme ?? null, d.order ?? null])).toEqual([
      ['@themes', '', 'Thèmes', 'themes', null, null],
      [HOME, '@themes', 'Parcours client', 'theme', 'parcours-client', null],
      // L'ordre de l'écran du thème, retenu par `order` : pas celui des noms.
      [`${HOME}/carto_objet`, HOME, 'type:carto_objet', 'theme_type', 'parcours-client', 1],
      [`${HOME}/carto_modele`, HOME, 'type:carto_modele', 'theme_type', 'parcours-client', 2],
      [`${HOME}/decision`, HOME, 'type:decision', 'theme_type', 'parcours-client', 3],
      [`${HOME}/documentation`, HOME, 'type:documentation', 'theme_type', 'parcours-client', 4],
      [`${HOME}/autre`, HOME, 'type:autre', 'theme_type', 'parcours-client', 5],
      // Sans label, le slug en tient lieu.
      ['@themes/vide', '@themes', 'vide', 'theme', 'vide', null],
    ])
    expect(directories.every((d) => isVirtualId(d.id) && isThemeDirectory(d))).toBe(true)
    expect(isThemeDirectory({ virtual: 'contract' })).toBe(false)
    expect(isThemeDirectory(null)).toBe(false)
  })

  it('une ligne par élément, dans le répertoire de son type ; son identité se termine par celle de l’élément', () => {
    const { documents } = entries()
    expect(documents.map((d) => [d.id, d.directory, d.title])).toEqual([
      // Une référence sans titre (cassée, non visible) porte son identité.
      [`${HOME}/carto_objet/application/APP-SECRETE`, `${HOME}/carto_objet`, 'application/APP-SECRETE'],
      [`${HOME}/carto_objet/application/APP-CRM`, `${HOME}/carto_objet`, 'CRM'],
      [`${HOME}/carto_modele/vue-client`, `${HOME}/carto_modele`, 'Vue client'],
      [`${HOME}/decision/DEC-REMISE`, `${HOME}/decision`, 'Accorder une remise'],
      [`${HOME}/documentation/architecture/parti`, `${HOME}/documentation`, 'architecture/parti'],
      [`${HOME}/documentation/architecture/guide`, `${HOME}/documentation`, 'Guide'],
      // Le document local au thème, rangé avec les documents ; `@local` le distingue.
      [`${HOME}/documentation/@local/notes`, `${HOME}/documentation`, 'Notes de cadrage'],
      // Un type inconnu : à part, son type devant son identité.
      [`${HOME}/autre/inconnu/x/y`, `${HOME}/autre`, 'x/y'],
    ])
    expect(themeElementId('parcours-client', CRM)).toBe(`${HOME}/carto_objet/application/APP-CRM`)
    expect(themeElementId('parcours-client', INCONNUE)).toBe(`${HOME}/autre/inconnu/x/y`)
    expect(themeLocalDocumentId('parcours-client', 'notes')).toBe(`${HOME}/documentation/@local/notes`)
    expect(documents.every((d) => d.theme?.slug === 'parcours-client' && d.theme.label === 'Parcours client')).toBe(true)
  })

  it('un document référencé reprend ce que l’arborescence sait de l’original ; rien ne s’y écrit', () => {
    const guide = line(`${HOME}/documentation/architecture/guide`)
    expect(guide).toMatchObject({
      slug: 'guide',
      nature: 'raw_copy',
      path: GUIDE.path,
      files: GUIDE.files,
      state: 'modified',
      origin: GUIDE.origin,
      theme: { kind: 'element', element: REF_GUIDE },
    })
    expect(referencedDocumentId(guide)).toBe('architecture/guide')
    // Un document local au thème : son fichier est dans le thème, son état est le sien.
    const notes = line(`${HOME}/documentation/@local/notes`)
    expect(notes).toMatchObject({
      nature: 'local',
      path: 'themes/parcours-client/notes.md',
      readonly: true,
      state: 'created',
      theme: { kind: 'local' },
    })
    expect(referencedDocumentId(notes)).toBeNull()
    // Un élément de la cartographie : aucun fichier de la Documentation derrière lui.
    expect(line(`${HOME}/carto_objet/application/APP-CRM`)).toMatchObject({ path: '', files: [], readonly: true, state: null })
    // Un document que l'arborescence ne connaît pas (encore) : la ligne reste, sans lui.
    const alone = themeEntries([THEME], [], TITLES).documents.find((d) => d.id === guide.id)!
    expect(alone).toMatchObject({ title: 'Guide', nature: 'raw_copy', path: '', files: [] })
  })

  it('la nature d’une ligne : celle d’un document ; un élément de la cartographie ou une référence cassée n’en a pas', () => {
    expect(natureOf(GUIDE)).toBe('raw_copy')
    expect(natureOf(line(`${HOME}/documentation/architecture/guide`))).toBe('raw_copy')
    expect(natureOf(line(`${HOME}/documentation/@local/notes`))).toBe('local')
    expect(natureOf(line(`${HOME}/carto_objet/application/APP-CRM`))).toBeNull()
    expect(natureOf(line(`${HOME}/documentation/architecture/parti`))).toBeNull()
    // Une référence ne mène nulle part quand elle est cassée, ou qu'on ne peut pas la lire.
    const nowhere = entries().documents.filter(leadsNowhere).map((d) => d.title)
    expect(nowhere).toEqual(['application/APP-SECRETE', 'architecture/parti', 'x/y'])
    // Ce qui compte parmi les documents de l'espace : pas une référence.
    expect(countsAsDocument(GUIDE)).toBe(true)
    expect(entries().documents.filter(countsAsDocument).map((d) => d.title)).toEqual(['Notes de cadrage'])
  })

  it('les filtres : une nature ne retient que les documents ; le texte s’applique à toutes les lignes', () => {
    const { documents } = entries()
    const kept = (natures: ('local' | 'raw_copy' | 'link')[], text = '') =>
      documents.filter((d) => matchesFilters(d, { natures, text })).map((d) => d.title)
    expect(kept(['raw_copy'])).toEqual(['Guide'])
    expect(kept(['local'])).toEqual(['Notes de cadrage'])
    expect(kept(['local', 'raw_copy', 'link'])).toEqual(['Guide', 'Notes de cadrage'])
    // Le titre, l'identité de l'élément, le nom du type d'un objet, le nom du document local.
    expect(kept([], 'crm')).toEqual(['CRM'])
    expect(kept([], 'dec-remise')).toEqual(['Accorder une remise'])
    expect(kept([], 'APPLICATION')).toEqual(['application/APP-SECRETE', 'CRM'])
    expect(kept([], 'notes')).toEqual(['Notes de cadrage'])
    // Le label du thème retient toutes ses lignes.
    expect(kept([], 'parcours')).toHaveLength(8)
    expect(kept(['raw_copy'], 'parcours')).toEqual(['Guide'])
  })

  it('dans l’arbre : après les vrais répertoires, les types dans l’ordre du thème, aucun répertoire fantôme', () => {
    const { directories, documents } = entries()
    const real = { id: 'zebre', parent: '', slug: 'zebre', title: 'Zèbre', state: null }
    const tree = buildTree([real, ...directories], [GUIDE, ...documents])
    expect(shape(tree)).toEqual([
      // Déduit du vrai document « Guide ».
      ['architecture', 1, ['architecture/guide']],
      ['zebre', 0, []],
      [
        '@themes',
        8,
        [
          [
            HOME,
            8,
            [
              // Une identité qui porte des `/` (`application/APP-CRM`) ne crée pas de répertoire.
              [`${HOME}/carto_objet`, 2, [`${HOME}/carto_objet/application/APP-SECRETE`, `${HOME}/carto_objet/application/APP-CRM`]],
              [`${HOME}/carto_modele`, 1, [`${HOME}/carto_modele/vue-client`]],
              [`${HOME}/decision`, 1, [`${HOME}/decision/DEC-REMISE`]],
              [
                `${HOME}/documentation`,
                3,
                [
                  `${HOME}/documentation/architecture/parti`,
                  `${HOME}/documentation/architecture/guide`,
                  `${HOME}/documentation/@local/notes`,
                ],
              ],
              [`${HOME}/autre`, 1, [`${HOME}/autre/inconnu/x/y`]],
            ],
          ],
        ],
      ],
    ])
    // Avec un filtre de nature, les répertoires sans document retenu s'effacent.
    expect(shape(buildTree(directories, documents, { natures: ['raw_copy'], text: '' }))).toEqual([
      ['@themes', 1, [[HOME, 1, [[`${HOME}/documentation`, 1, [`${HOME}/documentation/architecture/guide`]]]]]],
    ])
    // Une ligne retirée entre-temps : son répertoire le plus proche encore là.
    expect(nearestDirectory(`${HOME}/carto_objet/application`, directories)).toBe(`${HOME}/carto_objet`)
    expect(nearestDirectory(`${HOME}/sequence`, directories)).toBe(HOME)
  })
})
