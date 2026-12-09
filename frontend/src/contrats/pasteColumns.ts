import type { ContratFilesColumn } from '../apiClient'

// Coller des colonnes depuis un tableur (complément de la fiche, ticket c568a195) : Gael a
// voulu pouvoir reprendre d'un coup le tableau des colonnes d'une spécification existante
// (une ligne par colonne : nom, type, longueur…), au lieu de les saisir une à une. Un
// tableur copie des cellules en texte séparé par des tabulations ; une cellule qui contient
// une tabulation, un retour à la ligne ou un guillemet est entre guillemets (« "" » pour un
// guillemet). Rien n'est deviné en silence : une valeur qui n'est pas reconnue est signalée
// et bloque l'ajout, la personne corrige le texte collé ou ignore cette colonne.

/** Ce qu'une colonne collée peut être. */
export const PASTE_FIELDS = ['name', 'type', 'length', 'format', 'obligation', 'example', 'description'] as const
export type PasteField = (typeof PASTE_FIELDS)[number]
/** Une colonne collée qui n'est rien de tout cela. */
export const IGNORED = 'ignore'
export type PasteTarget = PasteField | typeof IGNORED

/** Au-delà, c'est une erreur de collage (une spécification tient en quelques dizaines). */
export const PASTE_MAX_ROWS = 500

/** Le texte collé, en lignes de cellules ; les lignes vides sont retirées. */
export function parseCells(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let quoted = false
  let atStart = true
  const endCell = () => {
    row.push(cell.trim())
    cell = ''
    atStart = true
  }
  const endRow = () => {
    endCell()
    if (row.some((c) => c !== '')) rows.push(row)
    row = []
  }
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i]
    if (quoted) {
      if (char === '"' && text[i + 1] === '"') {
        cell += '"'
        i += 1
      } else if (char === '"') {
        quoted = false
      } else {
        cell += char
      }
      continue
    }
    if (char === '"' && atStart) {
      quoted = true
      atStart = false
    } else if (char === '\t') {
      endCell()
    } else if (char === '\n') {
      endRow()
    } else if (char === '\r') {
      if (text[i + 1] !== '\n') endRow()
    } else {
      cell += char
      atStart = false
    }
  }
  endRow()
  return rows
}

/** Pour comparer : minuscules, sans accents, espaces réduits. */
export function normalized(value: string): string {
  return value
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/\s+/g, ' ')
    .trim()
}

const HEADERS: Record<PasteField, string[]> = {
  name: ['nom', 'name', 'champ', 'nom du champ', 'colonne', 'nom de la colonne', 'field', 'column', 'rubrique', 'zone'],
  type: ['type', 'type de donnee', 'type de donnees', 'data type', 'datatype'],
  length: ['longueur', 'longueur max', 'longueur maximale', 'taille', 'length', 'size', 'lg', 'max'],
  format: ['format', 'masque', 'pattern', 'motif'],
  obligation: ['obligation', 'obligatoire', 'obligatoire ?', 'requis', 'required', 'mandatory', 'o/f', 'presence'],
  example: ['exemple', 'example', 'ex', 'ex.', 'valeur exemple', 'sample'],
  description: ['description', 'libelle', 'commentaire', 'commentaires', 'comment', 'comments', 'definition', 'signification', 'remarque', 'remarques'],
}

/** Ce que désigne un titre de colonne collé ; null s'il n'est pas reconnu. */
export function headerField(cell: string): PasteField | null {
  const wanted = normalized(cell)
  return PASTE_FIELDS.find((field) => HEADERS[field].includes(wanted)) ?? null
}

/** La première ligne est un en-tête quand au moins deux de ses cellules sont des titres
 * reconnus (une seule quand elle n'a qu'une cellule). */
export function looksLikeHeader(row: string[]): boolean {
  const known = row.filter((cell) => headerField(cell) !== null).length
  return known >= Math.min(2, row.length) && known > 0
}

/** Ce que sont les colonnes collées : depuis l'en-tête, sinon dans l'ordre du tableau des
 * colonnes de la fiche (nom, type, longueur, format, obligation, exemple, description). */
export function defaultTargets(rows: string[][], header: boolean): PasteTarget[] {
  const width = Math.max(0, ...rows.map((r) => r.length))
  if (header && rows.length > 0) {
    const seen = new Set<PasteField>()
    return Array.from({ length: width }, (_, at) => {
      const field = headerField(rows[0][at] ?? '')
      if (field === null || seen.has(field)) return IGNORED
      seen.add(field)
      return field
    })
  }
  return Array.from({ length: width }, (_, at) => PASTE_FIELDS[at] ?? IGNORED)
}

const TYPES: Record<string, string[]> = {
  texte: ['texte', 'text', 'string', 'str', 'chaine', 'chaine de caracteres', 'alphanumerique', 'alpha', 'an', 'x', 'char', 'varchar', 'caractere', 'caracteres'],
  entier: ['entier', 'integer', 'int', 'long', 'short', 'smallint', 'bigint'],
  decimal: ['decimal', 'float', 'double', 'reel', 'real', 'montant', 'nombre decimal'],
  date: ['date'],
  'date-heure': ['date-heure', 'date heure', 'dateheure', 'date et heure', 'datetime', 'date-time', 'timestamp', 'horodatage'],
  booleen: ['booleen', 'boolean', 'bool', 'oui/non', 'o/n', 'yes/no'],
}

const OBLIGATIONS: Record<string, string[]> = {
  obligatoire: ['obligatoire', 'oblig', 'oblig.', 'o', 'oui', 'y', 'yes', 'x', 'required', 'mandatory', 'm', '1', 'true', 'vrai'],
  facultative: ['facultative', 'facultatif', 'fac', 'fac.', 'f', 'non', 'n', 'no', 'optional', 'opt', '0', 'false', 'faux'],
  vide: ['vide', 'toujours vide', 'empty', 'non renseigne'],
}

/** La valeur reconnue parmi `allowed` ; `labels` ajoute ce que l'écran affiche. */
function recognized(cell: string, allowed: string[], synonyms: Record<string, string[]>, labels: Record<string, string>): string | null {
  const wanted = normalized(cell)
  return allowed.find((value) => value === wanted || normalized(labels[value] ?? '') === wanted || (synonyms[value] ?? []).includes(wanted)) ?? null
}

/** Un problème d'une ligne collée : son code et la valeur en cause. */
export interface PasteProblem {
  code: 'name_missing' | 'name_taken' | 'name_twice' | 'type_unknown' | 'length_invalid' | 'obligation_unknown'
  value: string
}

export interface PastedColumn {
  column: ContratFilesColumn
  problems: PasteProblem[]
  /** Le format tiré d'une longueur « précision,échelle » (« 10,2 »), quand il n'est pas
   * donné : la longueur garde la précision, rien n'est perdu. */
  formatFromLength?: string
}

/** Une longueur « précision,échelle » d'un nombre décimal : « 10,2 » ou « 10.2 ». */
const PRECISION = /^(\d+)\s*[,.]\s*(\d+)$/

export interface PasteOptions {
  columnTypes: string[]
  obligations: string[]
  /** Les noms des colonnes déjà dans le fichier. */
  existing: string[]
  /** Ce que l'écran affiche pour un type, pour une obligation (reconnu aussi). */
  typeLabels?: Record<string, string>
  obligationLabels?: Record<string, string>
}

/** Les colonnes à ajouter, chacune avec ses problèmes. */
export function pastedColumns(rows: string[][], header: boolean, targets: PasteTarget[], options: PasteOptions): PastedColumn[] {
  const body = header ? rows.slice(1) : rows
  const cellOf = (row: string[], field: PasteField) => {
    const at = targets.indexOf(field)
    return at < 0 ? '' : (row[at] ?? '')
  }
  const existing = new Set(options.existing)
  const seen = new Set<string>()
  const fallbackType = options.columnTypes.includes('texte') ? 'texte' : (options.columnTypes[0] ?? 'texte')
  return body.map((row) => {
    const problems: PasteProblem[] = []
    const name = cellOf(row, 'name')
    if (!name) problems.push({ code: 'name_missing', value: '' })
    else if (existing.has(name)) problems.push({ code: 'name_taken', value: name })
    else if (seen.has(name)) problems.push({ code: 'name_twice', value: name })
    if (name) seen.add(name)
    const typeCell = cellOf(row, 'type')
    const type = typeCell ? recognized(typeCell, options.columnTypes, TYPES, options.typeLabels ?? {}) : fallbackType
    if (type === null) problems.push({ code: 'type_unknown', value: typeCell })
    const lengthCell = cellOf(row, 'length')
    const formatCell = cellOf(row, 'format')
    const precision = PRECISION.exec(lengthCell)
    // « 10,2 » : longueur 10, et « 10,2 » en format s'il n'y en a pas déjà un.
    const formatFromLength = precision && !formatCell ? lengthCell.replace(/\s+/g, '') : undefined
    const digits = precision && formatFromLength ? precision[1] : lengthCell
    const length = /^\d+$/.test(digits) && Number(digits) > 0 ? Number(digits) : null
    if (lengthCell && length === null) problems.push({ code: 'length_invalid', value: lengthCell })
    const obligationCell = cellOf(row, 'obligation')
    const obligation = obligationCell ? recognized(obligationCell, options.obligations, OBLIGATIONS, options.obligationLabels ?? {}) : 'facultative'
    if (obligation === null) problems.push({ code: 'obligation_unknown', value: obligationCell })
    return {
      column: {
        name,
        type: type ?? typeCell,
        length,
        format: formatFromLength ?? formatCell,
        example: cellOf(row, 'example'),
        description: cellOf(row, 'description'),
        obligation: obligation ?? obligationCell,
        list_key: '',
        multiple: null,
      },
      problems,
      ...(formatFromLength ? { formatFromLength } : {}),
    }
  })
}
