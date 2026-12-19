import { Link, useHref } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { Icon } from './IconButton'

/**
 * Le bouton double qui ouvre une page (Gael, 18/12/2026 : « un bouton normalisé qui puisse
 * sur la gauche ouvrir la fiche dans le même onglet du navigateur et sur l'autre partie
 * ouvrir la fiche dans un autre onglet »). La partie gauche est un lien de l'application, la
 * droite un vrai lien `target="_blank"` : le navigateur garde ses gestes (clic du milieu,
 * « Copier l'adresse du lien »), et l'adresse tient compte de la base de l'application.
 *
 * `onOpen` : appelé à l'ouverture dans le même onglet (fermer le panneau qui le portait).
 */
export function OpenSplitLink({
  to,
  label,
  onOpen,
  className,
}: {
  to: string
  label: string
  onOpen?: () => void
  className?: string
}) {
  const { t } = useTranslation()
  const href = useHref(to)
  const tabLabel = t('openInNewTab', { label })
  return (
    <span className={['open-split', className ?? ''].filter(Boolean).join(' ')} role="group" aria-label={label}>
      <Link to={to} className="btn btn-sm open-split-main" onClick={onOpen}>
        {label}
      </Link>
      <a href={href} target="_blank" rel="noopener" className="btn btn-sm open-split-tab" aria-label={tabLabel} title={tabLabel}>
        <Icon name="new-tab" />
      </a>
    </span>
  )
}
