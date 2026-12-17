// Recherche avec opérateurs : « a & b », « a | b », « !a », parenthèses et « "phrase" »
// (Gael, 17/12/2026, ticket 8e48b01c : « des "et : &" des "ou: |" et des "not: !" », dans
// l'exploration des contrats et dans la recherche globale). Le serveur lit la même
// grammaire (`global_search/boolean_query.py`) : toute règle changée ici l'est aussi là-bas.
//
// - Un terme est le texte entre deux opérateurs ; chacun de ses mots doit être présent,
//   sans casse ni accents, en sous-chaîne : une saisie sans opérateur se lit donc comme
//   avant (tous les mots, dans n'importe quel ordre).
// - Priorité `!` > `&` > `|` ; deux termes côte à côte sans opérateur (« a "b c" »,
//   « (a) b ») sont liés par « et ».
// - Une saisie mal formée ne lève jamais d'erreur : l'opérateur sans opérande est ignoré,
//   la parenthèse non fermée est fermée en fin, la parenthèse fermante en trop ignorée,
//   le guillemet non fermé court jusqu'à la fin. On filtre pendant la frappe : « a & »
//   est un état normal de la saisie, pas une faute à signaler.

/** Sans casse ni accents, espaces unifiés : la même forme que le serveur (`fold`). */
export function fold(text: string): string {
  return text
    .normalize('NFKD')
    .replace(/\p{M}/gu, '')
    .replace(/[‘’]/g, "'")
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .join(' ')
}

export type BooleanQuery =
  | { kind: 'words'; words: string[] }
  | { kind: 'phrase'; phrase: string }
  | { kind: 'not'; operand: BooleanQuery }
  | { kind: 'and'; operands: BooleanQuery[] }
  | { kind: 'or'; operands: BooleanQuery[] }

type Token =
  { kind: '&' | '|' | '!' | '(' | ')' } | { kind: 'words'; words: string[] } | { kind: 'phrase'; phrase: string }

const OPERATORS = new Set(['&', '|', '!', '(', ')'])

function tokens(folded: string): Token[] {
  const out: Token[] = []
  let text = ''
  const flush = () => {
    const words = text.split(' ').filter(Boolean)
    if (words.length > 0) out.push({ kind: 'words', words })
    text = ''
  }
  for (let i = 0; i < folded.length; i += 1) {
    const c = folded[i]
    if (c === '"') {
      flush()
      const end = folded.indexOf('"', i + 1)
      const phrase = folded.slice(i + 1, end === -1 ? undefined : end).trim()
      if (phrase) out.push({ kind: 'phrase', phrase })
      i = end === -1 ? folded.length : end
    } else if (OPERATORS.has(c)) {
      flush()
      out.push({ kind: c as '&' | '|' | '!' | '(' | ')' })
    } else {
      text += c
    }
  }
  flush()
  // Une fermante sans ouvrante est retirée d'avance : l'analyse n'a plus à s'en soucier.
  let depth = 0
  return out.filter((t) => {
    if (t.kind === '(') depth += 1
    if (t.kind !== ')') return true
    if (depth === 0) return false
    depth -= 1
    return true
  })
}

function combine(kind: 'and' | 'or', operands: (BooleanQuery | null)[]): BooleanQuery | null {
  const kept = operands.filter((o): o is BooleanQuery => o !== null)
  if (kept.length <= 1) return kept[0] ?? null
  return { kind, operands: kept }
}

function parse(list: Token[]): BooleanQuery | null {
  let at = 0
  const peek = () => list[at]?.kind

  function or(): BooleanQuery | null {
    const operands = [and()]
    while (peek() === '|') {
      at += 1
      operands.push(and())
    }
    return combine('or', operands)
  }

  function and(): BooleanQuery | null {
    const operands: (BooleanQuery | null)[] = []
    for (let next = peek(); next !== undefined && next !== '|' && next !== ')'; next = peek()) {
      if (next === '&') at += 1
      else operands.push(unary())
    }
    return combine('and', operands)
  }

  function unary(): BooleanQuery | null {
    let negated = false
    while (peek() === '!') {
      at += 1
      negated = !negated
    }
    const next = peek()
    // « ! » suivi d'un opérateur ou de rien : il ne nie rien, il est ignoré.
    if (next !== '(' && next !== 'words' && next !== 'phrase') return null
    const operand = primary()
    return operand && negated ? { kind: 'not', operand } : operand
  }

  function primary(): BooleanQuery | null {
    const token = list[at]
    at += 1
    if (token.kind === 'words' || token.kind === 'phrase') return token
    const inner = or()
    if (peek() === ')') at += 1
    return inner
  }

  return or()
}

/** La recherche lue dans une saisie ; null si elle ne cherche rien (vide, opérateurs seuls). */
export function parseBooleanQuery(text: string): BooleanQuery | null {
  return parse(tokens(fold(text)))
}

function holds(query: BooleanQuery, text: string): boolean {
  switch (query.kind) {
    case 'words':
      return query.words.every((w) => text.includes(w))
    case 'phrase':
      return text.includes(query.phrase)
    case 'not':
      return !holds(query.operand, text)
    case 'and':
      return query.operands.every((o) => holds(o, text))
    case 'or':
      return query.operands.some((o) => holds(o, text))
  }
}

/** Vrai si la ligne correspond : chaque terme est cherché dans l'ensemble de ses champs
 * (« librairie & !avis » : un champ contient « librairie » et aucun ne contient « avis »).
 * Les champs sont séparés par un saut de ligne, que la forme pliée ne contient jamais :
 * une phrase ne se lit pas à cheval sur deux champs. */
export function matchesBooleanQuery(query: BooleanQuery, fields: readonly (string | null | undefined)[]): boolean {
  return holds(query, fields.map((f) => fold(f ?? '')).join('\n'))
}

/** Les mots que la recherche demande de trouver (hors négation) : ceux qui classent et
 * qu'on surligne. Une phrase compte pour ses mots. */
export function positiveWords(query: BooleanQuery | null, negated = false): string[] {
  if (!query) return []
  switch (query.kind) {
    case 'words':
      return negated ? [] : query.words
    case 'phrase':
      return negated ? [] : query.phrase.split(' ')
    case 'not':
      return positiveWords(query.operand, !negated)
    case 'and':
    case 'or':
      return [...new Set(query.operands.flatMap((o) => positiveWords(o, negated)))]
  }
}
