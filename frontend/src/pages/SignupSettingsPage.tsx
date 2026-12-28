import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type { SignupSettings } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { useFormEdits } from '../formEdits'
import { UnsavedProvider, useUnsaved } from '../referentiels/unsaved'
import { PageHeader, PageMain, SettingsCrumb } from '../components/PageHeader'
import { useSession } from '../hooks'
import { SignupConfigsSection } from './SignupConfigsSection'

// Ouverte dans les Réglages (`/reglages?section=…`) : changer de section, c'est quitter
// l'écran, même sur le même chemin.
const SETTINGS_SECTION = ['section']

// Page « Inscriptions » (epic Inscription, ticket 1061cd69, Gael : « un paramétrage dans
// l'application pour accepter les inscriptions avec la possibilité de reset de mot de
// passe et possibilité de restreindre l'inscription à des domaines » ; la restriction
// passe par les configurations d'inscription depuis le ticket 572f1c2e). Les écrans
// publics (créer un compte, mot de passe oublié) s'en servent ; ils ne voient que deux
// booléens, jamais les domaines. Lecture : settings:read ; modification : settings:write.

type Form = {
  signup_enabled: boolean
  profile_id: string
  reset_enabled: boolean
  link_minutes: string
}

function formOf(s: SignupSettings): Form {
  return {
    signup_enabled: s.signup_enabled,
    profile_id: s.profile_id ?? '',
    reset_enabled: s.reset_enabled,
    link_minutes: String(s.link_minutes),
  }
}

const EMPTY_FORM: Form = { signup_enabled: false, profile_id: '', reset_enabled: false, link_minutes: '' }

export function SignupSettingsPage() {
  // La garde de sortie couvre la page et sa section « Configurations d'inscription », qui
  // s'enregistrent chacune par son bouton (ticket 2, « Ne jamais perdre une saisie »).
  return (
    <UnsavedProvider>
      <SignupSettingsScreen />
    </UnsavedProvider>
  )
}

function SignupSettingsScreen() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const session = useSession()
  const readOnly = !globalCapabilities(session.data).includes('settings:write')
  const settings = useQuery({ queryKey: ['signup-settings'], queryFn: api.getSignupSettings })
  const data = settings.data
  // La saisie est gardée à part de la lecture (`useFormEdits`, cause commune n° 4) : une
  // relecture qui ne change aucun des quatre champs n'efface plus ce qui est tapé (ticket C14).
  const read = useMemo<Form | null>(() => (data ? formOf(data) : null), [data])
  const edits = useFormEdits<Form>(read ?? EMPTY_FORM)
  const form = read ? edits.values : null
  const [notice, setNotice] = useState('')
  const update = edits.set
  const save = useMutation({
    mutationFn: async () => {
      const sent = edits.sending()
      const values = { ...read!, ...sent }
      const saved = await api.saveSignupSettings({
        signup_enabled: values.signup_enabled,
        profile_id: values.profile_id || null,
        reset_enabled: values.reset_enabled,
        link_minutes: Number(values.link_minutes) || 0,
      })
      return { saved, sent }
    },
    onSuccess: ({ saved, sent }) => {
      queryClient.setQueryData(['signup-settings'], saved)
      edits.settle(sent)
      setNotice(t('signupSaved'))
    },
  })
  // Le profil en cours de saisie (pas seulement l'enregistré) : l'avertissement apparaît dès
  // qu'on le choisit, avant d'enregistrer.
  const chosenWrites = data?.profiles.find((p) => p.id === form?.profile_id)?.space_writes ?? []
  const dirty = edits.dirty
  useUnsaved(
    'signup-settings',
    {
      label: t('signupTitle'),
      dirty: !readOnly && !!read && dirty,
      saveable: true,
      leaveParams: SETTINGS_SECTION,
    },
    () => save.mutateAsync(),
    edits.discard,
  )
  return (
    <PageMain>
      <PageHeader breadcrumb={<SettingsCrumb />} title={t('signupTitle')} subtitle={t('signupIntro')} />
      <ErrorList messages={settings.error ? errorMessages(t, settings.error) : save.error ? errorMessages(t, save.error) : []} />
      {notice && !save.error && !dirty ? <p role="status" className="info-note">{notice}</p> : null}
      {data?.offered.suspended ? (
        <p className="carto-model-warn" role="note">
          {t(`signupSuspended_${data.offered.suspended}`)}{' '}
          {data.offered.suspended === 'mail' ? <Link to="/reglages?section=serveur-mail">{t('navMailServer')}</Link> : null}
          {data.offered.suspended === 'url' ? <Link to="/reglages?section=parametres">{t('signupPublicUrlWhere')}</Link> : null}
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
                onChange={(e) => update('signup_enabled', e.target.checked)}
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
                  onChange={(e) => update('profile_id', e.target.value)}
                >
                  <option value="">{t('signupProfileNone')}</option>
                  {data.profiles.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
                <span className="field-hint">{t('signupProfileHint')}</span>
                <span className="field-hint">{t('profileGlobalSignup')}</span>
                {chosenWrites.length > 0 ? (
                  <p className="carto-model-warn small" role="note">
                    {t('profileSpaceWritesWarn', { caps: chosenWrites.join(', ') })}
                  </p>
                ) : null}
              </div>
            </div>
          </section>
          {/* Configurations d'inscription (epic 0b93ce3a, ticket 572f1c2e) : elles remplacent
              « Domaines permis » et les règles domaine → équipe. */}
          <SignupConfigsSection readOnly={readOnly} />
          <section className="panel stack" aria-label={t('signupResetSection')}>
            <h2 className="carto-detail-title">{t('signupResetSection')}</h2>
            <label className="row mail-enabled">
              <input
                type="checkbox"
                checked={form.reset_enabled}
                disabled={readOnly}
                onChange={(e) => update('reset_enabled', e.target.checked)}
              />
              {t('signupResetEnabled')}
            </label>
            <p className="muted small">{t('signupResetHint')}</p>
          </section>
          <section className="panel stack" aria-label={t('signupLinks')}>
            <h2 className="carto-detail-title">{t('signupLinks')}</h2>
            {/* L'adresse publique (ticket 8d42cd94) sert aux liens de ces mails, mais se
                règle sur la page Paramètres (Gael, 03/12/2026 : « bouge ce paramètre dans
                le menu Réglages / Paramètres ») : ici, en lecture, avec un lien. */}
            <div className="field">
              <span className="field-label">{t('signupPublicUrl')}</span>
              <span className="field-hint" data-testid="signup-public-url">
                {data.public_url_effective
                  ? t(`signupPublicUrlUsed_${data.public_url_source}`, { url: data.public_url_effective })
                  : t('signupPublicUrlUsed_none')}{' '}
                <Link to="/reglages?section=parametres">{t('signupPublicUrlWhere')}</Link>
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
                onChange={(e) => update('link_minutes', e.target.value)}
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
                <button type="button" className="btn" onClick={edits.discard}>
                  {t('cancel')}
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
    </PageMain>
  )
}
