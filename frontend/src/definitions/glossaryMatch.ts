// Repérer les termes du glossaire dans un texte (epic b4ec4298, ticket 39a9960d).
//
// Règles du ticket : sans casse ni accents ; sur des mots entiers (« actif » ne repère pas
// « actifs », « CA » ne repère pas « CAS ») ; un terme ou l'un de ses synonymes ; quand deux
// repérages se chevauchent, le plus long l'emporte (« Client actif » plutôt que « Client »).
//
// Technique : le texte et les termes sont découpés en mots (lettres et chiffres), repliés
// (minuscules, sans accents) ; les termes forment un arbre de préfixes par mots. Un terme de
// plusieurs mots ne se repère que si ses mots ne sont séparés que d'espaces, d'apostrophes
// ou de traits d'union (« chiffre d’affaires » ; pas « client. Actif »). Le coût est linéaire
// dans la longueur du texte (et la longueur des termes en mots) : un texte de 20 000
// caractères et un glossaire de 1 000 termes se traitent en quelques millisecondes.
//
// Le serveur applique la même règle (`backend/src/ossie_studio/definitions/matching.py`,
// ticket c56a976a : documents rédigés des contrats et descriptions des objets, section
// « Employé dans ») ; le jeu de cas `glossaryMatch.cases.json` est lu par les tests des
// deux langages.

export interface GlossaryEntry {
  key: string
  term: string
  synonyms: string[]
  /** Les pluriels calculés par le serveur (ticket 071aa423), repérés comme des synonymes.
   *  Reçus tout faits : aucune règle de pluriel ici, sinon l'écran et « Employé dans »
   *  (serveur) repéreraient des formes différentes. */
  plurals?: string[]
  /** Les termes des cultures et leurs pluriels (ticket 85b7abe2), rendus par le serveur,
   *  repérés après les pluriels : un nom écrit comme terme ou synonyme d'une définition
   *  garde le repérage devant le terme d'une culture. */
  cultureNames?: string[]
  /** Le début de la définition, pour l'infobulle. */
  excerpt: string
}

interface TrieNode {
  children: Map<string, TrieNode>
  entry?: GlossaryEntry
}

export interface Glossary {
  root: TrieNode
}

export interface GlossaryMatch {
  /** Début et fin (exclue) dans le texte d'origine (unités UTF-16). */
  from: number
  to: number
  entry: GlossaryEntry
}

interface Token {
  word: string
  start: number
  end: number
}

const WORD = /^[\p{L}\p{N}]/u
const MARKS = /\p{M}+/gu
const MARK = /\p{M}/u
// Ce qui peut séparer les mots d'un même terme : espaces, apostrophes, traits d'union.
const JOINER = /^[\s'’ʼ\-‐‑]+$/u

// Ce que `str.casefold()` de Python fait de plus que `toLowerCase()` après la décomposition
// (ticket c56a976a) : le serveur replie par `definitions.format.fold`. « ß » → « ss »,
// sigma final, variantes cyrilliques anciennes ; le cherokee se replie en majuscules.
const CASEFOLD = /[ßς\u1c80-\u1c88\u13f8-\u13fd\uab70-\uabbf]/g
const CASEFOLDS: Record<string, string> = {
  ß: 'ss',
  ς: 'σ',
  ᲀ: 'в',
  ᲁ: 'д',
  ᲂ: 'о',
  ᲃ: 'с',
  ᲄ: 'т',
  ᲅ: 'т',
  ᲆ: 'ъ',
  ᲇ: 'ѣ',
  ᲈ: 'ꙋ',
}

const folded = new Map<string, string>()

/** Un caractère replié : minuscule, sans accents ('' pour un accent seul). Le même
 *  repliement que `definitions.format.fold` côté serveur (décomposition de compatibilité,
 *  accents retirés, casse repliée) : les ligatures et les formes larges se lisent comme
 *  leurs lettres (« ﬁ » = « fi »), « ß » comme « ss ». */
function fold(char: string): string {
  let out = folded.get(char)
  if (out === undefined) {
    out = char
      .normalize('NFKD')
      .replace(MARKS, '')
      .toLowerCase()
      .replace(CASEFOLD, (c) => CASEFOLDS[c] ?? c.toUpperCase())
    folded.set(char, out)
  }
  return out
}

/** Les mots d'un texte, repliés, avec leur place dans le texte d'origine. */
function tokens(text: string): Token[] {
  const out: Token[] = []
  let current: Token | null = null
  let i = 0
  for (const char of text) {
    const next = i + char.length
    const f = fold(char)
    if (f !== '' && WORD.test(f)) {
      if (current) {
        current.word += f
        current.end = next
      } else {
        current = { word: f, start: i, end: next }
        out.push(current)
      }
    } else if (f === '' && current && MARK.test(char)) {
      // Un accent combinant reste dans son mot.
      current.end = next
    } else {
      current = null
    }
    i = next
  }
  return out
}

function insert(root: TrieNode, text: string, entry: GlossaryEntry): void {
  const words = tokens(text).map((t) => t.word)
  if (words.length === 0) return
  let node = root
  for (const word of words) {
    let child = node.children.get(word)
    if (!child) {
      child = { children: new Map() }
      node.children.set(word, child)
    }
    node = child
  }
  // Le premier arrivé garde le repérage : les termes passent avant les synonymes.
  if (!node.entry) node.entry = entry
}

/** L'arbre des termes et synonymes ; null : rien à repérer (glossaire vide). */
export function buildGlossary(entries: GlossaryEntry[]): Glossary | null {
  const root: TrieNode = { children: new Map() }
  for (const entry of entries) insert(root, entry.term, entry)
  for (const entry of entries) for (const synonym of entry.synonyms) insert(root, synonym, entry)
  // Après les synonymes : un nom écrit par quelqu'un garde le repérage devant une forme
  // calculée (même ordre que `build_glossary` côté serveur).
  for (const entry of entries) for (const plural of entry.plurals ?? []) insert(root, plural, entry)
  for (const entry of entries) for (const name of entry.cultureNames ?? []) insert(root, name, entry)
  return root.children.size > 0 ? { root } : null
}

/** Les termes repérés dans `text`, dans l'ordre du texte, sans chevauchement. */
export function findTerms(text: string, glossary: Glossary): GlossaryMatch[] {
  const words = tokens(text)
  const n = words.length
  if (n === 0) return []
  const joinable = new Array<boolean>(n)
  for (let k = 0; k + 1 < n; k++) joinable[k] = JOINER.test(text.slice(words[k].end, words[k + 1].start))
  // Pour chaque mot, le plus long terme qui y commence.
  const candidates: { first: number; last: number; entry: GlossaryEntry }[] = []
  for (let i = 0; i < n; i++) {
    let node = glossary.root
    let last = -1
    let entry: GlossaryEntry | undefined
    for (let j = i; j < n; j++) {
      if (j > i && !joinable[j - 1]) break
      const child = node.children.get(words[j].word)
      if (!child) break
      node = child
      if (node.entry) {
        last = j
        entry = node.entry
      }
    }
    if (entry && last >= 0) candidates.push({ first: i, last, entry })
  }
  if (candidates.length === 0) return []
  // Chevauchement : le plus long l'emporte (à longueur égale, le premier dans le texte).
  const length = (c: { first: number; last: number }) => words[c.last].end - words[c.first].start
  candidates.sort((a, b) => length(b) - length(a) || a.first - b.first)
  const taken = new Uint8Array(n)
  const kept: GlossaryMatch[] = []
  for (const c of candidates) {
    let free = true
    for (let k = c.first; k <= c.last && free; k++) free = taken[k] === 0
    if (!free) continue
    for (let k = c.first; k <= c.last; k++) taken[k] = 1
    kept.push({ from: words[c.first].start, to: words[c.last].end, entry: c.entry })
  }
  return kept.sort((a, b) => a.from - b.from)
}
