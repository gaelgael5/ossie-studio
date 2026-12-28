import { useMemo, useState } from 'react'
import type { SetStateAction } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { SignupConfigs, TeamSpaceAccess } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { useFormEdits } from '../formEdits'
import { useUnsaved } from '../referentiels/unsaved'

// Ouverte dans les Réglages (`/reglages?section=…`) : changer de section, c'est quitter
// l'écran, même sur le même chemin.
const SETTINGS_SECTION = ['section']

// Section « Configurations d'inscription » de la page Inscriptions (epic 0b93ce3a, ticket
// 572f1c2e ; remplace les règles « domaine → équipe » et « Domaines permis »). Gael,
// 05/12/2026 : « on commence par faire "ajouter" une config d'inscription. spécifier les
// noms de domaines qui matchent avec cette config. si pas de nom de domaine c est qu il n'y
// a pas de restriction sur la population. puis on précise l'équipe dans laquelle on place
// les nouveaux arrivants. si pas dans une équipe alors on applique un profil. »
// Puis (05/12/2026) : « il faut ajouter une assignation automatique à une team non
// obligatoire. s'il n'y en a pas il ne voit rien. » — équipe et profil sont facultatifs ;
// une configuration sans l'un ni l'autre accepte l'arrivant, qui ne voit rien.
// La section a son propre bouton d'enregistrement (sa propre route) ; la liste entière part.

type Row = { domains: string; team_id: string; profile_id: string }

function rowsOf(data: SignupConfigs): Row[] {
  return data.configs.map((c) => ({
    domains: c.domains.join(', '),
    team_id: c.team_id ?? '',
    profile_id: c.profile_id ?? '',
  }))
}

// Séparateurs admis à la saisie : virgule, point-virgule, espace, retour à la ligne. Le
// serveur range (minuscules, sans « @ ») et refuse un domaine invalide en le citant.
function domainsOf(value: string): string[] {
  return value.split(/[\s,;]+/).filter(Boolean)
}

export function SignupConfigsSection({ readOnly }: { readOnly: boolean }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ['signup-configs'], queryFn: api.getSignupConfigs })
  const data = query.data
  // La saisie est gardée à part de la lecture (`useFormEdits`, cause commune n° 4) : une
  // relecture au retour sur la fenêtre rafraîchit les équipes et les profils proposés sans
  // effacer des lignes modifiées et non enregistrées (ticket C14).
  const read = useMemo(() => ({ rows: data ? rowsOf(data) : [] }), [data])
  const form = useFormEdits(read)
  const rows = data ? form.values.rows : null
  const setRows = (value: SetStateAction<Row[]>) => form.set('rows', value)
  const dirty = form.dirty
  const [notice, setNotice] = useState('')
  const save = useMutation({
    mutationFn: async () => {
      const sent = form.sending()
      const list = sent.rows ?? read.rows
      const saved = await api.saveSignupConfigs(
        list.map((r) => ({
          domains: domainsOf(r.domains),
          // Une équipe OU un profil : le profil choisi avant de prendre une équipe n'est pas envoyé.
          team_id: r.team_id || null,
          profile_id: r.team_id ? null : r.profile_id || null,
        })),
      )
      return { saved, sent }
    },
    onSuccess: ({ saved, sent }) => {
      queryClient.setQueryData(['signup-configs'], saved)
      // La lecture porte désormais la valeur rangée par le serveur (minuscules, sans « @ »).
      form.settle(sent)
      setNotice(t('signupConfigsSaved'))
    },
  })
  // Garde de sortie (ticket 2) : le fournisseur est celui de la page Inscriptions.
  useUnsaved(
    'signup-configs',
    {
      label: t('signupConfigsSection'),
      dirty: !readOnly && !!data && dirty,
      saveable: true,
      leaveParams: SETTINGS_SECTION,
    },
    () => save.mutateAsync(),
    form.discard,
  )
  const change = (index: number, patch: Partial<Row>) =>
    setRows((list) => list.map((r, i) => (i === index ? { ...r, ...patch } : r)))
  const accessOf = (teamId: string): TeamSpaceAccess[] =>
    data?.teams.find((team) => team.id === teamId)?.spaces ?? []
  const writesOf = (profileId: string): string[] =>
    data?.profiles.find((p) => p.id === profileId)?.space_writes ?? []
  const errors = query.error ? errorMessages(t, query.error) : save.error ? errorMessages(t, save.error) : []
  // L'effet d'ensemble de ce qui est ENREGISTRÉ (pas de la saisie en cours) : sans
  // configuration, aucune contrainte ; sans configuration sans domaine, les autres domaines
  // sont refusés.
  const saved = data?.configs ?? []
  const restricted = saved.length > 0 && saved.every((c) => c.domains.length > 0)

  return (
    <section className="panel stack" aria-label={t('signupConfigsSection')}>
      <div className="panel-head">
        <h2 className="carto-detail-title">{t('signupConfigsSection')}</h2>
        {!readOnly && rows ? (
          <button
            type="button"
            className="btn"
            onClick={() => setRows((list) => [...list, { domains: '', team_id: '', profile_id: '' }])}
          >
            {t('signupConfigsAdd')}
          </button>
        ) : null}
      </div>
      <p className="muted small">{t('signupConfigsIntro')}</p>
      <ErrorList messages={errors} />
      {notice && !save.error && !dirty ? <p role="status" className="info-note">{notice}</p> : null}
      {data && saved.length === 0 ? <div className="empty-note">{t('signupConfigsEmpty')}</div> : null}
      {restricted ? (
        <p className="carto-model-warn small" role="note">
          {t('signupConfigsRestricted')}
        </p>
      ) : null}
      {rows && data && rows.length > 0 ? (
        <ul className="list-plain stack">
          {rows.map((row, index) => {
            const access = accessOf(row.team_id)
            return (
              <li key={index} className="panel stack stack-tight" data-testid="signup-config">
                <div className="form-grid">
                  <div className="field">
                    <label className="field-label" htmlFor={`signup-config-domains-${index}`}>
                      {t('signupConfigsDomains')}
                    </label>
                    <input
                      id={`signup-config-domains-${index}`}
                      className="input"
                      placeholder="exemple.fr, filiale.exemple.fr"
                      value={row.domains}
                      disabled={readOnly}
                      onChange={(e) => change(index, { domains: e.target.value })}
                    />
                    <span className="field-hint">
                      {domainsOf(row.domains).length === 0 ? t('signupConfigsAllHint') : t('signupConfigsDomainsHint')}
                    </span>
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor={`signup-config-team-${index}`}>
                      {t('signupConfigsTeam')}
                    </label>
                    <select
                      id={`signup-config-team-${index}`}
                      className="select"
                      value={row.team_id}
                      disabled={readOnly}
                      onChange={(e) => change(index, { team_id: e.target.value })}
                    >
                      <option value="">{t('signupConfigsTeamNone')}</option>
                      {data.teams.map((team) => (
                        <option key={team.id} value={team.id}>
                          {team.label ?? team.name}
                        </option>
                      ))}
                    </select>
                    {row.team_id ? (
                      <span className="field-hint">{t('profileGlobalTeam')}</span>
                    ) : null}
                    {row.team_id ? (
                      <span className="field-hint">
                        {access.length > 0
                          ? t('domainRulesGives', {
                              access: access.map((a) => t('domainRulesAccess', { space: a.space, profile: a.profile })).join(', '),
                            })
                          : t('domainRulesGivesNothing')}
                      </span>
                    ) : !row.profile_id ? (
                      <span className="field-hint">{t('signupConfigsNoTeamHint')}</span>
                    ) : null}
                  </div>
                  {!row.team_id ? (
                    <div className="field">
                      <label className="field-label" htmlFor={`signup-config-profile-${index}`}>
                        {t('signupConfigsProfile')}
                      </label>
                      <select
                        id={`signup-config-profile-${index}`}
                        className="select"
                        value={row.profile_id}
                        disabled={readOnly}
                        onChange={(e) => change(index, { profile_id: e.target.value })}
                      >
                        <option value="">{t('signupConfigsProfileNone')}</option>
                        {data.profiles.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.name}
                          </option>
                        ))}
                      </select>
                      <span className="field-hint">{t('signupConfigsProfileHint')}</span>
                      <span className="field-hint">{t('profileGlobalSignup')}</span>
                      {writesOf(row.profile_id).length > 0 ? (
                        <p className="carto-model-warn small" role="note">
                          {t('profileSpaceWritesWarn', { caps: writesOf(row.profile_id).join(', ') })}
                        </p>
                      ) : null}
                    </div>
                  ) : null}
                </div>
                {!readOnly ? (
                  <div className="row">
                    <button
                      type="button"
                      className="btn btn-sm"
                      aria-label={t('signupConfigsRemoveFor', { domains: row.domains || t('signupConfigsAll') })}
                      onClick={() => setRows((list) => list.filter((_, i) => i !== index))}
                    >
                      {t('domainRulesRemove')}
                    </button>
                  </div>
                ) : null}
              </li>
            )
          })}
        </ul>
      ) : null}
      {!readOnly && rows && data && (dirty || rows.length > 0) ? (
        <div className="row">
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={save.isPending}
            busyText={t('mailSaveBusy')}
            disabled={!dirty}
            onClick={() => {
              setNotice('')
              save.mutate()
            }}
          >
            {t('signupConfigsSave')}
          </BusyButton>
          {dirty ? (
            <button type="button" className="btn" onClick={form.discard}>
              {t('cancel')}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
