import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { TeamItem } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { CreateButton, CreatePanel } from '../components/CreatePanel'
import { PageHeader, SettingsCrumb } from '../components/PageHeader'

export function TeamsPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [messages, setMessages] = useState<string[]>([])
  const pair = useLabelSlug()
  const [creating, setCreating] = useState(false)
  const openCreate = () => {
    setMessages([])
    setCreating(true)
  }
  const closeCreate = () => {
    setCreating(false)
    pair.reset()
  }

  const teams = useQuery({ queryKey: ['teams'], queryFn: api.listTeams })
  const profiles = useQuery({ queryKey: ['profiles'], queryFn: api.listProfiles })
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['teams'] })
  const onError = (err: unknown) => setMessages(errorMessages(t, err))

  const create = useMutation({
    mutationFn: () => api.createTeam(pair.label.trim(), pair.finalSlug),
    onSuccess: async () => {
      setMessages([])
      closeCreate()
      await invalidate()
    },
    onError,
  })
  const rename = useMutation({
    mutationFn: ({ teamId, name }: { teamId: string; name: string }) =>
      api.renameTeam(teamId, name),
    onSuccess: async () => {
      setMessages([])
      await invalidate()
    },
    onError,
  })
  const remove = useMutation({
    mutationFn: (teamId: string) => api.deleteTeam(teamId),
    onSuccess: async () => {
      setMessages([])
      await invalidate()
    },
    onError,
  })
  const setProfile = useMutation({
    mutationFn: ({ teamId, profileId }: { teamId: string; profileId: string | null }) =>
      api.setTeamProfile(teamId, profileId),
    onSuccess: async () => {
      setMessages([])
      await invalidate()
    },
    onError,
  })

  const teamList = teams.data?.teams ?? []
  const profileList = profiles.data?.profiles ?? []

  return (
    <main>
      <PageHeader
        breadcrumb={<SettingsCrumb />}
        title={t('teamsTitle')}
        subtitle={t('teamsIntro')}
        actions={
          <CreateButton open={creating} onOpen={openCreate}>
            {t('newTeamButton')}
          </CreateButton>
        }
      />
      <ErrorList messages={messages} />
      {creating ? (
        <div className="page-section">
          <CreatePanel title={t('teamsCreateTitle')} onCancel={closeCreate}>
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault()
                if (pair.label.trim()) create.mutate()
              }}
            >
              <LabelSlugFields
                idPrefix="team"
                state={pair}
                labelText={t('teamsCreatePlaceholder')}
                slugText={t('slugLabel')}
              />
              <div>
                <button type="submit" className="btn btn-primary" disabled={create.isPending || !pair.label.trim()}>
                  {t('teamsCreate')}
                </button>
              </div>
            </form>
          </CreatePanel>
        </div>
      ) : null}

      <div className="page-body stack">

        {teamList.length > 0 ? (
          <div className="panel table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('teamsColName')}</th>
                  <th>{t('teamsColProfile')}</th>
                  <th>{t('teamsColActions')}</th>
                </tr>
              </thead>
              <tbody>
                {teamList.map((team: TeamItem) => (
                  <tr key={team.id}>
                    <td>
                      {team.name}{' '}
                      {team.origin === 'oidc' ? (
                        <span className="pill" title={t('teamFromOidcHint')}>
                          {t('teamOidcBadge')}
                        </span>
                      ) : null}
                      <div className="mono muted small">{team.slug}</div>
                    </td>
                    <td>
                      <select
                        className="select"
                        value={team.profile_id ?? ''}
                        aria-label={t('teamsColProfile')}
                        onChange={(e) => {
                          setMessages([])
                          setProfile.mutate({ teamId: team.id, profileId: e.target.value || null })
                        }}
                      >
                        <option value="">{t('teamsProfileNone')}</option>
                        {profileList.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.name}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <div className="actions">
                        {/* Ticket 9b3c392d : le nom d'une équipe OIDC est la valeur du claim ;
                            renommée, ses membres la perdraient à leur connexion suivante. */}
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={team.origin === 'oidc'}
                          title={team.origin === 'oidc' ? t('teamsRenameOidcHint') : undefined}
                          onClick={() => {
                            setMessages([])
                            const name = window.prompt(t('teamsRenamePrompt'), team.name)?.trim()
                            if (name && name !== team.name) rename.mutate({ teamId: team.id, name })
                          }}
                        >
                          {t('teamsRename')}
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={() => {
                            setMessages([])
                            if (window.confirm(t('teamsConfirmDelete', { name: team.name }))) {
                              remove.mutate(team.id)
                            }
                          }}
                        >
                          {t('teamsDelete')}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty-note">{t('teamsEmpty')}</div>
        )}
      </div>
    </main>
  )
}
