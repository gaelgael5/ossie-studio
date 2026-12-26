// Les règles de format de la fiche, alignées sur celles du serveur (ticket D11).
//
// L'interpréteur de schémas de l'écran (@cfworker/json-schema) vérifie les formats qu'il
// connaît avec ses propres règles, plus strictes que celles du serveur : une valeur écrite
// par un import, un agent ou Git, que le serveur accepte, bloquait l'enregistrement de la
// fiche. Pour `date`, `date-time`, `uri` et `email`, l'écran reprend donc le verdict du
// serveur :
// - `date` et `date-time` : ceux des référentiels (`referentiels/values.py`, `_is_date` et
//   `_is_date_time`), qui lisent la valeur avec `fromisoformat` de Python ; les formes que
//   cette lecture accepte sont reprises ici (date du calendrier ou de semaine ISO, forme
//   étendue ou compacte, heure sans secondes ni fuseau, fraction, décalage) ;
// - `uri` et `email` : aucun des deux serveurs ne les vérifie, l'écran non plus.
// Le serveur de la cartographie ne vérifie aucun format : l'écran garde pour elle la règle
// des référentiels (une date impossible reste refusée), en attendant la décision de Gael.
// Le tableau partagé `formats.cases.json` est lu par les tests des deux côtés.

const DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]

function isLeap(year: number): boolean {
  return year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0)
}

function calendarDate(year: number, month: number, day: number): boolean {
  if (year < 1 || month < 1 || month > 12 || day < 1) return false
  return day <= (month === 2 && isLeap(year) ? 29 : DAYS[month - 1])
}

/** Le jour de la semaine du 1er janvier, 1 = lundi … 7 = dimanche. */
function firstWeekday(year: number): number {
  const day = new Date(Date.UTC(2000, 0, 1))
  day.setUTCFullYear(year)
  return day.getUTCDay() || 7
}

/** Une semaine ISO : la 53e n'existe que les années qui commencent un jeudi, ou un
 *  mercredi d'une année bissextile (règle de Python, `_isoweek_to_gregorian`). */
function isoWeek(year: number, week: number, day: number): boolean {
  if (year < 1 || day < 1 || day > 7) return false
  if (week >= 1 && week <= 52) return true
  if (week !== 53) return false
  const first = firstWeekday(year)
  return first === 4 || (first === 3 && isLeap(year))
}

const DATE_EXTENDED = /^(\d{4})-(\d{2})-(\d{2})$/
const DATE_BASIC = /^(\d{4})(\d{2})(\d{2})$/
const WEEK_EXTENDED = /^(\d{4})-W(\d{2})(?:-(\d))?$/
const WEEK_BASIC = /^(\d{4})W(\d{2})(\d)?$/

/** Une date lue comme `date.fromisoformat` (formes étendues et compactes). */
function isoDate(text: string): boolean {
  const ymd = DATE_EXTENDED.exec(text) ?? DATE_BASIC.exec(text)
  if (ymd) return calendarDate(Number(ymd[1]), Number(ymd[2]), Number(ymd[3]))
  const week = WEEK_EXTENDED.exec(text) ?? WEEK_BASIC.exec(text)
  if (week) return isoWeek(Number(week[1]), Number(week[2]), week[3] === undefined ? 1 : Number(week[3]))
  return false
}

// Une heure : HH, HH:MM, HH:MM:SS ou leurs formes compactes (HHMM, HHMMSS), puis une
// fraction facultative après le dernier élément (« . » ou « , »).
const CLOCK = /^(\d{2})(?::(\d{2})(?::(\d{2}))?|(\d{2})(\d{2})?)?(?:[.,]\d+)?$/

/** Heures, minutes, secondes d'une heure, ou null si elle est illisible. */
function clock(text: string): [number, number, number] | null {
  const m = CLOCK.exec(text)
  if (!m) return null
  const hour = Number(m[1])
  const minute = Number(m[2] ?? m[4] ?? 0)
  const second = Number(m[3] ?? m[5] ?? 0)
  return hour < 24 && minute < 60 && second < 60 ? [hour, minute, second] : null
}

/** Une date et heure lue comme `datetime.fromisoformat`, après le remplacement de `Z`
 *  par `+00:00`. `separators` : les caractères admis entre la date et l'heure. */
function isoDateTime(text: string, separators: string): boolean {
  const value = text.replace(/[Zz]/g, '+00:00')
  const at = [...separators].map((s) => value.indexOf(s)).filter((i) => i >= 0)
  if (at.length === 0) return false
  const split = Math.min(...at)
  if (!isoDate(value.slice(0, split))) return false
  const rest = value.slice(split + 1)
  const sign = rest.search(/[+-]/)
  const time = sign < 0 ? rest : rest.slice(0, sign)
  if (!clock(time)) return false
  if (sign < 0) return true
  const offset = clock(rest.slice(sign + 1))
  // Un décalage reste sous 24 heures.
  return offset !== null && offset[0] * 3600 + offset[1] * 60 + offset[2] < 86400
}

/** `date` : verdict du serveur des référentiels (`_is_date`). */
export function isDate(value: string): boolean {
  return value.length === 10 && isoDate(value)
}

/** `date-time` : verdict du serveur des référentiels (`_is_date_time`), qui exige un `T`
 *  entre la date et l'heure. Écart connu, laissé tel quel en attendant la décision de
 *  Gael (ticket D11) : l'écran accepte aussi une espace à la place du `T`, comme avant. */
export function isDateTime(value: string): boolean {
  return isoDateTime(value, 'Tt ')
}

/** Les règles de format de l'écran qui remplacent celles de l'interpréteur. */
export const SERVER_FORMATS: Record<string, (value: string) => boolean> = {
  date: isDate,
  'date-time': isDateTime,
  // Ni l'un ni l'autre serveur ne vérifie ces formats : l'écran les accepte tels quels.
  uri: () => true,
  email: () => true,
}
