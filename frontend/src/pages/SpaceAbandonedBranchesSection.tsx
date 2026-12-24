import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, type AbandonedBranch } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { formatDateTime } from '../format'

// Plafond des branches lues avec leur dernier commit (`MAX_BRANCH_TIPS` côté serveur).
const MAX_BRANCHES = 100

// Les branches de publication abandonnées sur la forge (ticket 66f3d824, cadrage de Gael du
// 23/12/2026) : réservées à l'administrateur de l'espace (`spaces:admin`), que le serveur
// redemande à chaque appel. La liste est lue sur la forge à l'ouverture ; une forge en
// erreur s'affiche comme telle, jamais comme une liste vide. Ticket 05058285 : « Supprimer »
// ferme la PR encore ouverte puis supprime la branche, avec le jeton personnel de
// l'administrateur qui agit (le serveur le choisit ; il refuse sans lui).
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
  const queryClient = useQueryClient()
  const [messages, setMessages] = useState<string[]>([])
  const [notice, setNotice] = useState('')
  const remove = useMutation({
    mutationFn: (branch: string) => api.deleteAbandonedBranch(spaceId, branch),
    onSuccess: async (result) => {
      setMessages([])
      setNotice(t('abandonedBranchesDeleted', { branch: result.branch }))
      await queryClient.invalidateQueries({ queryKey: ['abandoned-branches', spaceId] })
    },
    onError: (err: unknown) => {
      setNotice('')
      setMessages(errorMessages(t, err))
    },
  })
  const askDelete = (row: AbandonedBranch) => {
    const key = row.pr_url && row.case === 'author_gone' ? 'abandonedBranchesDeleteConfirmPr' : 'abandonedBranchesDeleteConfirm'
    if (window.confirm(t(key, { branch: row.branch }))) remove.mutate(row.branch)
  }

  if (!canAdminister) return null
  const unknown = t('abandonedBranchesUnknownValue')
  const rows = list.data?.branches ?? []
  return (
    <section className="page-section">
      <div className="section-head">
        <h2 className="section-title">{t('abandonedBranchesTitle')}</h2>
      </div>
      <p className="muted">{t('abandonedBranchesIntro')}</p>
      {notice ? <p className="notice">{notice}</p> : null}
      <ErrorList messages={messages} />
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
                <th />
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
                  <td>
                    <button
                      type="button"
                      className="btn btn-sm btn-danger"
                      aria-label={t('abandonedBranchesDeleteLabel', { branch: row.branch })}
                      disabled={remove.isPending}
                      onClick={() => askDelete(row)}
                    >
                      {t('abandonedBranchesDelete')}
                    </button>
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
