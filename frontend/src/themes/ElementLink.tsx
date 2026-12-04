import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import type { ThemeReference } from '../apiClient'
import { themeElementPath } from './paths'

/**
 * Le lien d'un thème vers l'écran propre d'un élément (ticket eae7f3df) : le **seul**
 * composant qui en pose, toujours d'après `themeElementPath`. Le « retour arrière » vers
 * le thème, avec sa vue, se branche donc ici et dans `themeElementPath`, nulle part
 * ailleurs. Une référence qui ne mène nulle part (type inconnu) reste un simple texte.
 */
export function ElementLink({
  reference,
  className,
  children,
}: {
  reference: ThemeReference
  className?: string
  children: ReactNode
}) {
  const to = themeElementPath(reference)
  if (to === null) return <span className={className}>{children}</span>
  return (
    <Link to={to} className={className}>
      {children}
    </Link>
  )
}
