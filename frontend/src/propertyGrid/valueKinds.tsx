import type { ComponentType } from 'react'
import { useTranslation } from 'react-i18next'
import { type Control, type Schema, controlOf, controlTypeOf, enumLabel, enumOf, itemsOf, scaleOf } from './controls'
import { SVG_PATH_KIND } from './svgPathKind'
import { GAUGE_KIND } from './gaugeKind'
import { DISPLAY_KIND } from './display'
import { formatDate, formatDateTime, formatNumber, relativeDate, withUnit } from '../format'
import { URL_KIND, URL_TEMPLATE_KIND } from './linkKind'
import { EMAIL_KIND } from './emailKind'

// Le registre des rendus de valeurs (ticket 5b64404c, epic « Property grid - Socle des
// affichages de propriété »). Gael (01/12/2026) : « c'est toute l'application », et
// « l'affichage de la liste ne se fait pas dans une propertygrid mais dans une liste ».
// Un même genre de valeur s'affiche de façon cohérente partout.
//
// Le genre d'une valeur se détermine dans cet ordre : le contrôle réglé dans le fichier
// d'extension du schéma (`proprietes.<nom>.controle`), sinon son affichage par valeur
// (`proprietes.<nom>.affichage`), sinon le `format` du JSON Schema (s'il est enregistré),
// sinon le contrôle déduit du schéma (type, énumération, bornes).
// Chaque genre a deux rendus : « grille » (property grids : fiche d'un objet, inspecteur,
// panneau de valeur d'un référentiel) et « compact » (listes et tableaux : une ligne,
// hauteur fixe, détail en infobulle) ; il peut fournir son propre champ d'édition.
// Les contrôles à venir (jauge, badges, liens, unités, dates…) s'enregistrent ici au lieu
// d'écrire un rendu propre à un écran. Genre inconnu : le texte, sans erreur.

/** Les réglages d'affichage d'une propriété (section `proprietes` du fichier d'extension). */
export type PropertySettings = Record<string, unknown>

export interface KindProps {
  schema: Schema
  value: unknown
  settings?: PropertySettings
  /** L'objet entier (ses propriétés, et dans la carto sa clé, son nom…), pour un rendu qui
   *  emploie d'autres valeurs que la sienne (gabarit de lien, ticket 04b3b489). */
  record?: Record<string, unknown>
}

export interface KindEditProps extends KindProps {
  label: string
  /** La propriété est obligatoire : pas de bouton pour effacer la valeur. */
  required?: boolean
  onChange: (next: unknown) => void
  /** Referme la ligne (un choix fait d'un geste, comme les contrôles discrets). */
  onDone?: () => void
}

export interface ValueKind {
  /** Le rendu dans une property grid (valeur non vide). */
  Grid: ComponentType<KindProps>
  /** Le rendu dans une liste ou un tableau : une ligne, détail en infobulle. */
  Compact: ComponentType<KindProps>
  /** Le champ d'édition dans une property grid ; absent : celui du contrôle déduit. */
  Edit?: ComponentType<KindEditProps>
  /** Le genre ne vaut que si ses réglages conviennent (une jauge demande une échelle) ;
   *  sinon on passe au suivant (format, puis contrôle déduit). Absent : toujours. */
  accepts?: (schema: Schema | undefined, settings: PropertySettings | undefined) => boolean
  /** Le rendu grille montre lui-même une valeur vide (traits gris de la jauge) ;
   *  absent : la grille affiche son tiret. */
  showsEmpty?: boolean
  /** Le rendu contient un élément actif (un lien) : la grille ne l'enveloppe pas dans le
   *  bouton d'édition de la ligne, un bouton « Modifier » est mis à côté. */
  interactive?: boolean
}

const REGISTRY = new Map<string, ValueKind>()
/** Le genre de l'affichage par valeur (réglage `affichage`, ticket 1341837e). */
const DISPLAY = 'affichage'

/** Enregistre (ou remplace) le rendu d'un genre. */
export function registerKind(key: string, kind: ValueKind): void {
  REGISTRY.set(key, kind)
}

/** Retire un genre (tests). */
export function unregisterKind(key: string): void {
  REGISTRY.delete(key)
}

function usable(key: unknown, schema: Schema | undefined, settings: PropertySettings | undefined): key is string {
  if (typeof key !== 'string') return false
  const kind = REGISTRY.get(key)
  return kind !== undefined && (kind.accepts?.(schema, settings) ?? true)
}

/** Le genre d'une valeur : contrôle réglé, sinon affichage par valeur réglé, sinon format
 * enregistré, sinon contrôle déduit du schéma. */
export function kindKeyOf(schema: Schema | undefined, settings?: PropertySettings): string {
  const control = controlTypeOf(settings)
  if (usable(control, schema, settings)) return control
  if (settings?.affichage !== undefined && usable(DISPLAY, schema, settings)) return DISPLAY
  const format = schema?.format
  if (usable(format, schema, settings)) return format
  return controlOf(schema)
}

/** Le rendu d'un genre ; inconnu : le texte. */
export function kindOf(schema: Schema | undefined, settings?: PropertySettings): ValueKind {
  return REGISTRY.get(kindKeyOf(schema, settings)) ?? TEXT
}

/** La valeur dans une property grid, selon son genre. */
export function GridValue({ schema, value, settings, record }: KindProps) {
  const Kind = kindOf(schema, settings).Grid
  return <Kind schema={schema} value={value} settings={settings} record={record} />
}

/** La valeur dans une liste ou un tableau, selon son genre. */
export function CompactValue({ schema, value, settings, record }: KindProps) {
  const Kind = kindOf(schema, settings).Compact
  return <Kind schema={schema} value={value} settings={settings} record={record} />
}

// --- Genres de départ : les rendus d'avant le registre, à l'identique -------------------

/** Le texte d'une valeur dans une liste (rendu compact des genres de départ). */
export function plainText(value: unknown): string {
  if (value === undefined || value === null) return ''
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  return String(value)
}

function PlainCompact({ value }: KindProps) {
  return <>{plainText(value)}</>
}

/** Une valeur illisible pour son genre : la valeur brute, avec une marque
 *  d'avertissement, sans erreur. */
function Unreadable({ text, reason }: { text: string; reason: string }) {
  return (
    <span className="pv-unreadable" title={reason}>
      <span className="pv-link-warning" role="img" aria-label={reason}>
        !
      </span>
      {text}
    </span>
  )
}

// Nombres et dates selon la culture de l'utilisateur (ticket 27392178) : séparateurs de
// la culture, toutes les décimales ; date courte ; date et heure dans le fuseau du
// navigateur. Une date mal formée : la valeur brute avec un avertissement.

/** L'unité réglée d'une propriété numérique (`proprietes.<nom>.unite`, ticket 8c442f92). */
function unitOf(settings: PropertySettings | undefined): { texte?: unknown; position?: unknown } | undefined {
  const unit = settings?.unite
  return unit && typeof unit === 'object' ? (unit as { texte?: unknown; position?: unknown }) : undefined
}

function NumberView({ value, settings }: KindProps) {
  const { i18n } = useTranslation()
  if (typeof value !== 'number') return <>{plainText(value)}</>
  return <>{withUnit(formatNumber(value, i18n.language), unitOf(settings), i18n.language)}</>
}

function DateView({ value }: KindProps) {
  const { t, i18n } = useTranslation()
  if (value === undefined || value === null || value === '') return null
  const shown = formatDate(String(value), i18n.language)
  return shown === null ? <Unreadable text={String(value)} reason={t('pvDateInvalid')} /> : <>{shown}</>
}

function DateTimeView({ value }: KindProps) {
  const { t, i18n } = useTranslation()
  if (value === undefined || value === null || value === '') return null
  const shown = formatDateTime(String(value), i18n.language)
  return shown === null ? <Unreadable text={String(value)} reason={t('pvDateInvalid')} /> : <>{shown}</>
}

function SwitchGrid({ value }: KindProps) {
  const { t } = useTranslation()
  return value ? <span>{t('pgYes')}</span> : <span className="pg-empty">{t('pgNo')}</span>
}

function EnumGrid({ schema, value }: KindProps) {
  return <span>{enumLabel(schema, value)}</span>
}

function ScaleGrid({ schema, value, settings }: KindProps) {
  const { i18n } = useTranslation()
  const range = scaleOf(schema)
  const n = Number(value)
  return (
    <span className="pg-scale-view">
      <span className="pg-scale" aria-hidden="true">
        {range
          ? Array.from({ length: range.max - range.min + 1 }, (_, i) => (
              <span key={i} className={`pg-scale-step${range.min + i <= n ? ' filled' : ''}`} />
            ))
          : null}
      </span>
      <span>{withUnit(`${n} / ${range?.max ?? n}`, unitOf(settings), i18n.language)}</span>
    </span>
  )
}

function ChipsGrid({ schema, value }: KindProps) {
  const list = Array.isArray(value) ? value : []
  const items = itemsOf(schema)
  return (
    <span className="pg-chips">
      {list.map((item, i) => (
        <span key={i} className="pg-tag">
          {enumOf(items) ? enumLabel(items, item) : String(item)}
        </span>
      ))}
    </span>
  )
}

function ColorGrid({ value }: KindProps) {
  return (
    <span className="pg-color-view">
      <span className="pg-swatch" style={{ background: String(value) }} />
      <span className="mono">{String(value)}</span>
    </span>
  )
}

/** Une date en relatif (contrôle `date_relative`, ticket e16e6698) : la distance à
 *  aujourd'hui dans la culture, la date exacte en infobulle et dans le nom accessible ;
 *  identique en grille et en liste. Pas de couleur selon l'échéance (décision de Gael). */
function RelativeDateView({ value }: KindProps) {
  const { t, i18n } = useTranslation()
  if (value === undefined || value === null || value === '') return null
  const shown = relativeDate(String(value), i18n.language)
  if (!shown) return <Unreadable text={String(value)} reason={t('pvDateInvalid')} />
  return (
    <time className="pv-relative-date" dateTime={String(value)} title={shown.exact} aria-label={`${shown.text} (${shown.exact})`}>
      {shown.text}
    </time>
  )
}

function LongGrid({ value }: KindProps) {
  return <span className="pg-long">{String(value)}</span>
}

function TextGrid({ value }: KindProps) {
  if (typeof value === 'object') return <span className="mono">{JSON.stringify(value)}</span>
  return <span>{String(value)}</span>
}

const TEXT: ValueKind = { Grid: TextGrid, Compact: PlainCompact }

const BUILT_IN: [Control, ValueKind][] = [
  ['switch', { Grid: SwitchGrid, Compact: PlainCompact }],
  ['segmented', { Grid: EnumGrid, Compact: PlainCompact }],
  ['select', { Grid: EnumGrid, Compact: PlainCompact }],
  ['scale', { Grid: ScaleGrid, Compact: PlainCompact }],
  ['chips', { Grid: ChipsGrid, Compact: PlainCompact }],
  ['color', { Grid: ColorGrid, Compact: PlainCompact }],
  ['date', { Grid: DateView, Compact: DateView }],
  ['datetime', { Grid: DateTimeView, Compact: DateTimeView }],
  ['textarea', { Grid: LongGrid, Compact: PlainCompact }],
  ['number', { Grid: NumberView, Compact: NumberView }],
  ['text', TEXT],
  ['object', TEXT],
  ['objectList', TEXT],
  ['unknown', TEXT],
]

for (const [key, kind] of BUILT_IN) registerKind(key, kind)

export { controlTypeOf }

// Genres ajoutés par les epics « Property grid » : déclenchés par un `format` du schéma
// ou un contrôle réglé dans le fichier d'extension.
registerKind('svg-path', SVG_PATH_KIND)
registerKind('jauge', GAUGE_KIND)
registerKind(DISPLAY, DISPLAY_KIND)
// Lien cliquable (ticket 06e46d8b) : réglé (`controle: url`) ou `format: uri` standard.
registerKind('url', URL_KIND)
registerKind('uri', URL_KIND)
// Lien par gabarit (ticket 04b3b489) : `{$.chemin}` remplacé par les valeurs de l'objet.
registerKind('url_gabarit', URL_TEMPLATE_KIND)
// Date relative (ticket e16e6698) : réglée (`controle: date_relative`).
registerKind('date_relative', { Grid: RelativeDateView, Compact: RelativeDateView })
// E-mail en mailto (ticket 39c5e8f0) : réglé (`controle: email`) ou `format: email`.
registerKind('email', EMAIL_KIND)
