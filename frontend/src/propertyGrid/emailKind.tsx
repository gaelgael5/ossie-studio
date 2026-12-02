import type { MouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { NotALink } from './linkKind'
import type { KindEditProps, KindProps, ValueKind } from './valueKinds'

// Le contrôle « E-mail » (epic « Property grid - Liens cliquables », ticket 39c5e8f0 ;
// Gael : « pour les mails il faut faire un mailto ») : une propriété texte réglée en
// e-mail (`controle: {type: email}`), ou de `format: email` (standard JSON Schema, sans
// réglage), affiche l'adresse cliquable en `mailto:`, en grille comme en liste. Plusieurs
// adresses séparées par `,` ou `;` : une adresse cliquable chacune. Ce qui n'a pas la
// forme d'une adresse : le texte, avec une marque d'avertissement.

const EMAIL = /^[^\s@,;<>"]+@[^\s@,;<>"]+\.[^\s@,;<>"]+$/

/** Une adresse e-mail plausible (forme `nom@domaine.ext`). */
export function isEmail(value: string): boolean {
  return EMAIL.test(value)
}

/** Les adresses d'une valeur, séparées par `,` ou `;`. */
export function emailsOf(value: unknown): string[] {
  return typeof value === 'string' ? value.split(/[,;]/).map((s) => s.trim()).filter(Boolean) : []
}

/** Le lien `mailto:` d'une adresse, ses deux parties encodées. */
export function mailtoOf(address: string): string {
  return `mailto:${address.split('@').map(encodeURIComponent).join('@')}`
}

const stop = (e: MouseEvent) => e.stopPropagation()

function Addresses({ value }: { value: unknown }) {
  const { t } = useTranslation()
  const addresses = emailsOf(value)
  if (addresses.length === 0) return null
  return (
    <span className="pv-emails">
      {addresses.map((address, i) =>
        isEmail(address) ? (
          <a key={i} className="pv-email" href={mailtoOf(address)} title={address} onClick={stop}>
            {address}
          </a>
        ) : (
          <NotALink key={i} text={address} reason={t('pvEmailInvalid')} />
        ),
      )}
    </span>
  )
}

function Grid({ value }: KindProps) {
  return <Addresses value={value} />
}

/** Le champ texte ; une adresse mal formée est signalée dessous, sans bloquer. */
function Edit({ value, label, onChange }: KindEditProps) {
  const { t } = useTranslation()
  const text = typeof value === 'string' ? value : ''
  const bad = emailsOf(text).some((a) => !isEmail(a))
  return (
    <span className="stack pv-link-edit">
      <input
        className="input"
        type="text"
        inputMode="email"
        aria-label={label}
        value={text}
        autoFocus
        spellCheck={false}
        onChange={(e) => onChange(e.target.value === '' ? undefined : e.target.value)}
      />
      {bad ? <span className="field-hint pv-link-hint">{t('pvEmailFormat')}</span> : null}
    </span>
  )
}

export const EMAIL_KIND: ValueKind = { Grid, Compact: Grid, Edit, interactive: true }
