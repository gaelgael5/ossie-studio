import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { useGlobalCan } from '../hooks'
import type { TeamItem } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { CreateButton, CreatePanel } from '../components/CreatePanel'
import { PageHeader, SettingsCrumb } from '../components/PageHeader'

/** Le libellé affiché ; le nom (valeur du claim) quand le serveur n'en rend pas. */
function shownName(team: TeamItem): string {
  return team.label || team.name
}

export function TeamsPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  // Deux droits distincts côté serveur : créer, renommer, supprimer une équipe = `users:write` ;
  // lui attacher un profil = `profiles:write`.
  const can = useGlobalCan()
  const canWriteTeams = can('users:write')
  const canSetProfile = can('profiles:write')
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
          canWriteTeams ? (
            <CreateButton open={creating} onOpen={openCreate}>
              {t('newTeamButton')}
            </CreateButton>
          ) : undefined
        }
      />
      <ErrorList messages={messages} />
      {creating && canWriteTeams ? (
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
        {/* Le profil d'une équipe n'est pas borné à un espace : un rattachement « Lecture »
            à un espace ne retire pas ce profil. Rien ne le disait à l'écran. */}
        <p className="info-note small" role="note">
          {t('profileGlobalTeam')}
        </p>

        {teamList.length > 0 ? (
          <div className="panel table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('teamsColName')}</th>
                  <th title={t('profileGlobalColumn')}>{t('teamsColProfile')}</th>
                  <th>{t('teamsColActions')}</th>
                </tr>
              </thead>
              <tbody>
                {teamList.map((team: TeamItem) => (
                  <tr key={team.id}>
                    <td>
                      {shownName(team)}{' '}
                      {team.origin === 'oidc' ? (
                        <span className="pill" title={t('teamFromOidcHint')}>
                          {t('teamOidcBadge')}
                        </span>
                      ) : null}
                      {shownName(team) !== team.name ? (
                        <div className="muted small">{t('teamsClaimValue', { name: team.name })}</div>
                      ) : null}
                      <div className="mono muted small">{team.slug}</div>
                    </td>
                    <td>
                      {!canSetProfile ? (
                        <span>{team.profile_name ?? t('teamsProfileNone')}</span>
                      ) : (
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
                      )}
                    </td>
                    <td>
                      {canWriteTeams ? (
                      <div className="actions">
                        {/* Décision de Gael (ticket 9b3c392d) : « on ne renomme pas un slug
                            juste le label ». Le serveur garde le nom (valeur du claim) d'une
                            équipe liée à l'annuaire et ne change que son libellé. */}
                        <button
                          type="button"
                          className="btn btn-sm"
                          title={team.origin === 'oidc' ? t('teamsRenameOidcHint', { name: team.name }) : undefined}
                          onClick={() => {
                            setMessages([])
                            const shown = shownName(team)
                            const name = window.prompt(t('teamsRenamePrompt'), shown)?.trim()
                            if (name && name !== shown) rename.mutate({ teamId: team.id, name })
                          }}
                        >
                          {t('teamsRename')}
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={() => {
                            setMessages([])
                            if (window.confirm(t('teamsConfirmDelete', { name: shownName(team) }))) {
                              remove.mutate(team.id)
                            }
                          }}
                        >
                          {t('teamsDelete')}
                        </button>
                      </div>
                      ) : null}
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
