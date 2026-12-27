import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useSearchParams } from 'react-router'
import { IconLink } from '../components/IconButton'
import { safeNext } from '../safeNext'

// Retour à l'endroit d'origine (ticket 0a5b6031, epic « Documentation »). Gael : « Il faut
// que l'expérience utilisateur (la flèche de retour en haut à gauche) nous ramène au bon
// endroit. » — « Oui l'origine mais aussi la vue. Si j'avais fait un filtre dans la liste
// des documents, quand je reviens j'ai les mêmes. »
//
// Le principe, générique : un écran qui en ouvre un autre lui donne **son adresse
// complète** — chemin et paramètres, donc sa vue (filtres, sélection, dépliage) — dans le
// paramètre `retour`. L'écran ouvert montre alors « ← d'où l'on vient » ; sans ce
// paramètre (ouvert depuis son menu), il garde son retour habituel. Tout est dans l'URL :
// un rechargement ou un lien partagé retrouve la même origine. Une origine peut elle-même
// porter une origine : les retours s'enchaînent.
//
// Pour brancher un écran : `OriginLink` (ou `withOrigin`) sur les liens qui en sortent,
// sa vue dans ses paramètres d'URL, et sur l'écran ouvert `OriginBack` en haut à gauche —
// ou `BackLink` à la place de son bouton de retour, s'il en a déjà un.

/** Le paramètre d'URL qui porte l'adresse d'origine. */
export const ORIGIN_PARAM = 'retour'

/** Les écrans d'où l'on part, par préfixe d'adresse : le nom affiché sur le retour. Un
 *  écran absent d'ici reste une origine valable, nommée « Retour ». */
const ORIGIN_LABELS: { prefix: string; label: string }[] = [
  { prefix: '/documentation', label: 'navDocumentation' },
  { prefix: '/themes', label: 'navThemes' },
]

/**
 * L'origine, si c'est une adresse de l'application : un chemin qui commence par un seul
 * `/`. Tout le reste (autre site, adresse sans schéma, barre oblique inversée, caractère de
 * contrôle) est écarté : le retour ne mène jamais hors de l'application. Même règle que le
 * retour après la connexion (`safeNext`) : un navigateur retire tabulations et sauts de
 * ligne d'une adresse, `/\t/example.org` deviendrait `//example.org` (ticket D22).
 */
export function safeOrigin(value: string | null | undefined): string | null {
  return safeNext(value)
}

/** `to`, avec l'adresse à laquelle revenir. Sans origine valable : `to`, inchangé. */
export function withOrigin(to: string, origin: string | null | undefined): string {
  const safe = safeOrigin(origin)
  if (!safe) return to
  const cut = to.indexOf('#')
  const base = cut < 0 ? to : to.slice(0, cut)
  const hash = cut < 0 ? '' : to.slice(cut)
  return `${base}${base.includes('?') ? '&' : '?'}${ORIGIN_PARAM}=${encodeURIComponent(safe)}${hash}`
}

/** La clé du libellé d'une origine, d'après son chemin ; null : un écran sans nom ici. */
export function originLabelKey(origin: string): string | null {
  const path = origin.split(/[?#]/)[0]
  const found = ORIGIN_LABELS.find((o) => path === o.prefix || path.startsWith(`${o.prefix}/`))
  return found ? found.label : null
}

/** L'adresse de l'écran où l'on est, vue comprise : l'origine à donner à ce qu'il ouvre. */
export function useHere(): string {
  const location = useLocation()
  return location.pathname + location.search
}

export interface Origin {
  /** Où revenir : chemin et paramètres de l'écran d'origine. */
  to: string
  /** Le nom de l'écran d'origine. */
  label: string
}

/** L'origine de l'écran où l'on est, lue dans l'URL ; null s'il est ouvert depuis son menu. */
export function useOrigin(): Origin | null {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const to = safeOrigin(params.get(ORIGIN_PARAM))
  if (!to) return null
  const key = originLabelKey(to)
  return { to, label: key ? t(key) : t('originBackLabel') }
}

/** Un lien vers un autre écran, qui retient d'où l'on part (l'écran où l'on est, sa vue). */
export function OriginLink({ to, ...props }: Omit<ComponentProps<typeof Link>, 'to'> & { to: string }) {
  return <Link to={withOrigin(to, useHere())} {...props} />
}

/**
 * Le retour à l'origine, à poser en haut à gauche d'un écran. Rien quand l'écran est
 * ouvert depuis son menu : son retour habituel reste seul.
 */
export function OriginBack() {
  const { t } = useTranslation()
  const origin = useOrigin()
  if (!origin) return null
  return (
    <Link to={origin.to} className="btn btn-sm origin-back" title={t('originBackTitle', { label: origin.label })}>
      {t('originBackTo', { label: origin.label })}
    </Link>
  )
}

/**
 * Le bouton de retour d'un écran qui en a déjà un (« ← Diagrammes ») : ouvert d'ailleurs, il
 * ramène à l'origine ; ouvert depuis son menu, il reste ce qu'il était (`to`, `children`).
 */
export function BackLink({
  to,
  className = 'btn',
  children,
  icon,
  shortcut,
}: {
  to: string
  className?: string
  children: ReactNode
  /** Le retour en icône (ticket fe227f74) : le nom accessible reste le texte du lien, `shortcut`
   * s'ajoute à l'infobulle. */
  icon?: { label: string }
  shortcut?: string
}) {
  const { t } = useTranslation()
  const origin = useOrigin()
  const target = origin?.to ?? to
  const name = origin ? t('originBackTo', { label: origin.label }) : (icon?.label ?? '')
  const tip = origin ? t('originBackTitle', { label: origin.label }) : icon?.label
  if (icon) {
    return (
      <IconLink to={target} icon="left" label={name} tooltip={shortcut ? `${tip} (${shortcut})` : tip} />
    )
  }
  if (!origin) {
    return (
      <Link to={to} className={className}>
        {children}
      </Link>
    )
  }
  return (
    <Link to={origin.to} className={className} title={t('originBackTitle', { label: origin.label })}>
      {t('originBackTo', { label: origin.label })}
    </Link>
  )
}
