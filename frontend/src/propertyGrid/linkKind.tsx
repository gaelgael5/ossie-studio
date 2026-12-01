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
