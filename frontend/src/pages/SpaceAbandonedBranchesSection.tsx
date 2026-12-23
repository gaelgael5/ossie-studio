import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { formatDateTime } from '../format'

// Plafond des branches lues avec leur dernier commit (`MAX_BRANCH_TIPS` côté serveur).
const MAX_BRANCHES = 100

// Les branches de publication abandonnées sur la forge (ticket 66f3d824, cadrage de Gael du
// 23/12/2026) : réservées à l'administrateur de l'espace (`spaces:admin`), que le serveur
// redemande à chaque appel. La liste est lue sur la forge à l'ouverture ; une forge en
// erreur s'affiche comme telle, jamais comme une liste vide.
export function SpaceAbandonedBranchesSection({ spaceId }: { spaceId: string }) {
  const { t, i18n } = useTranslation()
  const me = useQuery({ queryKey: ['space-me', spaceId], queryFn: () => api.mySpaceCapabilities(spaceId) })
  const canAdminister = (me.data?.capabilities ?? []).includes('spaces:admin')
  const list = useQuery({
    queryKey: ['abandoned-branches', spaceId],
    queryFn: () => api.listAbandonedBranches(spaceId),
    enabled: canAdminister,
    retry: false,
  })

  if (!canAdminister) return null
  const unknown = t('abandonedBranchesUnknownValue')
  const rows = list.data?.branches ?? []
  return (
    <section className="page-section">
      <div className="section-head">
        <h2 className="section-title">{t('abandonedBranchesTitle')}</h2>
      </div>
      <p className="muted">{t('abandonedBranchesIntro')}</p>
      {list.isError ? (
        <>
          <p className="muted">{t('abandonedBranchesForgeError')}</p>
          <ErrorList messages={errorMessages(t, list.error)} />
        </>
      ) : list.isSuccess && rows.length === 0 ? (
        <div className="empty-note">{t('abandonedBranchesEmpty')}</div>
      ) : rows.length > 0 ? (
        <div className="panel table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('abandonedBranchesColBranch')}</th>
                <th>{t('abandonedBranchesColCase')}</th>
                <th>{t('abandonedBranchesColDate')}</th>
                <th>{t('abandonedBranchesColCreator')}</th>
                <th>{t('abandonedBranchesColLinks')}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.branch}>
                  <td>
                    <code>{row.branch}</code>
                  </td>
                  <td>{t(`abandonedBranchesCase_${row.case}`)}</td>
                  <td>{(row.committed_at && formatDateTime(row.committed_at, i18n.language)) || unknown}</td>
                  <td>
                    {row.creator ?? unknown}
                    {row.creator && row.creator_source === 'forge' ? (
                      <span className="muted"> ({t('abandonedBranchesForgeAccount')})</span>
                    ) : null}
                  </td>
                  <td>
                    {row.branch_url ? (
                      <a href={row.branch_url} target="_blank" rel="noreferrer">
                        {t('abandonedBranchesLinkBranch')}
                      </a>
                    ) : null}
                    {row.branch_url && row.pr_url ? ' · ' : null}
                    {row.pr_url ? (
                      <a href={row.pr_url} target="_blank" rel="noreferrer">
                        {t('abandonedBranchesLinkPr')}
                      </a>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {list.data?.truncated ? <p className="muted">{t('abandonedBranchesTruncated', { count: MAX_BRANCHES })}</p> : null}
    </section>
  )
}
