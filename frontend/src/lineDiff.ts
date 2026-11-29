// Différence ligne à ligne entre deux textes (« Voir » d'un fichier traité, ticket
// 64a91c1c) : plus longue sous-suite commune. Au-delà de MAX_CELLS, pas de calcul : les
// deux versions s'affichent entières (retrait puis ajout).

export type DiffLine = { kind: 'same' | 'add' | 'del'; text: string }

const MAX_CELLS = 4_000_000

function lines(text: string | null): string[] {
  if (text === null || text === '') return []
  const out = text.split('\n')
  if (out[out.length - 1] === '') out.pop()
  return out
}

export function lineDiff(before: string | null, after: string | null): DiffLine[] {
  const a = lines(before)
  const b = lines(after)
  if (a.length * b.length > MAX_CELLS) {
    return [...a.map((text) => ({ kind: 'del' as const, text })), ...b.map((text) => ({ kind: 'add' as const, text }))]
  }
  // lcs[i][j] : longueur de la plus longue sous-suite commune de a[i:] et b[j:].
  const lcs: number[][] = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0))
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--)
      lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1])
  const out: DiffLine[] = []
  let i = 0
  let j = 0
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      out.push({ kind: 'same', text: a[i] })
      i++
      j++
    } else if (lcs[i + 1][j] >= lcs[i][j + 1]) {
      out.push({ kind: 'del', text: a[i++] })
    } else {
      out.push({ kind: 'add', text: b[j++] })
    }
  }
  while (i < a.length) out.push({ kind: 'del', text: a[i++] })
  while (j < b.length) out.push({ kind: 'add', text: b[j++] })
  return out
}
