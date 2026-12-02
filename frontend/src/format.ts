// Le formatage des nombres et des dates selon la culture de l'utilisateur (ticket
// 27392178) : un seul utilitaire, appuyé sur l'API `Intl`, pour les grilles et les
// listes (registre des rendus). Les valeurs enregistrées gardent le format du schéma
// (nombre JSON, date ISO) ; seuls l'affichage et la saisie suivent la culture.

/** Un nombre selon la culture : séparateur de milliers et virgule décimale, sans
 *  arrondi (toutes les décimales enregistrées). */
export function formatNumber(value: number, culture: string): string {
  return new Intl.NumberFormat(culture, { maximumFractionDigits: 20 }).format(value)
}

function separators(culture: string): { group: string; decimal: string } {
  const parts = new Intl.NumberFormat(culture).formatToParts(12345.6)
  return {
    group: parts.find((p) => p.type === 'group')?.value ?? ',',
    decimal: parts.find((p) => p.type === 'decimal')?.value ?? '.',
  }
}

/** Un nombre saisi dans la culture (« 1 250,75 » en fr-FR) ; null : illisible. Les
 *  espaces (dont insécables) et le séparateur de milliers sont ignorés ; le point est
 *  aussi accepté comme virgule décimale quand la culture n'en fait pas son séparateur
 *  de milliers. */
export function parseNumber(text: string, culture: string): number | null {
  const { group, decimal } = separators(culture)
  let clean = text.trim().replace(/[\s\u00a0\u202f]/g, '')
  if (group.trim()) clean = clean.split(group).join('')
  // L'apostrophe suisse s'écrit ' ou ’ selon les versions des données de culture.
  if (group === '’' || group === "'") clean = clean.replace(/['’]/g, '')
  if (decimal !== '.') clean = clean.replace(decimal, '.')
  if (!/^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(clean)) return null
  const value = Number(clean)
  return Number.isFinite(value) ? value : null
}

const DATE = /^(\d{4})-(\d{2})-(\d{2})$/

/** Une date ISO `AAAA-MM-JJ` en date courte de la culture (14/08/2026, 8/14/2026) ;
 *  null : date mal formée. */
export function formatDate(value: string, culture: string): string | null {
  const m = DATE.exec(value)
  if (!m) return null
  const [year, month, day] = [Number(m[1]), Number(m[2]), Number(m[3])]
  const date = new Date(year, month - 1, day)
  if (date.getFullYear() !== year || date.getMonth() !== month - 1 || date.getDate() !== day) return null
  return new Intl.DateTimeFormat(culture, { year: 'numeric', month: 'numeric', day: 'numeric' }).format(date)
}

/** Une date et heure ISO en date et heure courtes de la culture, dans le fuseau du
 *  navigateur ; null : illisible. */
export function formatDateTime(value: string, culture: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value)) return null
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return null
  return new Intl.DateTimeFormat(culture, { year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }).format(date)
}

/** Une valeur formatée avec son unité (ticket 8c442f92) : espace insécable entre valeur
 *  et unité (« 12 j », « $ 3,500 ») ; `%` après la valeur suit l'usage de la culture
 *  (collé en anglais, espacé en français). */
export function withUnit(text: string, unit: { texte?: unknown; position?: unknown } | undefined, culture: string): string {
  const label = typeof unit?.texte === 'string' ? unit.texte.trim() : ''
  if (!label) return text
  if (unit?.position === 'avant') return `${label}\u00a0${text}`
  if (label === '%') {
    const parts = new Intl.NumberFormat(culture, { style: 'percent' }).formatToParts(0.12)
    const at = parts.findIndex((p) => p.type === 'percentSign')
    const gap = at > 0 && parts[at - 1].type === 'literal' ? parts[at - 1].value : ''
    return `${text}${gap}%`
  }
  return `${text}\u00a0${label}`
}

/** Une date ou une date et heure ISO lue en date (minuit local pour une date seule) ;
 *  null : illisible. */
function dateOf(value: string): Date | null {
  const m = DATE.exec(value)
  if (m) {
    const [year, month, day] = [Number(m[1]), Number(m[2]), Number(m[3])]
    const date = new Date(year, month - 1, day)
    return date.getFullYear() === year && date.getMonth() === month - 1 && date.getDate() === day ? date : null
  }
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value)) return null
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

const DAY = 24 * 60 * 60 * 1000

/** La distance d'une date à aujourd'hui dans la culture (ticket e16e6698) : « aujourd'hui »,
 *  « hier », « il y a 5 jours », « il y a 3 mois », « dans 2 ans » — jours jusqu'à 30,
 *  mois jusqu'à 12, puis années ; avec la date exacte de la culture. null : illisible. */
export function relativeDate(value: string, culture: string, now: Date = new Date()): { text: string; exact: string } | null {
  const date = dateOf(value)
  if (!date) return null
  const start = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const days = Math.round((start(date) - start(now)) / DAY)
  const format = new Intl.RelativeTimeFormat(culture, { numeric: 'auto' })
  let text: string
  if (Math.abs(days) <= 30) text = format.format(days, 'day')
  else if (Math.abs(Math.round(days / 30.44)) <= 12) text = format.format(Math.round(days / 30.44), 'month')
  else text = format.format(Math.round(days / 365.25), 'year')
  const exact = DATE.test(value) ? formatDate(value, culture) : formatDateTime(value, culture)
  return { text, exact: exact ?? value }
}
