import { createContext, useContext, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

/**
 * Page affichée DANS une autre (un réglage ouvert sous sa tuile, sur la page « Réglages »,
 * 04/12/2026) : ni fil d'Ariane, ni second titre de niveau 1, ni second `<main>`.
 */
export const EmbeddedPageContext = createContext(false)

/** Le conteneur d'une page : `<main>`, ou une simple section quand elle est intégrée. */
export function PageMain({ children }: { children: ReactNode }) {
  return useContext(EmbeddedPageContext) ? <div className="page-embedded">{children}</div> : <main>{children}</main>
}

/**
 * En-tête commun d'une page : fil d'Ariane, titre, sous-titre, et les actions
 * à droite. Les pages Gouvernance passent par GovernanceFrame, qui y ajoute
 * leurs onglets.
 */
export function PageHeader({
  breadcrumb,
  title,
  subtitle,
  actions,
}: {
  breadcrumb?: ReactNode
  title: ReactNode
  subtitle?: ReactNode
  actions?: ReactNode
}) {
  const embedded = useContext(EmbeddedPageContext)
  return (
    <div className="page-head">
      <div>
        {breadcrumb && !embedded ? <div className="breadcrumb">{breadcrumb}</div> : null}
        {embedded ? <h2 className="page-title">{title}</h2> : <h1 className="page-title">{title}</h1>}
        {subtitle ? <p className="page-sub">{subtitle}</p> : null}
      </div>
      {actions ? <div className="page-actions">{actions}</div> : null}
    </div>
  )
}

/** Fil d'Ariane des pages de réglages : retour à l'accueil, puis la rubrique. */
export function SettingsCrumb() {
  const { t } = useTranslation()
  return (
    <>
      <Link to="/">{t('home')}</Link> › <Link to="/reglages">{t('navSettings')}</Link>
    </>
  )
}
