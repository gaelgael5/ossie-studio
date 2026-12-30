import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { draftQuery } from '../components/DraftBar'
import { MY_REMARKS_PATH, unreadRemarksQuery } from '../remarks/inbox'

/** Ce qui attend la personne : ses modifications à publier dans l'espace regardé, et ses
 * remarques non lues (tous espaces, comme l'enveloppe du bandeau). Une ligne par compte, et
 * seulement s'il y a quelque chose : ni « 0 », ni ligne pour un compte pas encore lu ou
 * illisible. */
export function WaitingWork({
  spaceId,
  branchId,
  canReadRemarks,
}: {
  spaceId: string
  /** La branche regardée de cet espace ; null : pas encore connue, ou aucune. */
  branchId: string | null
  canReadRemarks: boolean
}) {
  const { t } = useTranslation()
  const draft = useQuery({ ...draftQuery(spaceId, branchId as string), enabled: branchId !== null })
  const unread = useQuery({ ...unreadRemarksQuery, enabled: canReadRemarks })
  const changes = branchId === null ? 0 : (draft.data?.count ?? 0)
  const remarks = canReadRemarks ? (unread.data?.count ?? 0) : 0
  if (changes === 0 && remarks === 0) return null
  return (
    <section className="panel home-waiting">
      {changes > 0 ? (
        <div className="home-waiting-line">
          <span>{t('homeDraft', { count: changes })}</span>
          <Link className="btn btn-primary" to={`/spaces/${spaceId}/branches/${branchId}/publish`}>
            {t('draftPublishLink')}
          </Link>
        </div>
      ) : null}
      {remarks > 0 ? (
        <div className="home-waiting-line">
          <span>{t('remarksUnreadBadge', { count: remarks })}</span>
          <Link className="btn" to={MY_REMARKS_PATH}>
            {t('homeSeeRemarks')}
          </Link>
        </div>
      ) : null}
    </section>
  )
}
