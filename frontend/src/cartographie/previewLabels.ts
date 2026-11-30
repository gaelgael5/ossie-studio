// Libellés des aperçus de dessin (processus BPMN, décisions DMN) : coupés pour tenir
// dans leur forme.
// Largeur moyenne d'un caractère, en part de la taille de police.
const CHAR_WIDTH = 0.56

/** Le libellé tient dans `room` pixels, sinon il est coupé par « … ». */
export function fitLabel(label: string, room: number, font: number): string {
  const max = Math.floor(room / (font * CHAR_WIDTH))
  if (label.length <= max) return label
  return max <= 1 ? '' : `${label.slice(0, max - 1).trimEnd()}…`
}

/** Le libellé d'une tâche sur autant de lignes que sa hauteur le permet, coupé par
 * « … » sur la dernière s'il est encore trop long. */
export function wrapLabel(label: string, width: number, height: number, font: number): string[] {
  const max = Math.floor(width / (font * CHAR_WIDTH))
  const room = Math.max(1, Math.floor(height / (font * 1.2)))
  const lines: string[] = []
  let current = ''
  for (const word of label.split(/\s+/).filter(Boolean)) {
    const next = current ? `${current} ${word}` : word
    if (next.length <= max || !current) current = next
    else {
      lines.push(current)
      current = word
    }
  }
  if (current) lines.push(current)
  // Le reste, plus long qu'une ligne, finit coupé sur la dernière ligne permise.
  const kept = lines.length > room ? [...lines.slice(0, room - 1), lines.slice(room - 1).join(' ')] : lines
  return kept.map((l) => fitLabel(l, width, font))
}
