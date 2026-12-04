import type {
  DocumentationContract,
  DocumentationDirectory,
  DocumentationDocument,
  DocumentationNature,
  DocumentationTheme,
  ThemeElement,
} from '../apiClient'
import { OTHER_TYPE, themeGroups } from '../themes/groups'
import { isThemeElementType } from '../themes/paths'

// Répertoires virtuels de l'arborescence (ticket cdebc9cc). Gael : « Les contrats qui
// contiennent des documents sont visibles en virtuel comme pour les thèmes. » La
// documentation d'un contrat reste dans l'espace Contrats : l'écran l'ajoute à
// l'arborescence, sous un répertoire « Contrats » — un sous-répertoire par contrat, ses
// documents dedans. Rien n'y est créé, déplacé ni supprimé ; rien n'est écrit sous
// `documentation/`.
//
// Répertoires thématiques (ticket 5c0bd047). Gael : « Dans la documentation on doit aussi
// être capable de voir les thèmes comme des répertoires thématiques que l'on peut explorer
// comme si c'était dans la documentation. » Sous un répertoire « Thèmes » : un répertoire
// par thème, organisé comme l'écran du thème — un sous-répertoire par type, dans le même
// ordre —, et **tous** ses éléments : objets de la cartographie, modèles, séquences,
// processus, décisions, documents référencés, documents locaux au thème.

/** L'identité du répertoire virtuel « Contrats ». Un vrai répertoire ne peut pas la porter :
 *  son nom n'a que des minuscules, des chiffres et des tirets. */
export const CONTRACTS_DIRECTORY = '@contrats'

/** L'identité du répertoire virtuel « Thèmes ». */
export const THEMES_DIRECTORY = '@themes'

const VIRTUAL_ROOTS = [CONTRACTS_DIRECTORY, THEMES_DIRECTORY]

/** Une identité (répertoire ou document) rangée dans un répertoire virtuel. */
export function isVirtualId(id: string): boolean {
  return VIRTUAL_ROOTS.some((root) => id === root || id.startsWith(`${root}/`))
}

export function contractDirectoryId(contractKey: string): string {
  return `${CONTRACTS_DIRECTORY}/${contractKey}`
}

export function contractDocumentId(contractKey: string, documentKey: string): string {
  return `${contractDirectoryId(contractKey)}/${documentKey}`
}

/**
 * Les répertoires et les documents virtuels des contrats documentés, sous la forme de ceux
 * de l'arborescence : les filtres, le tri et la sélection s'y appliquent sans cas à part.
 * Aucun contrat documenté : rien, pas même le répertoire « Contrats ».
 */
export function contractEntries(
  contracts: DocumentationContract[],
  title: string,
): { directories: DocumentationDirectory[]; documents: DocumentationDocument[] } {
  const documented = contracts.filter((c) => c.documents.length > 0)
  if (documented.length === 0) return { directories: [], documents: [] }
  const directories: DocumentationDirectory[] = [
    { id: CONTRACTS_DIRECTORY, parent: '', slug: CONTRACTS_DIRECTORY, title, state: null, virtual: 'contracts' },
  ]
  const documents: DocumentationDocument[] = []
  for (const contract of documented) {
    const directory = contractDirectoryId(contract.key)
    directories.push({
      id: directory,
      parent: CONTRACTS_DIRECTORY,
      slug: contract.key,
      title: contract.name || contract.key,
      state: null,
      virtual: 'contract',
      contract: contract.key,
    })
    for (const document of contract.documents) {
      const written = document.nature === 'local'
      documents.push({
        id: contractDocumentId(contract.key, document.key),
        directory,
        slug: document.key,
        nature: document.nature,
        title: document.subject || document.key,
        // Où le document vit vraiment : dans le contrat, ou dans la source collectée.
        path: written
          ? `contrats/${contract.key.toLowerCase()}/documents/${document.key}.md`
          : `${document.source} · ${document.path}`,
        files: [],
        readonly: true,
        problems: [],
        state: null,
        contract: { key: contract.key, name: contract.name || contract.key, document: document.key },
      })
    }
  }
  return { directories, documents }
}

// --- Répertoires thématiques (ticket 5c0bd047) -------------------------------------------

/** Le répertoire d'un thème. */
export function themeDirectoryId(slug: string): string {
  return `${THEMES_DIRECTORY}/${slug}`
}

/** Dans un thème, le répertoire d'un type d'élément (`carto_objet`, …, `documentation`),
 *  ou celui des références de type inconnu (`autre`). */
export function themeTypeDirectoryId(slug: string, type: string): string {
  return `${themeDirectoryId(slug)}/${type}`
}

/**
 * La ligne d'une référence, dans le répertoire de son type : l'identité de l'élément la
 * termine, telle que le thème l'écrit (`application/APP-CRM` : elle peut contenir des `/`).
 * Une référence de type inconnu est rangée à part, son type devant son identité.
 */
export function themeElementId(slug: string, reference: { type: string; id: string }): string {
  return isThemeElementType(reference.type)
    ? `${themeTypeDirectoryId(slug, reference.type)}/${reference.id}`
    : `${themeTypeDirectoryId(slug, OTHER_TYPE)}/${reference.type}/${reference.id}`
}

/** La ligne d'un document local au thème, parmi ses documents : `@local` le distingue d'un
 *  document référencé qui porterait le même nom. */
export function themeLocalDocumentId(slug: string, document: string): string {
  return `${themeTypeDirectoryId(slug, 'documentation')}/@local/${document}`
}

/** La référence que montre une ligne d'un répertoire thématique ; null pour toute autre
 *  ligne (vrai document, document d'un contrat, document local à un thème). */
function referenceOf(document: DocumentationDocument): ThemeElement | null {
  return document.theme?.kind === 'element' ? document.theme.element : null
}

/** L'identité du document de la Documentation qu'une ligne de thème référence, quand il
 *  existe et se lit : c'est lui qu'on ouvre. Null pour toute autre ligne. */
export function referencedDocumentId(document: DocumentationDocument): string | null {
  const element = referenceOf(document)
  return element && element.type === 'documentation' && element.exists === true ? element.id : null
}

/** Une référence de thème qui ne mène nulle part : cassée (l'élément a disparu, ou elle
 *  est mal écrite), ou vers un élément que la personne n'a pas le droit de lire. */
export function leadsNowhere(document: DocumentationDocument): boolean {
  const element = referenceOf(document)
  return element !== null && element.exists !== true
}

/**
 * La nature d'une ligne, pour les filtres et les libellés. Null pour une ligne de thème qui
 * n'est pas un document lisible — objet, modèle, séquence, processus, décision, référence
 * cassée ou non visible : elle n'a pas de nature, et aucun filtre de nature ne la retient.
 */
export function natureOf(document: DocumentationDocument): DocumentationNature | null {
  return referenceOf(document) !== null && referencedDocumentId(document) === null ? null : document.nature
}

/**
 * La ligne compte parmi les documents de l'espace : un vrai document, un document de
 * contrat, un document local à un thème. Une référence d'un thème n'est qu'un raccourci,
 * vers un document déjà compté ou vers autre chose qu'un document.
 */
export function countsAsDocument(document: DocumentationDocument): boolean {
  return referenceOf(document) === null
}

/** Un répertoire thématique : « Thèmes », un thème, ou un de ses répertoires par type. Ce
 *  qu'il contient se compte en éléments, pas en documents. */
export function isThemeDirectory(directory: Pick<DocumentationDirectory, 'virtual'> | null | undefined): boolean {
  return directory?.virtual === 'themes' || directory?.virtual === 'theme' || directory?.virtual === 'theme_type'
}

/** Une ligne sans document derrière elle : un élément de la cartographie, une référence
 *  cassée ou non visible. Sa `nature` ne dit rien (`natureOf`). */
function bareLine(element: ThemeElement, title: string): Omit<DocumentationDocument, 'id' | 'directory' | 'theme'> {
  return {
    slug: element.id.slice(element.id.lastIndexOf('/') + 1),
    nature: element.nature ?? 'local',
    title,
    path: '',
    files: [],
    readonly: true,
    problems: [],
    state: null,
    ...(element.url ? { url: element.url } : {}),
  }
}

/**
 * Les répertoires et les lignes virtuels des thèmes, sous la forme de ceux de
 * l'arborescence : « Thèmes », un répertoire par thème (même vide), dedans un répertoire
 * par type qui a quelque chose — dans l'ordre de l'écran du thème (`themeGroups`) —, et
 * une ligne par élément. Chaque ligne porte l'élément qu'elle montre (`theme`).
 *
 * Un document de la Documentation référencé reprend ce que l'arborescence sait de
 * l'original (`originals`) : nature, état dans le brouillon, original d'une copie… — la
 * même signalétique aux deux endroits. Aucun thème : rien, pas même « Thèmes ».
 */
export function themeEntries(
  themes: DocumentationTheme[],
  originals: DocumentationDocument[],
  titles: { root: string; type: (type: string) => string },
): { directories: DocumentationDirectory[]; documents: DocumentationDocument[] } {
  if (themes.length === 0) return { directories: [], documents: [] }
  const byId = new Map(originals.map((original) => [original.id, original]))
  const directories: DocumentationDirectory[] = [
    { id: THEMES_DIRECTORY, parent: '', slug: THEMES_DIRECTORY, title: titles.root, state: null, virtual: 'themes' },
  ]
  const documents: DocumentationDocument[] = []
  for (const theme of themes) {
    const label = theme.label || theme.slug
    const home = themeDirectoryId(theme.slug)
    directories.push({ id: home, parent: THEMES_DIRECTORY, slug: theme.slug, title: label, state: null, virtual: 'theme', theme: theme.slug })
    themeGroups(theme).forEach((group, index) => {
      const directory = themeTypeDirectoryId(theme.slug, group.type)
      directories.push({
        id: directory,
        parent: home,
        slug: group.type,
        title: titles.type(group.type),
        state: null,
        virtual: 'theme_type',
        theme: theme.slug,
        order: index + 1,
      })
      for (const row of group.rows) {
        if (row.kind === 'local') {
          documents.push({
            id: themeLocalDocumentId(theme.slug, row.document.slug),
            directory,
            slug: row.document.slug,
            nature: 'local',
            title: row.title,
            path: row.document.path,
            files: [row.document.path],
            readonly: true,
            problems: [],
            state: row.document.state,
            theme: { slug: theme.slug, label, kind: 'local', document: row.document },
          })
          continue
        }
        const { element } = row
        const original = element.type === 'documentation' && element.exists === true ? byId.get(element.id) : undefined
        documents.push({
          ...(original ?? bareLine(element, row.title)),
          id: themeElementId(theme.slug, element),
          directory,
          theme: { slug: theme.slug, label, kind: 'element', element },
        })
      }
    })
  }
  return { directories, documents }
}
