import { useTranslation } from 'react-i18next'
import { RemarkIcon } from './RemarksPanel'
import { useRemarks } from './RemarksProvider'

/** Le badge de la fiche d'un objet (epic « Remarques », ticket 2) : le nombre de
 * remarques ouvertes de l'objet que la personne voit, toutes propriétés comprises ; un
 * clic ouvre l'onglet « Remarques ». Rien sans le droit, ni sans remarque ouverte, ni
 * quand l'objet regardé n'est pas celui de la fiche (`path`). */
export function RemarksBadge({ path }: { path: string | null | undefined }) {
  const { t } = useTranslation()
  const remarks = useRemarks()
  const count = remarks?.open.length ?? 0
  if (!remarks?.available || !path || remarks.target?.path !== path || count === 0) return null
  const text = t('remarksBadgeLabel', { count })
  return (
    <button type="button" className="badge remark-badge" aria-label={text} title={text} onClick={() => remarks.show(null)}>
      <RemarkIcon className="remark-badge-icon" />
      {count}
    </button>
  )
}
