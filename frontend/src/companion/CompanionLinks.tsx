import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../apiClient'
import type { MyCompanion, UsableAgentProfile } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { COMPANION_PERSONALIZATION_PATH } from './personalization/paths'

// Section « Compagnons » de la page personnelle (ticket 97a9e0c6 ; Gael : « chacun
// vient avec sa licence. L'agent a les droits que l'utilisateur laissera dans la
// partie profil. Il choisit. »). On relie SON compte GitHub (navigation vers GitHub,
// retour ici avec un message), on choisit le profil agent accordé, on délie.

const QUERY_KEY = ['my-companions']

export function CompanionLinks() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const mine = useQuery({ queryKey: QUERY_KEY, queryFn: api.getMyCompanions })
  const companions = mine.data?.companions ?? []
  if (companions.length === 0) return null
  // Retour du flux OAuth : message lu une fois dans l'adresse, puis retiré de l'adresse.
  const linked = params.get('companion_linked')
  const failed = params.get('companion_error')
  const dismiss = () => setParams({}, { replace: true })
  return (
    <section className="page-section stack" aria-label={t('companionLinksTitle')}>
      <div className="section-head">
        <h2 className="section-title">{t('companionLinksTitle')}</h2>
        {/* Rôle et consignes du compagnon : une page à côté (ticket 89ec7140). */}
        <Link to={COMPANION_PERSONALIZATION_PATH} className="btn btn-sm">
          {t('companionPersonalizeLink')}
        </Link>
      </div>
      <p className="muted small">{t('companionLinksIntro')}</p>
      {linked ? (
        <p role="status" className="info-note">
          {t('companionLinkedNotice', { login: params.get('login') ?? '' })}{' '}
          <button type="button" className="btn-link" onClick={dismiss}>
            {t('close')}
          </button>
        </p>
      ) : null}
      {failed ? (
        <ErrorList messages={[translateError(t, { error: failed, error_args: {} })]} />
      ) : null}
      <ErrorList messages={mine.error ? errorMessages(t, mine.error) : []} />
      {companions.map((c) => (
        <CompanionLinkCard key={c.id} companion={c} profiles={mine.data?.agent_profiles ?? []} />
      ))}
    </section>
  )
}

function CompanionLinkCard({ companion, profiles }: { companion: MyCompanion; profiles: UsableAgentProfile[] }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [confirmUnlink, setConfirmUnlink] = useState(false)
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: QUERY_KEY })
    // Le volet relit si la personne est reliée.
    void queryClient.invalidateQueries({ queryKey: ['companions'] })
  }
  const profile = useMutation({
    mutationFn: (id: string | null) => api.setMyCompanionProfile(companion.id, id),
    onSuccess: (next) => queryClient.setQueryData(QUERY_KEY, next),
  })
  const unlink = useMutation({
    mutationFn: () => api.unlinkMyCompanion(companion.id),
    onSuccess: () => {
      setConfirmUnlink(false)
      refresh()
    },
  })
  const failure = [profile, unlink].find((m) => m.error)?.error
  const selectId = `companion-profile-${companion.id}`
  // Claude (ticket 9ab86ed6) : aucun compte à relier ; seul le profil accordé se choisit
  // ici, la connexion et le modèle se choisissent dans le volet.
  const account = companion.needs_account !== false
  return (
    <div className="panel stack" aria-label={companion.label}>
      <div className="row">
        <strong>{companion.label}</strong>
        {account ? (
          <span className={`badge ${companion.linked ? 'badge-ok' : 'badge-muted'}`}>
            {companion.linked ? t('companionLinkedAs', { login: companion.provider_login }) : t('companionNotLinkedBadge')}
          </span>
        ) : null}
      </div>
      {account ? null : <p className="muted small">{t('companionNoAccountNeeded')}</p>}
      <ErrorList messages={failure ? errorMessages(t, failure) : []} />
      {companion.linked ? (
        <>
          <div className="field">
            <label className="field-label" htmlFor={selectId}>
              {t('companionProfileLabel')}
            </label>
            <select
              id={selectId}
              className="select"
              value={companion.agent_profile_id ?? ''}
              disabled={profile.isPending}
              onChange={(e) => profile.mutate(e.target.value || null)}
            >
              <option value="">{t('companionProfileNone')}</option>
              {profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
            <span className="field-hint">
              {companion.agent_profile_id ? t('companionProfileHint') : t('companionProfileNoneHint')}
            </span>
          </div>
          {!account ? null : confirmUnlink ? (
            <div className="stack stack-tight" role="alertdialog" aria-label={t('companionUnlink')}>
              <span>{t('companionUnlinkConfirmText', { label: companion.label })}</span>
              <span className="actions">
                <BusyButton
                  type="button"
                  className="btn btn-sm btn-danger"
                  busy={unlink.isPending}
                  busyText={t('companionUnlinkBusy')}
                  onClick={() => unlink.mutate()}
                >
                  {t('companionUnlink')}
                </BusyButton>
                <button type="button" className="btn btn-sm" onClick={() => setConfirmUnlink(false)}>
                  {t('cancel')}
                </button>
              </span>
            </div>
          ) : (
            <div className="row">
              <a className="btn btn-sm" href={api.companionLinkUrl(companion.id)}>
                {t('companionRelink')}
              </a>
              <button type="button" className="btn btn-sm btn-danger" onClick={() => setConfirmUnlink(true)}>
                {t('companionUnlink')}
              </button>
            </div>
          )}
        </>
      ) : (
        <div>
          <a className="btn btn-primary" href={api.companionLinkUrl(companion.id)}>
            {t('companionLinkAccount')}
          </a>
        </div>
      )}
    </div>
  )
}
