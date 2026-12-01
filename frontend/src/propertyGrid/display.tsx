import { type ReactNode, createContext, useContext } from 'react'
import { ValueIcon } from '../components/ValueIcon'
import { type Schema, enumLabel, isEmpty, itemsOf } from './controls'
import type { KindProps, PropertySettings, ValueKind } from './valueKinds'

// L'affichage personnalisé par valeur (epic « Property grid - Badges colorés par valeur »,
// ticket 1341837e ; reprise du ticket 65cacaec). Le réglage vit dans le fichier
// d'extension du schéma, `proprietes.<propriété>.affichage` : un rendu et une règle par
// valeur (icône du référentiel `icones`, couleur…). Il vaut pour toute propriété à
// valeurs connues — énumération, liste à valeurs énumérées, booléen, masque de bits — et,
// dans la cartographie, pour une propriété liée à un référentiel à clé simple. Le rendu
// s'enregistre dans le registre (genre `affichage`) : variante grille pour les property
// grids, variante compacte pour les listes.
//
// Les icônes : la réponse du serveur porte celles qu'emploient les affichages réglés
// (`icones`, {code: {label, svg}}) ; l'écran les met à disposition des rendus par
// `DisplayIcons`. Le tracé passe par l'attribut `d` d'un <path> (`ValueIcon`), jamais du
// HTML injecté.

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

/** Une valeur dans le rendu « icône + texte » : l'icône réglée, dans sa couleur, devant le
 *  texte ; sans règle (ou icône disparue du référentiel), le texte seul. */
function IconText({ schema, value, display, compact }: { schema: Schema | undefined; value: unknown; display: DisplaySettings; compact?: boolean }) {
  const icons = useDisplayIcons()
  const rule = display.valeurs?.[valueText(value)]
  const label = rule?.libelle ?? enumLabel(schema, value)
  const icon = rule?.icone ? icons[rule.icone] : undefined
  if (!icon || !rule?.couleur) return <span className="pv-display-text">{label}</span>
  return (
    <span className={`carto-value-shown pv-display${compact ? ' compact' : ''}`}>
      <ValueIcon svg={icon.svg} color={rule.couleur} label={icon.label} size={compact ? 14 : 16} />
      {label}
    </span>
  )
}

/** La valeur (ou chaque valeur d'une liste) dans le rendu réglé. */
export function DisplayValue({ schema, value, display, compact }: { schema: Schema | undefined; value: unknown; display: DisplaySettings; compact?: boolean }) {
  if (isEmpty(value)) return null
  if (Array.isArray(value)) {
    const items = itemsOf(schema)
    return (
      <span className={`pv-display-list${compact ? ' compact' : ''}`} title={compact ? value.map(String).join(', ') : undefined}>
        {value.map((item, i) => (
          <IconText key={i} schema={items} value={item} display={display} compact={compact} />
        ))}
      </span>
    )
  }
  return <IconText schema={schema} value={value} display={display} compact={compact} />
}

function Grid({ schema, value, settings }: KindProps) {
  const display = displaySettingsOf(settings)
  return display ? <DisplayValue schema={schema} value={value} display={display} /> : <span>{String(value)}</span>
}

function Compact({ schema, value, settings }: KindProps) {
  const display = displaySettingsOf(settings)
  return display ? <DisplayValue schema={schema} value={value} display={display} compact /> : <>{String(value ?? '')}</>
}

/** Le genre `affichage` du registre : il vaut dès qu'un affichage est réglé pour une
 *  propriété à valeurs connues (énumération, liste, booléen) ; sinon le rendu suivant
 *  reprend. L'édition garde le champ du contrôle déduit. */
export const DISPLAY_KIND: ValueKind = {
  Grid,
  Compact,
  accepts: (schema, settings) => {
    const display = displaySettingsOf(settings)
    if (!display || display.mode === 'bits') return false
    return allowedValues(schema) !== null
  },
}
