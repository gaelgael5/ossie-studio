import type { MouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { KindEditProps, KindProps, PropertySettings, ValueKind } from './valueKinds'

// Les liens cliquables (epic « Property grid - Liens cliquables », ticket 06e46d8b) :
// une propriété texte réglée en « Lien (URL) » (`controle: {type: url, onglet}`), ou de
// `format: uri` (standard JSON Schema, sans réglage, nouvel onglet), s'affiche en lien
// « Ouvrir ↗ » dans les grilles et « ↗ » dans les listes, l'adresse complète en
// infobulle et dans le nom accessible.
//
// Sécurité (Gael, 01/12/2026) : seules les adresses `http` et `https` sont cliquables ;
// tout autre schéma (`javascript:`, `file:`, `data:`…) ou un texte qui n'est pas une
// adresse s'affiche en texte, avec une marque d'avertissement. Un nouvel onglet s'ouvre
// avec `rel="noopener noreferrer"`.

/** Une adresse web cliquable : http ou https, bien formée. */
export function isWebUrl(value: unknown): value is string {
  if (typeof value !== 'string' || !/^https?:\/\//i.test(value.trim())) return false
  try {
    const url = new URL(value.trim())
    return (url.protocol === 'http:' || url.protocol === 'https:') && url.hostname !== ''
  } catch {
    return false
  }
}

/** Le lien s'ouvre-t-il dans un nouvel onglet ? (défaut : oui) */
export function opensNewTab(settings: PropertySettings | undefined): boolean {
  const control = settings?.controle
  const tab = control && typeof control === 'object' ? (control as Record<string, unknown>).onglet : undefined
  return tab !== 'meme'
}

// Un clic sur le lien ne doit pas ouvrir l'édition de la ligne, ni le panneau d'une
// ligne de tableau.
const stop = (e: MouseEvent) => e.stopPropagation()

/** Le lien vers `url` : « Ouvrir ↗ » (ou « ↗ » en liste). */
export function OpenLink({ url, newTab, compact, label }: { url: string; newTab: boolean; compact?: boolean; label?: string }) {
  const { t } = useTranslation()
  return (
    <a
      className={`pv-link${compact ? ' compact' : ''}`}
      href={url}
      title={url}
      aria-label={t('pvLinkOpenOf', { url })}
      onClick={stop}
      {...(newTab ? { target: '_blank', rel: 'noopener noreferrer' } : {})}
    >
      {compact ? '↗' : (label ?? t('pvLinkOpen'))}
      {compact ? null : <span aria-hidden="true">{' ↗'}</span>}
    </a>
  )
}

/** Une valeur qui ne se clique pas : le texte, avec la raison en infobulle. */
export function NotALink({ text, reason }: { text: string; reason: string }) {
  return (
    <span className="pv-link-invalid" title={reason}>
      <span className="pv-link-warning" role="img" aria-label={reason}>
        !
      </span>
      {text}
    </span>
  )
}

function Grid({ value, settings }: KindProps) {
  const { t } = useTranslation()
  const text = String(value)
  return isWebUrl(text) ? <OpenLink url={text.trim()} newTab={opensNewTab(settings)} /> : <NotALink text={text} reason={t('pvLinkInvalid')} />
}

function Compact({ value, settings }: KindProps) {
  const { t } = useTranslation()
  if (value === undefined || value === null || value === '') return null
  const text = String(value)
  return isWebUrl(text) ? <OpenLink url={text.trim()} newTab={opensNewTab(settings)} compact /> : <NotALink text={text} reason={t('pvLinkInvalid')} />
}

/** Le champ texte ; une adresse qui ne sera pas cliquable est signalée dessous, sans
 *  bloquer l'enregistrement. */
function Edit({ value, label, onChange }: KindEditProps) {
  const { t } = useTranslation()
  const text = typeof value === 'string' ? value : ''
  return (
    <span className="stack pv-link-edit">
      <input
        className="input"
        type="url"
        aria-label={label}
        value={text}
        autoFocus
        spellCheck={false}
        onChange={(e) => onChange(e.target.value === '' ? undefined : e.target.value)}
      />
      {text && !isWebUrl(text) ? <span className="field-hint pv-link-hint">{t('pvLinkFormat')}</span> : null}
    </span>
  )
}

export const URL_KIND: ValueKind = { Grid, Compact, Edit, interactive: true }

// --- Lien par gabarit (ticket 04b3b489) --------------------------------------------------
// Gael : « un template d'URL de type `https://host.com/path1/{value}/page` », « toute
// valeur de l'objet `{$.field}` », chemins imbriqués possibles. Réglage
// `controle: {type: url_gabarit, gabarit, onglet}`. La valeur de la propriété reste
// affichée, suivie du lien ; chaque valeur insérée est encodée (composant d'URL). Un
// emplacement vide ou absent (ou une valeur qui n'est pas simple) : la valeur en texte,
// non cliquable, avec la raison en infobulle.

const PLACEHOLDER = /\{\$\.([^{}]*)\}/g
const PATH = /^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$/

/** Les chemins des emplacements d'un gabarit ; null : syntaxe invalide (même règle que
 *  le serveur). */
export function templatePaths(template: string): string[] | null {
  const paths = [...template.matchAll(PLACEHOLDER)].map((m) => m[1])
  if (paths.some((p) => !PATH.test(p))) return null
  const rest = template.replace(PLACEHOLDER, '')
  return rest.includes('{') || rest.includes('}') ? null : paths
}

export type Resolved = { url: string } | { missing: string; complex: boolean }

/** L'adresse d'un gabarit pour un objet : chaque `{$.chemin}` remplacé par sa valeur
 *  encodée ; sinon le premier chemin qui manque (ou qui n'est pas une valeur simple). */
export function resolveTemplate(template: string, record: Record<string, unknown>): Resolved {
  let missing: { missing: string; complex: boolean } | null = null
  const url = template.replace(PLACEHOLDER, (_whole, path: string) => {
    let value: unknown = record
    for (const part of path.split('.')) value = value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>)[part] : undefined
    if (value === undefined || value === null || value === '') {
      missing ??= { missing: `$.${path}`, complex: false }
      return ''
    }
    if (typeof value === 'object') {
      missing ??= { missing: `$.${path}`, complex: true }
      return ''
    }
    return encodeURIComponent(String(value))
  })
  return missing ?? { url }
}

export function templateOf(settings: PropertySettings | undefined): string | null {
  const control = settings?.controle
  const template = control && typeof control === 'object' ? (control as Record<string, unknown>).gabarit : undefined
  return typeof template === 'string' && template.trim() ? template : null
}

function TemplateLink({ value, settings, record, compact }: KindProps & { compact?: boolean }) {
  const { t } = useTranslation()
  if (value === undefined || value === null || value === '') return null
  const text = String(value)
  const template = templateOf(settings)
  const resolved = template ? resolveTemplate(template, record ?? {}) : null
  if (!resolved || !('url' in resolved) || !isWebUrl(resolved.url)) {
    const reason = resolved && 'missing' in resolved ? t(resolved.complex ? 'pvLinkComplex' : 'pvLinkIncomplete', { path: resolved.missing }) : t('pvLinkInvalid')
    return (
      <span className="pv-link-incomplete" title={reason}>
        {text}
      </span>
    )
  }
  return (
    <span className="pv-link-template">
      <span>{text}</span>
      <OpenLink url={resolved.url} newTab={opensNewTab(settings)} compact={compact} />
    </span>
  )
}

export const URL_TEMPLATE_KIND: ValueKind = {
  Grid: (props) => <TemplateLink {...props} />,
  Compact: (props) => <TemplateLink {...props} compact />,
  interactive: true,
  accepts: (_schema, settings) => templateOf(settings) !== null,
}
