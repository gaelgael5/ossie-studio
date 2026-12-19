import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'

// Les deux droits tenus par personne sur un espace (décision de Gael, ticket 19a24032).
const RIGHTS = ['spaces:admin', 'spaces:delete'] as const

/** Clé de libellé d'un droit : « : » sépare l'espace de noms dans i18next, il ne peut pas
 * figurer dans une clé. */
const rightKey = (right: string) => `spaceRightLabel.${right.split(':')[1] ?? right}`

// Administrateurs de l'espace et droit de le supprimer (décision de Gael, ticket
// 19a24032) : seuls l'administrateur global et un administrateur de l'espace les
// accordent — la section n'apparaît qu'avec `spaces:admin` sur l'espace, que le serveur
// redemande à chaque appel. Ce n'est pas `profiles:write` (équipes de l'espace, plus bas).
export function SpaceRightsSection({ spaceId }: { spaceId: string }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [messages, setMessages] = useState<string[]>([])
  const [email, setEmail] = useState('')
  const [right, setRight] = useState<string>(RIGHTS[0])

  const me = useQuery({ queryKey: ['space-me', spaceId], queryFn: () => api.mySpaceCapabilities(spaceId) })
  const canAdminister = (me.data?.capabilities ?? []).includes('spaces:admin')
  const rights = useQuery({
    queryKey: ['space-rights', spaceId],
    queryFn: () => api.listSpaceRights(spaceId),
    enabled: canAdminister,
  })
  // Un droit accordé ou retiré change aussi ce que voit la personne elle-même (liste des
  // espaces, « Supprimer ») : les deux sont relus.
  const invalidate = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['space-rights', spaceId] }),
      queryClient.invalidateQueries({ queryKey: ['space-me', spaceId] }),
      queryClient.invalidateQueries({ queryKey: ['spaces'] }),
    ])
  const onError = (err: unknown) => setMessages(errorMessages(t, err))

  const grant = useMutation({
    mutationFn: () => api.grantSpaceRight(spaceId, email.trim(), right),
    onSuccess: async () => {
      setEmail('')
      await invalidate()
    },
    onError,
  })
  const revoke = useMutation({
    mutationFn: (target: { userId: string; right: string }) => api.revokeSpaceRight(spaceId, target.userId, target.right),
    onSuccess: invalidate,
    onError,
  })

  if (!canAdminister) return null
  const rows = rights.data?.rights ?? []
  // Un espace garde toujours un administrateur nommé (ticket 3e06da82) : le retrait du
  // dernier est désactivé ici, et le serveur le refuse de toute façon (`space_last_admin`).
  const lastAdmin = rows.filter((row) => row.rights.includes('spaces:admin')).length === 1
  return (
    <section className="page-section">
      <div className="section-head">
        <h2 className="section-title">{t('spaceRightsTitle')}</h2>
      </div>
      <p className="muted">{t('spaceRightsIntro')}</p>
      <ErrorList messages={messages} />
      {rows.length > 0 ? (
        <div className="panel table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('spaceRightsColPerson')}</th>
                <th>{t('spaceRightsColRights')}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.user_id}>
                  <td>
                    {row.email}
                    {row.display_name ? <div className="muted small">{row.display_name}</div> : null}
                  </td>
                  <td>
                    <div className="actions">
                      {row.rights.map((held) => {
                        const locked = lastAdmin && held === 'spaces:admin'
                        return (
                          <span key={held} className="pill">
                            {t(rightKey(held))}{' '}
                            <button
                              type="button"
                              className="btn btn-sm"
                              aria-label={t('spaceRightRevokeNamed', { right: t(rightKey(held)), who: row.email })}
                              title={locked ? t('spaceRightsLastAdmin') : undefined}
                              disabled={revoke.isPending || locked}
                              onClick={() => {
                                setMessages([])
                                revoke.mutate({ userId: row.user_id, right: held })
                              }}
                            >
                              {t('spaceTeamDetach')}
                            </button>
                          </span>
                        )
                      })}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {lastAdmin ? <p className="muted small">{t('spaceRightsLastAdmin')}</p> : null}
        </div>
      ) : (
        <div className="empty-note">{t('spaceRightsEmpty')}</div>
      )}
      <form
        className="panel panel-form row"
        onSubmit={(e) => {
          e.preventDefault()
          setMessages([])
          grant.mutate()
        }}
      >
        <input
          className="input"
          type="email"
          aria-label={t('spaceRightsEmail')}
          placeholder={t('spaceRightsEmail')}
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <select className="select" aria-label={t('spaceRightsRight')} value={right} onChange={(e) => setRight(e.target.value)}>
          {RIGHTS.map((r) => (
            <option key={r} value={r}>
              {t(rightKey(r))}
            </option>
          ))}
        </select>
        <button type="submit" className="btn btn-primary" disabled={!email.trim() || grant.isPending}>
          {t('spaceRightsGrant')}
        </button>
      </form>
    </section>
  )
}
