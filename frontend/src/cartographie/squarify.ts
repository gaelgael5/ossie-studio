// Découpage d'un rectangle en blocs de surfaces proportionnelles à des valeurs, aussi
// proches du carré que possible (algorithme « squarified », Bruls, Huizing et van Wijk,
// 2000). Utilisé par le format Treemap de la présentation des objets reliés (ticket
// faf9d73f) : quelques dizaines de blocs au plus, un calcul direct suffit.

export interface Rect {
  x: number
  y: number
  w: number
  h: number
}

/** Le pire rapport largeur/hauteur d'une rangée de surfaces posée le long d'un côté. */
function worst(row: number[], side: number): number {
  const sum = row.reduce((a, b) => a + b, 0)
  const max = Math.max(...row)
  const min = Math.min(...row)
  const s2 = sum * sum
  const side2 = side * side
  return Math.max((side2 * max) / s2, s2 / (side2 * min))
}

/** Les blocs de `values` (positives) dans `rect`, dans l'ordre des valeurs données. Des
 * valeurs toutes nulles se partagent la surface à parts égales. */
export function squarify(values: number[], rect: Rect): Rect[] {
  const out: Rect[] = values.map(() => ({ x: rect.x, y: rect.y, w: 0, h: 0 }))
  if (values.length === 0 || rect.w <= 0 || rect.h <= 0) return out
  const positive = values.map((v) => (Number.isFinite(v) && v > 0 ? v : 0))
  const total = positive.reduce((a, b) => a + b, 0)
  const weights = total > 0 ? positive : values.map(() => 1)
  const sum = weights.reduce((a, b) => a + b, 0)
  const scale = (rect.w * rect.h) / sum
  // Les plus grandes d'abord : c'est ce qui donne des blocs presque carrés.
  const order = weights
    .map((w, i) => ({ i, area: w * scale }))
    .filter((e) => e.area > 0)
    .sort((a, b) => b.area - a.area || a.i - b.i)
  let free = { ...rect }
  let row: { i: number; area: number }[] = []
  const place = (items: { i: number; area: number }[]) => {
    const rowArea = items.reduce((a, e) => a + e.area, 0)
    if (free.w >= free.h) {
      // Une colonne le long du côté gauche.
      const width = free.h > 0 ? rowArea / free.h : 0
      let y = free.y
      for (const e of items) {
        const h = width > 0 ? e.area / width : 0
        out[e.i] = { x: free.x, y, w: width, h }
        y += h
      }
      free = { x: free.x + width, y: free.y, w: Math.max(free.w - width, 0), h: free.h }
    } else {
      // Une rangée le long du côté haut.
      const height = free.w > 0 ? rowArea / free.w : 0
      let x = free.x
      for (const e of items) {
        const w = height > 0 ? e.area / height : 0
        out[e.i] = { x, y: free.y, w, h: height }
        x += w
      }
      free = { x: free.x, y: free.y + height, w: free.w, h: Math.max(free.h - height, 0) }
    }
  }
  for (const e of order) {
    const side = Math.min(free.w, free.h)
    const areas = row.map((r) => r.area)
    if (row.length === 0 || worst([...areas, e.area], side) <= worst(areas, side)) {
      row.push(e)
    } else {
      place(row)
      row = [e]
    }
  }
  if (row.length > 0) place(row)
  return out
}
