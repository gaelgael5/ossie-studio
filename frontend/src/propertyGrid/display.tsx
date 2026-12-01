import { type ReactNode, createContext, useContext, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ValueIcon } from '../components/ValueIcon'
import { contrast } from '../cartographie/tagPalette'
import { type Schema, enumLabel, isEmpty, itemsOf } from './controls'
import type { KindEditProps, KindProps, PropertySettings, ValueKind } from './valueKinds'

// L'affichage personnalisé par valeur (epic « Property grid - Badges colorés par valeur »,
// tickets 1341837e et 6baab99c ; reprise du ticket 65cacaec). Le réglage vit dans le
// fichier d'extension du schéma, `proprietes.<propriété>.affichage` : un rendu et une
// règle par valeur (icône du référentiel `icones`, couleur…). Il vaut pour toute
// propriété à valeurs connues — énumération, liste à valeurs énumérées, booléen, masque
// de bits — et, dans la cartographie, pour une propriété liée à un référentiel à clé
// simple. Trois rendus (Gael, 01/12/2026) :
//
// - `icone_texte` (défaut, rendu d'origine) : l'icône colorée devant le texte ;
// - `badge` : une pastille de la couleur réglée, le texte dedans (icône facultative) ;
// - `icone_badge` : la même pastille, l'icône devant le texte.
//
// Le texte d'une pastille est clair ou foncé selon sa couleur, pour un contraste d'au
// moins 4,5:1. Une valeur sans règle : pastille neutre ; hors de la liste : pastille
// neutre avec un avertissement. Plusieurs valeurs : une pastille par valeur. Le rendu
// s'enregistre dans le registre (genre `affichage`) : variante grille pour les property
// grids, variante compacte pour les listes (pastilles réduites sur une ligne, « +N »
// au-delà de la largeur, liste complète en infobulle) ; le champ d'édition montre les
// valeurs dans le rendu réglé.
//
// Les icônes : la réponse du serveur porte celles qu'emploient les affichages réglés
// (`icones`, {code: {label, svg}}) ; l'écran les met à disposition par `DisplayIcons`. Le
// tracé passe par l'attribut `d` d'un <path> (`ValueIcon`), jamais du HTML injecté.

export type Rendering = 'icone_texte' | 'badge' | 'icone_badge'
export const RENDERINGS: Rendering[] = ['icone_texte', 'badge', 'icone_badge']

export interface DisplayRule {
  icone?: string
  couleur?: string
  libelle?: string
  masquer?: boolean
}

export interface DisplayBit extends DisplayRule {
  bit: number
}

export interface DisplaySettings {
  rendu?: Rendering
  valeurs?: Record<string, DisplayRule>
  mode?: 'bits'
  bits?: DisplayBit[]
}

export interface DisplayIcon {
  label: string
  svg: string
}

const IconsContext = createContext<Record<string, DisplayIcon>>({})

/** Les icônes qu'emploient les affichages réglés, pour les rendus qu'elle entoure. */
export function DisplayIcons({ icons, children }: { icons: Record<string, DisplayIcon> | undefined; children: ReactNode }) {
  return <IconsContext.Provider value={icons ?? {}}>{children}</IconsContext.Provider>
}

export function useDisplayIcons(): Record<string, DisplayIcon> {
  return useContext(IconsContext)
}

/** L'affichage réglé dans les réglages d'une propriété ; null : aucun. */
export function displaySettingsOf(settings: PropertySettings | undefined): DisplaySettings | null {
  const display = settings?.affichage
  return display && typeof display === 'object' && !Array.isArray(display) ? (display as DisplaySettings) : null
}

export function renderingOf(display: DisplaySettings | null | undefined): Rendering {
  return display?.rendu && RENDERINGS.includes(display.rendu) ? display.rendu : 'icone_texte'
}

/** La forme texte d'une valeur, celle des clés de `valeurs` (`true` / `false` d'un booléen). */
export function valueText(value: unknown): string {
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  return String(value)
}

/** Les valeurs qu'un affichage peut régler, dans l'ordre du schéma ; null : la propriété
 *  n'a pas de valeurs connues par son schéma (même règle que le serveur). */
export function allowedValues(schema: Schema | undefined): string[] | null {
  if (Array.isArray(schema?.enum) && schema.enum.length > 0) return schema.enum.map(valueText)
  const items = itemsOf(schema)
  if (schema?.type === 'array' && Array.isArray(items?.enum) && items.enum.length > 0) return items.enum.map(valueText)
  if (schema?.type === 'boolean') return ['true', 'false']
  return null
}

// Les couleurs du texte d'une pastille : celles des tokens `--primary-fg`, `--text` et
// `--badge-black`.
const LIGHT_TEXT = '#ffffff'
const DARK_TEXT = '#0d1c26'
const BLACK_TEXT = '#000000'
const MIN_CONTRAST = 4.5

/** Le texte lisible sur une pastille de cette couleur : clair ou foncé, le plus contrasté
 *  des deux ; si aucun n'atteint 4,5:1 (couleurs moyennes), le noir pur, qui l'atteint
 *  toujours face au blanc (le meilleur des deux dépasse 4,58:1). */
export function badgeText(color: string): 'light' | 'dark' | 'black' {
  const light = contrast(color, LIGHT_TEXT)
  const dark = contrast(color, DARK_TEXT)
  if (Math.max(light, dark) >= MIN_CONTRAST) return light >= dark ? 'light' : 'dark'
  return contrast(color, BLACK_TEXT) >= light ? 'black' : 'light'
}

/** La couleur du texte d'une pastille (les mêmes valeurs que ses tokens). */
export function badgeTextColor(color: string): string {
  return { light: LIGHT_TEXT, dark: DARK_TEXT, black: BLACK_TEXT }[badgeText(color)]
}

const COLOR = /^#[0-9a-fA-F]{6}$/

/** Une pastille : de la couleur réglée (texte clair ou foncé), ou neutre. */
export function Badge({
  label,
  color,
  icon,
  warning,
  compact,
}: {
  label: string
  color?: string
  icon?: DisplayIcon
  warning?: string
  compact?: boolean
}) {
  const colored = color && COLOR.test(color) ? color : undefined
  const tone = colored ? ` text-${badgeText(colored)}` : ' neutral'
  return (
    <span
      className={`pv-badge${compact ? ' compact' : ''}${tone}`}
      // La couleur d'une valeur est une donnée réglée par l'utilisateur.
      style={colored ? { background: colored } : undefined}
    >
      {warning ? (
        <span className="pv-badge-warning" role="img" aria-label={warning} title={warning}>
          !
        </span>
      ) : null}
      {icon ? <ValueIcon svg={icon.svg} color="currentColor" label={icon.label} size={compact ? 12 : 14} /> : null}
      <span className="pv-badge-label">{label}</span>
    </span>
  )
}

/** Une valeur dans le rendu réglé ; null : rien à afficher (`masquer`). */
function OneValue({
  schema,
  value,
  display,
  compact,
}: {
  schema: Schema | undefined
  value: unknown
  display: DisplaySettings
  compact?: boolean
}) {
  const { t } = useTranslation()
  const icons = useDisplayIcons()
  const text = valueText(value)
  const rule = display.valeurs?.[text]
  if (rule?.masquer) return null
  // Un booléen sans libellé réglé : « Vrai » / « Faux » (ticket 586cb202).
  const label = rule?.libelle ?? (typeof value === 'boolean' ? t(value ? 'pvTrue' : 'pvFalse') : enumLabel(schema, value))
  const icon = rule?.icone ? icons[rule.icone] : undefined
  const rendering = renderingOf(display)
  if (rendering === 'icone_texte') {
    if (!icon || !rule?.couleur) return <span className="pv-display-text">{label}</span>
    return (
      <span className={`carto-value-shown pv-display${compact ? ' compact' : ''}`}>
        <ValueIcon svg={icon.svg} color={rule.couleur} label={icon.label} size={compact ? 14 : 16} />
        {label}
      </span>
    )
  }
  const allowed = allowedValues(schema)
  const outside = allowed !== null && !allowed.includes(text)
  return (
    <Badge
      label={label}
      color={rule?.couleur}
      icon={rendering === 'icone_badge' ? icon : undefined}
      warning={outside ? t('pvBadgeOutside') : undefined}
      compact={compact}
    />
  )
}

/** Plusieurs valeurs sur une ligne : celles qui tiennent, puis « +N » ; la liste
 *  complète en infobulle. */
function CompactList({ values, schema, display }: { values: unknown[]; schema: Schema | undefined; display: DisplaySettings }) {
  const ref = useRef<HTMLSpanElement>(null)
  const [shown, setShown] = useState(values.length)
  const key = values.map(valueText).join('\u0000')
  const [measured, setMeasured] = useState(key)
  if (measured !== key) {
    setMeasured(key)
    setShown(values.length)
  }
  useLayoutEffect(() => {
    const el = ref.current
    if (el && shown > 1 && el.scrollWidth > el.clientWidth + 1) setShown((n) => n - 1)
  }, [shown, key])
  useLayoutEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(() => setShown(values.length))
    observer.observe(el)
    return () => observer.disconnect()
  }, [values.length])
  const rest = values.length - shown
  return (
    <span ref={ref} className="pv-display-list compact" title={values.map((v) => display.valeurs?.[valueText(v)]?.libelle ?? enumLabel(schema, v)).join(', ')}>
      {values.slice(0, shown).map((item, i) => (
        <OneValue key={i} schema={schema} value={item} display={display} compact />
      ))}
      {rest > 0 ? <span className="pv-badge compact neutral pv-badge-more">{`+${rest}`}</span> : null}
    </span>
  )
}

/** La valeur (ou chaque valeur d'une liste) dans le rendu réglé. */
export function DisplayValue({ schema, value, display, compact }: { schema: Schema | undefined; value: unknown; display: DisplaySettings; compact?: boolean }) {
  if (isEmpty(value)) return null
  if (Array.isArray(value)) {
    const items = itemsOf(schema)
    if (compact) return <CompactList values={value} schema={items} display={display} />
    return (
      <span className="pv-display-list">
        {value.map((item, i) => (
          <OneValue key={i} schema={items} value={item} display={display} />
        ))}
      </span>
    )
  }
  return <OneValue schema={schema} value={value} display={display} compact={compact} />
}

function Grid({ schema, value, settings }: KindProps) {
  const display = displaySettingsOf(settings)
  return display ? <DisplayValue schema={schema} value={value} display={display} /> : <span>{String(value)}</span>
}

function Compact({ schema, value, settings }: KindProps) {
  const display = displaySettingsOf(settings)
  return display ? <DisplayValue schema={schema} value={value} display={display} compact /> : <>{String(value ?? '')}</>
}

/** Le champ d'édition : les valeurs permises, chacune dans le rendu réglé ; un choix
 *  (ou plusieurs pour une liste). Un booléen garde sa case à cocher. */
function Edit({ schema, value, settings, label, required, onChange, onDone }: KindEditProps) {
  const { t } = useTranslation()
  const display = displaySettingsOf(settings) ?? {}
  if (schema?.type === 'boolean') {
    return (
      <label className="row pv-display-check">
        <input type="checkbox" aria-label={label} checked={value === true} onChange={(e) => onChange(e.target.checked)} autoFocus />
        <DisplayValue schema={schema} value={value === true} display={display} />
      </label>
    )
  }
  const multiple = schema?.type === 'array'
  const target = multiple ? itemsOf(schema) : schema
  const options = (Array.isArray(target?.enum) ? target.enum : []) as unknown[]
  const chosen = multiple ? (Array.isArray(value) ? value : []) : value
  const isChosen = (option: unknown) => (multiple ? (chosen as unknown[]).some((v) => valueText(v) === valueText(option)) : valueText(chosen) === valueText(option) && !isEmpty(chosen))
  const pick = (option: unknown) => {
    if (!multiple) {
      // Un choix simple se fait d'un geste : la ligne se referme, comme le sélecteur d'avant.
      onChange(option)
      onDone?.()
      return
    }
    const list = chosen as unknown[]
    const next = isChosen(option) ? list.filter((v) => valueText(v) !== valueText(option)) : [...list, option]
    onChange(next.length > 0 ? next : undefined)
  }
  return (
    <div role={multiple ? 'group' : 'radiogroup'} aria-label={label} className="pv-display-edit">
      {!multiple && !required ? (
        <button
          type="button"
          role="radio"
          aria-checked={isEmpty(value)}
          className={`pv-display-option${isEmpty(value) ? ' active' : ''}`}
          onClick={() => {
            onChange(undefined)
            onDone?.()
          }}
        >
          {t('pvDisplayNone')}
        </button>
      ) : null}
      {options.map((option) => (
        <button
          key={valueText(option)}
          type="button"
          role={multiple ? undefined : 'radio'}
          aria-checked={multiple ? undefined : isChosen(option)}
          aria-pressed={multiple ? isChosen(option) : undefined}
          aria-label={enumLabel(target, option)}
          className={`pv-display-option${isChosen(option) ? ' active' : ''}`}
          onClick={() => pick(option)}
        >
          <DisplayValue schema={target} value={option} display={{ ...display, valeurs: { ...display.valeurs, [valueText(option)]: { ...display.valeurs?.[valueText(option)], masquer: false } } }} />
        </button>
      ))}
    </div>
  )
}

/** Le genre `affichage` du registre : il vaut dès qu'un affichage est réglé pour une
 *  propriété à valeurs connues (énumération, liste, booléen) ; sinon le rendu suivant
 *  reprend. */
export const DISPLAY_KIND: ValueKind = {
  Grid,
  Compact,
  Edit,
  accepts: (schema, settings) => {
    const display = displaySettingsOf(settings)
    if (!display || display.mode === 'bits') return false
    return allowedValues(schema) !== null
  },
}
