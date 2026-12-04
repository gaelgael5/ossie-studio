import type { ReactNode } from 'react'
import type { ThemeReference } from '../apiClient'
import { OriginLink } from '../navigation/origin'
import { themeElementPath } from './paths'

/**
 * Le lien d'un thème vers l'écran propre d'un élément (ticket eae7f3df) : le **seul**
 * composant qui en pose, toujours d'après `themeElementPath`. Le lien retient d'où l'on
 * vient (`OriginLink`, ticket 0a5b6031) : l'écran ouvert ramène au thème, avec sa vue
 * (filtre, répertoires repliés). Une référence qui ne mène nulle part (type inconnu) reste
 * un simple texte.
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
    <OriginLink to={to} className={className}>
      {children}
    </OriginLink>
  )
}
