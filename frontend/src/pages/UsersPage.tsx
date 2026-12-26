import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { api } from '../apiClient'
import type { UserItem } from '../apiClient'
import { useGlobalCan, useSession } from '../hooks'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { PageHeader, SettingsCrumb } from '../components/PageHeader'
import { AccountDeleteDialog } from '../components/AccountDeleteDialog'

const PAGE = 50

export function UsersPage() {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  // Profil, épingle et équipes d'un compte : toutes ces routes exigent `users:write`.
  const canWrite = useGlobalCan()('users:write')
  // Supprimer un compte : l'administrateur de l'instance seul (décision de Gael, 19/12/2026,
  // ticket 5f912462), jamais son propre compte. Le serveur le vérifie aussi.
  const session = useSession().data
  const canDelete = session?.is_admin === true
  const [deleting, setDeleting] = useState<UserItem | null>(null)
  const [params] = useSearchParams()
  const [messages, setMessages] = useState<string[]>([])
  const [q, setQ] = useState('')
  const [profileFilter, setProfileFilter] = useState(params.get('profile') ?? '')
  const [teamFilter, setTeamFilter] = useState('')
  const [offset, setOffset] = useState(0)

  const profiles = useQuery({ queryKey: ['profiles'], queryFn: api.listProfiles })
  const teams = useQuery({ queryKey: ['teams'], queryFn: api.listTeams })
  const users = useQuery({
    queryKey: ['users', q, profileFilter, teamFilter, offset],
    queryFn: () => api.searchUsers(q, profileFilter, teamFilter, PAGE, offset),
  })
  const invalidateUsers = () => queryClient.invalidateQueries({ queryKey: ['users'] })
  const onMutationError = (err: unknown) => setMessages(errorMessages(t, err))
  const assign = useMutation({
    mutationFn: ({ userId, profileId }: { userId: string; profileId: string }) =>
      api.assignUserProfile(userId, profileId),
    onSuccess: invalidateUsers,
    onError: onMutationError,
  })
  // Désactiver / réactiver un compte (ticket M2) : l'administrateur de l'instance seul,
  // jamais son propre compte, comme la suppression. Le serveur le vérifie aussi.
  const setDisabled = useMutation({
    mutationFn: ({ userId, disabled }: { userId: string; disabled: boolean }) =>
      api.setUserDisabled(userId, disabled),
    onSuccess: invalidateUsers,
    onError: onMutationError,
  })
  const removePin = useMutation({
    mutationFn: (userId: string) => api.removeUserPin(userId),
    onSuccess: invalidateUsers,
    onError: onMutationError,
  })
  const addTeam = useMutation({
    mutationFn: ({ userId, teamId }: { userId: string; teamId: string }) =>
      api.addUserTeam(userId, teamId),
    onSuccess: invalidateUsers,
    onError: onMutationError,
  })
  const removeTeam = useMutation({
    mutationFn: ({ userId, teamId }: { userId: string; teamId: string }) =>
      api.removeUserTeam(userId, teamId),
    onSuccess: invalidateUsers,
    onError: onMutationError,
  })
  const createAndAddTeam = useMutation({
    mutationFn: async ({ userId, name }: { userId: string; name: string }) => {
      // Nom déjà pris : rattachement silencieux à l'équipe existante (décision de Gael,
      // ticket acf2b3cc) ; la page Équipes, elle, reçoit le refus.
      const team = await api.createTeam(name, '', true)
      await api.addUserTeam(userId, team.id)
    },
    onError: onMutationError,
    // Relu aussi après un échec (ticket 6b4f9048) : deux appels sans transaction, l'équipe
    // a pu être créée avant que le rattachement échoue ; la page la montre pour qu'on la
    // choisisse au lieu d'en recréer une. La supprimer, ou une route qui fasse les deux en
    // une fois, sont des choix réservés à Gael.
    onSettled: async () => {
      await queryClient.invalidateQueries({ queryKey: ['teams'] })
      await invalidateUsers()
    },
  })

  const profileList = profiles.data?.profiles ?? []
  const teamList = teams.data?.teams ?? []
  const CREATE_TEAM = '__create__'
  const data = users.data
  const total = data?.total ?? 0
  // Ticket G4 : la dernière ligne d'une page a disparu (compte supprimé, ou sorti du filtre) ;
  // la page demandée est au-delà du total. On revient à la dernière page qui a des lignes,
  // sans repartir de la première ; « Aucun utilisateur. » reste pour un total nul.
  const lastOffset = total > 0 ? Math.floor((total - 1) / PAGE) * PAGE : 0
  const beyond = Boolean(data && data.users.length === 0 && offset > lastOffset)
  if (beyond) setOffset(lastOffset)
  const formatDate = (iso: string | null) =>
    iso ? new Intl.DateTimeFormat(i18n.resolvedLanguage, { dateStyle: 'medium' }).format(new Date(iso)) : '—'

  return (
    <main>
      <PageHeader breadcrumb={<SettingsCrumb />} title={t('usersTitle')} subtitle={t('usersIntro')} />
      {/* Le profil personnel vaut dans tous les espaces, en plus des rattachements. */}
      <p className="info-note small" role="note">
        {t('profileGlobalUser')}
      </p>
      <ErrorList messages={users.error ? [...messages, ...errorMessages(t, users.error)] : messages} />

      <div className="page-body stack">
        <div className="toolbar">
          <div className="field">
            <label className="field-label" htmlFor="q">
              {t('userSearchLabel')}
            </label>
            <input
              id="q"
              className="input"
              value={q}
              onChange={(e) => {
                setOffset(0)
                setQ(e.target.value)
              }}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="pf">
              {t('userProfileFilterLabel')}
            </label>
            <select
              id="pf"
              className="select"
              value={profileFilter}
              onChange={(e) => {
                setOffset(0)
                setProfileFilter(e.target.value)
              }}
            >
              <option value="">{t('allProfiles')}</option>
              {profileList.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label className="field-label" htmlFor="tf">
              {t('userTeamFilterLabel')}
            </label>
            <select
              id="tf"
              className="select"
              value={teamFilter}
              onChange={(e) => {
                setOffset(0)
                setTeamFilter(e.target.value)
              }}
            >
              <option value="">{t('allTeams')}</option>
              {teamList.map((team) => (
                <option key={team.id} value={team.id}>
                  {team.label ?? team.name}
                </option>
              ))}
            </select>
          </div>
        </div>

        {data && data.users.length > 0 ? (
          <>
            <div className="panel table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>{t('colName')}</th>
                    <th>{t('colType')}</th>
                    <th>{t('colLastLogin')}</th>
                    <th title={t('profileGlobalColumn')}>{t('colProfile')}</th>
                    <th>{t('colTeam')}</th>
                    {canDelete ? <th>{t('colActions')}</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {data.users.map((u) => (
                    <tr key={u.id}>
                      <td>
                        {u.display_name ? `${u.display_name} — ` : ''}
                        {u.email}
                        {u.disabled_at ? (
                          <>
                            {' '}
                            <span className="pill" title={t('userDisabledHint', { date: formatDate(u.disabled_at) })}>
                              {t('userDisabledBadge')}
                            </span>
                          </>
                        ) : null}
                      </td>
                      <td>{u.is_oidc ? t('accountOidc') : t('accountLocal')}</td>
                      <td>{formatDate(u.last_login_at)}</td>
                      <td>
                        {/* La marque sous la liste : sur une même ligne, elle écrase la liste. */}
                        <div className="stack stack-tight">
                          {!canWrite ? (
                            <span>{u.profile_name ?? '—'}</span>
                          ) : (
                          <select
                            className="select"
                            aria-label={t('userProfileAria', { name: u.display_name || u.email })}
                            value={u.profile_id ?? ''}
                            onChange={(e) => {
                              setMessages([])
                              assign.mutate({ userId: u.id, profileId: e.target.value })
                            }}
                          >
                            {u.profile_id === null ? <option value="">—</option> : null}
                            {profileList.map((p) => (
                              <option key={p.id} value={p.id}>
                                {p.name}
                              </option>
                            ))}
                          </select>
                          )}
                          {u.profile_pinned ? (
                            <div className="row">
                              <span className="pill" title={t('pinnedHint')}>
                                {t('pinnedBadge')}
                              </span>
                              {canWrite ? (
                                <button type="button" className="btn btn-sm" onClick={() => removePin.mutate(u.id)}>
                                  {t('removePin')}
                                </button>
                              ) : null}
                            </div>
                          ) : null}
                        </div>
                      </td>
                      <td>
                        <div className="stack stack-tight">
                          {u.teams.length > 0 ? (
                            <ul className="list-plain stack stack-tight">
                              {u.teams.map((team) => (
                                <li key={team.id} className="row">
                                  {team.label ?? team.name}
                                  {team.origin === 'oidc' ? (
                                    <span className="pill" title={t('teamFromOidcHint')}>
                                      {t('teamOidcBadge')}
                                    </span>
                                  ) : team.origin === 'domain' ? (
                                    // Posé à la création du compte par une règle de domaine (ticket 462a6bf1).
                                    <span className="pill" title={t('teamDomainHint')}>
                                      {t('teamDomainBadge')}
                                    </span>
                                  ) : (
                                    <span className="pill" title={t('teamManualHint')}>
                                      {t('teamManualBadge')}
                                    </span>
                                  )}
                                  {canWrite ? (
                                    <button
                                      type="button"
                                      className="btn btn-sm"
                                      onClick={() => {
                                        setMessages([])
                                        removeTeam.mutate({ userId: u.id, teamId: team.id })
                                      }}
                                    >
                                      {t('teamRemove')}
                                    </button>
                                  ) : null}
                                </li>
                              ))}
                            </ul>
                          ) : (
                            <span className="muted">—</span>
                          )}
                          {u.space_rights.map((r) => (
                            <span key={`${r.space_id}-${r.team_name}`} className="muted small">
                              {t('userSpaceRight', { space: r.space_name, profile: r.profile_name, team: r.team_name })}
                            </span>
                          ))}
                          {(u.space_personal_rights ?? []).map((r) => (
                            <span key={`${r.space_id}-${r.right}`} className="muted small">
                              {t('userSpacePersonalRight', {
                                space: r.space_name,
                                right: t(`spaceRightLabel.${r.right.split(':')[1] ?? r.right}`, { defaultValue: r.right }),
                              })}
                            </span>
                          ))}
                          {canWrite ? (
                          <select
                            className="select"
                            value=""
                            aria-label={t('teamAdd')}
                            onChange={(e) => {
                              setMessages([])
                              const value = e.target.value
                              if (value === CREATE_TEAM) {
                                const name = window.prompt(t('createTeamPrompt'))?.trim()
                                if (name) createAndAddTeam.mutate({ userId: u.id, name })
                                return
                              }
                              if (value) addTeam.mutate({ userId: u.id, teamId: value })
                            }}
                          >
                            <option value="">{t('teamAdd')}</option>
                            {teamList
                              .filter((team) => !u.teams.some((ut) => ut.id === team.id))
                              .map((team) => (
                                <option key={team.id} value={team.id}>
                                  {team.label ?? team.name}
                                </option>
                              ))}
                            <option value={CREATE_TEAM}>{t('createTeamOption')}</option>
                          </select>
                          ) : null}
                        </div>
                      </td>
                      {canDelete ? (
                        <td>
                          {u.email !== session?.user?.email ? (
                            <div className="row">
                              {u.disabled_at ? (
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  aria-label={t('userEnableAria', { name: u.display_name || u.email })}
                                  disabled={setDisabled.isPending}
                                  onClick={() => {
                                    setMessages([])
                                    setDisabled.mutate({ userId: u.id, disabled: false })
                                  }}
                                >
                                  {t('userEnable')}
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  aria-label={t('userDisableAria', { name: u.display_name || u.email })}
                                  disabled={setDisabled.isPending}
                                  onClick={() => {
                                    setMessages([])
                                    if (window.confirm(t('userDisableConfirm', { name: u.display_name || u.email }))) {
                                      setDisabled.mutate({ userId: u.id, disabled: true })
                                    }
                                  }}
                                >
                                  {t('userDisable')}
                                </button>
                              )}
                              <button
                                type="button"
                                className="btn btn-sm btn-danger"
                                aria-label={t('userDeleteAria', { name: u.display_name || u.email })}
                                onClick={() => {
                                  setMessages([])
                                  setDeleting(u)
                                }}
                              >
                                {t('userDelete')}
                              </button>
                            </div>
                          ) : null}
                        </td>
                      ) : null}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="row">
              <button
                type="button"
                className="btn"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE))}
              >
                {t('previous')}
              </button>
              <button
                type="button"
                className="btn"
                disabled={offset + PAGE >= total}
                onClick={() => setOffset(offset + PAGE)}
              >
                {t('next')}
              </button>
              <span className="muted">{t('usersTotal', { count: total })}</span>
            </div>
          </>
        ) : !beyond ? (
          <div className="empty-note">{t('noUsers')}</div>
        ) : null}
      </div>
      {deleting ? (
        <AccountDeleteDialog user={deleting} onClose={() => setDeleting(null)} onDeleted={invalidateUsers} />
      ) : null}
    </main>
  )
}
