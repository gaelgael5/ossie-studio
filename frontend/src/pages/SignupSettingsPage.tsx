import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import type { SignupSettings } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { PageHeader, SettingsCrumb } from '../components/PageHeader'
import { useSession } from '../hooks'

// Page « Inscriptions » (epic Inscription, ticket 1061cd69, Gael : « un paramétrage dans
// l'application pour accepter les inscriptions avec la possibilité de reset de mot de
// passe et possibilité de restreindre l'inscription à des domaines »). Les écrans
// publics (créer un compte, mot de passe oublié) s'en servent ; ils ne voient que deux
// booléens, jamais les domaines. Lecture : settings:read ; modification : settings:write.

type Form = {
  public_url: string
  signup_enabled: boolean
  domains: string
  profile_id: string
  reset_enabled: boolean
  link_minutes: string
}

function formOf(s: SignupSettings): Form {
  return {
    public_url: s.public_url,
    signup_enabled: s.signup_enabled,
    domains: s.allowed_domains.join('\n'),
    profile_id: s.profile_id ?? '',
    reset_enabled: s.reset_enabled,
    link_minutes: String(s.link_minutes),
  }
}

export function SignupSettingsPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const session = useSession()
  const readOnly = !sessionCapabilities(session.data).includes('settings:write')
  const settings = useQuery({ queryKey: ['signup-settings'], queryFn: api.getSignupSettings })
  const [form, setForm] = useState<Form | null>(null)
  const [shown, setShown] = useState<SignupSettings | null>(null)
  if (settings.data && settings.data !== shown) {
    setShown(settings.data)
    setForm(formOf(settings.data))
  }
  const [notice, setNotice] = useState('')
  const update = (patch: Partial<Form>) => setForm((f) => (f ? { ...f, ...patch } : f))
  const save = useMutation({
    mutationFn: () =>
      api.saveSignupSettings({
        public_url: form!.public_url.trim(),
        signup_enabled: form!.signup_enabled,
        // Une ligne ou une virgule par domaine ; le serveur range en minuscules sans doublon.
        allowed_domains: form!.domains.split(/[\n,;]/).map((d) => d.trim()).filter(Boolean),
        profile_id: form!.profile_id || null,
        reset_enabled: form!.reset_enabled,
        link_minutes: Number(form!.link_minutes) || 0,
      }),
    onSuccess: async (saved) => {
      queryClient.setQueryData(['signup-settings'], saved)
      setNotice(t('signupSaved'))
    },
  })
  const data = settings.data
  const dirty = Boolean(form && data && JSON.stringify(form) !== JSON.stringify(formOf(data)))
  return (
    <main>
      <PageHeader breadcrumb={<SettingsCrumb />} title={t('signupTitle')} subtitle={t('signupIntro')} />
      <ErrorList messages={settings.error ? errorMessages(t, settings.error) : save.error ? errorMessages(t, save.error) : []} />
      {notice && !save.error && !dirty ? <p role="status" className="info-note">{notice}</p> : null}
      {data?.offered.suspended ? (
        <p className="carto-model-warn" role="note">
          {t(`signupSuspended_${data.offered.suspended}`)}{' '}
          {data.offered.suspended === 'mail' ? <Link to="/serveur-mail">{t('navMailServer')}</Link> : null}
        </p>
      ) : null}
      {form && data ? (
        <div className="page-body stack">
          <section className="panel stack" aria-label={t('signupSection')}>
            <h2 className="carto-detail-title">{t('signupSection')}</h2>
            <label className="row mail-enabled">
              <input
                type="checkbox"
                checked={form.signup_enabled}
                disabled={readOnly}
                onChange={(e) => update({ signup_enabled: e.target.checked })}
              />
              {t('signupEnabled')}
            </label>
            <p className="muted small">{t('signupEnabledHint')}</p>
            <div className="form-grid">
              <div className="field">
                <label className="field-label" htmlFor="signup-profile">
                  {t('signupProfile')}
                </label>
                <select
                  id="signup-profile"
                  className="select"
                  value={form.profile_id}
                  disabled={readOnly}
                  onChange={(e) => update({ profile_id: e.target.value })}
                >
                  <option value="">{t('signupProfileNone')}</option>
                  {data.profiles.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
                <span className="field-hint">{t('signupProfileHint')}</span>
              </div>
              <div className="field">
                <label className="field-label" htmlFor="signup-domains">
                  {t('signupDomains')}
                </label>
                <textarea
                  id="signup-domains"
                  className="input"
                  rows={4}
                  placeholder={'exemple.fr\nfiliale.exemple.fr'}
                  value={form.domains}
                  disabled={readOnly}
                  onChange={(e) => update({ domains: e.target.value })}
                />
                <span className="field-hint">{t('signupDomainsHint')}</span>
              </div>
            </div>
          </section>
          <section className="panel stack" aria-label={t('signupResetSection')}>
            <h2 className="carto-detail-title">{t('signupResetSection')}</h2>
            <label className="row mail-enabled">
              <input
                type="checkbox"
                checked={form.reset_enabled}
                disabled={readOnly}
                onChange={(e) => update({ reset_enabled: e.target.checked })}
              />
              {t('signupResetEnabled')}
            </label>
            <p className="muted small">{t('signupResetHint')}</p>
          </section>
          <section className="panel stack" aria-label={t('signupLinks')}>
            <h2 className="carto-detail-title">{t('signupLinks')}</h2>
            {/* Ticket 8d42cd94 (Gael : « le paramétrage du domaine ») : rangée en base,
                prioritaire sur PUBLIC_BASE_URL, effet immédiat (mails, retour OIDC). */}
            <div className="field">
              <label className="field-label" htmlFor="signup-public-url">
                {t('signupPublicUrl')}
              </label>
              <input
                id="signup-public-url"
                className="input signup-public-url"
                placeholder={data.public_url_configured || 'https://studio.exemple.fr'}
                value={form.public_url}
                disabled={readOnly}
                onChange={(e) => update({ public_url: e.target.value })}
              />
              <span className="field-hint">
                {t('signupPublicUrlHint')}{' '}
                {data.public_url_effective
                  ? t(`signupPublicUrlUsed_${data.public_url_source}`, { url: data.public_url_effective })
                  : t('signupPublicUrlUsed_none')}
              </span>
            </div>
            <div className="field">
              <label className="field-label" htmlFor="signup-minutes">
                {t('signupMinutes')}
              </label>
              <input
                id="signup-minutes"
                className="input signup-minutes"
                type="number"
                min={10}
                max={1440}
                value={form.link_minutes}
                disabled={readOnly}
                onChange={(e) => update({ link_minutes: e.target.value })}
              />
              <span className="field-hint">{t('signupMinutesHint')}</span>
            </div>
          </section>
          {!readOnly ? (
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
                {t('mailSave')}
              </BusyButton>
              {dirty ? (
                <button type="button" className="btn" onClick={() => setForm(formOf(data))}>
                  {t('cancel')}
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
    </main>
  )
}
