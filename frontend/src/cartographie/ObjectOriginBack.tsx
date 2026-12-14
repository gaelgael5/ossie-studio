import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import { BackLink, useOrigin } from '../navigation/origin'

// Le retour d'un écran ouvert depuis la fiche d'un objet de la cartographie (bug b2a1ef3b,
// Gael 14/12/2026 : « Le bouton pour revenir ne propose pas de revenir vers la page
// précédente »). Convention « Navigation : revenir là d'où l'on vient » : l'origine est dans
// l'URL (`retour`), avec la vue de la fiche. `ORIGIN_LABELS` ne nomme une origine que par
// préfixe ; le nom de l'objet vient donc de sa fiche, relue (le plus souvent déjà en cache,
// puisqu'on en vient) : un rechargement ou un lien partagé garde « ← <objet> ». Même forme
// que la fiche d'un flux ouverte depuis un objet : « ← <objet> ouverte depuis la fiche de
// l'objet ». Une autre origine reste celle de `BackLink` ; sans origine, le retour habituel.

const OBJECT_PAGE = /^\/cartographie\/objets\/([^/?#]+)\/([^/?#]+)\/?(?:[?#]|$)/

/** L'objet (`type/CLÉ`) dont `origin` est la fiche ; null pour toute autre adresse. */
export function objectOfOrigin(origin: string): string | null {
  const found = OBJECT_PAGE.exec(origin)
  if (!found) return null
  try {
    return `${decodeURIComponent(found[1])}/${decodeURIComponent(found[2])}`
  } catch {
    return null
  }
}

export function ObjectOriginBack({
  spaceId,
  branchId,
  to,
  className = 'btn btn-sm',
  children,
}: {
  spaceId: string
  branchId: string
  /** Le retour habituel de l'écran, quand il n'a pas été ouvert depuis une fiche. */
  to: string
  className?: string
  children: ReactNode
}) {
  const { t } = useTranslation()
  const origin = useOrigin()
  const ref = origin ? objectOfOrigin(origin.to) : null
  // La même clé que la fiche de l'objet : la fiche d'où l'on vient est déjà en cache.
  const object = useQuery({
    queryKey: ['carto-object', spaceId, branchId, ref],
    queryFn: () => api.getCartoObject(spaceId, branchId, ref ?? ''),
    enabled: ref !== null,
  })
  if (!origin || ref === null) {
    return (
      <BackLink to={to} className={className}>
        {children}
      </BackLink>
    )
  }
  // Objet disparu ou en cours de lecture : sa clé, le retour mène toujours à sa fiche.
  const name = object.data?.name || ref.slice(ref.indexOf('/') + 1)
  return (
    <div className="row object-origin-back">
      <Link to={origin.to} className={className}>
        {`← ${name}`}
      </Link>
      <span className="muted small">{t('cartoOpenedFrom')}</span>
    </div>
  )
}
