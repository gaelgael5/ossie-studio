import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ADMIN_ONLY, api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type { MailServer } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { useFormEdits } from '../formEdits'
import { PageHeader, PageMain, SettingsCrumb } from '../components/PageHeader'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { useSession } from '../hooks'
import { UnsavedProvider, useUnsaved } from '../referentiels/unsaved'
import { MailTemplates } from './MailTemplates'

// Page « Serveur de mail » (epic Inscription, ticket 97b00ec2, Gael : « il faut une page
// pour paramétrer un serveur de mail de type listmonk »). Ossie envoie ses mails
// (inscription, mot de passe oublié) par Listmonk. L'identifiant d'API se CHOISIT parmi
// les secrets Listmonk, jamais tapé ici ; on éprouve le réglage saisi avant de
// l'enregistrer. Lecture : settings:read. Enregistrer et tester le serveur : administrateur
// seulement (les mails de réinitialisation, avec leur jeton, partent par lui) ; synchroniser
// les modèles et envoyer un mail de test : settings:write. Le bouton « + » à
// droite du secret le crée sur place et le choisit, comme sur l'écran des forges (Gael :
// « tu n'as pas repris la stratégie de gestion des secrets des autres écrans »). Les
// modèles de messages se consultent sur place, en lecture seule (voir `MailTemplates`).

type Form = Pick<MailServer, 'enabled' | 'url' | 'secret_slug' | 'from_email' | 'from_name'>

function formOf(server: MailServer): Form {
  const { enabled, url, secret_slug, from_email, from_name } = server
  return { enabled, url, secret_slug: secret_slug ?? '', from_email, from_name }
}

const EMPTY_FORM: Form = { enabled: false, url: '', secret_slug: '', from_email: '', from_name: '' }

export function MailServerPage() {
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : la connexion
  // déclare sa saisie. Sans ce registre, `useUnsaved` ne déclare rien.
  return (
    <UnsavedProvider>
      <MailServerScreen />
    </UnsavedProvider>
  )
}

function MailServerScreen() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const session = useSession()
  const capabilities = globalCapabilities(session.data)
  const canWrite = capabilities.includes('settings:write')
  const canCreateSecret = capabilities.includes('secrets:write')
  const [showNewSecret, setShowNewSecret] = useState(false)
  const ns = useLabelSlug()
  const [nsUser, setNsUser] = useState('')
  const [nsToken, setNsToken] = useState('')
  const server = useQuery({ queryKey: ['mail-server'], queryFn: api.getMailServer })
  // La saisie est gardée à part de la lecture (`useFormEdits`, cause B du ticket a4bc300a) :
  // seuls les champs modifiés sont gardés, un champ non modifié suit la lecture. Une relecture
  // (enregistrement, nouveau secret, écriture faite ailleurs) ne remplace donc plus la saisie,
  // et le secret qu'on vient de créer et de choisir reste choisi.
  const read = useMemo(() => (server.data ? formOf(server.data) : null), [server.data])
  const edits = useFormEdits(read ?? EMPTY_FORM)
  const form = read ? edits.values : null
  const [testTo, setTestTo] = useState('')
  const [notice, setNotice] = useState('')
  const update = (patch: Partial<Form>) => {
    for (const key of Object.keys(patch) as (keyof Form)[]) edits.set(key, patch[key] as Form[typeof key])
  }
  const done = (text: string) => {
    setNotice(text)
    void queryClient.invalidateQueries({ queryKey: ['mail-server'] })
  }
  const save = useMutation({
    // Le réglage part entier (la route le remplace) : la dernière lecture, les champs
    // modifiés par-dessus.
    mutationFn: async () => {
      const sent = edits.sending()
      const values = { ...read!, ...sent }
      await api.saveMailServer({ ...values, secret_slug: values.secret_slug || null })
      return sent
    },
    onSuccess: async (sent) => {
      setNotice(t('mailSaved'))
      await queryClient.invalidateQueries({ queryKey: ['mail-server'] })
      edits.settle(sent)
    },
  })
  const check = useMutation({
    mutationFn: () => api.testMailServer({ ...form!, secret_slug: form!.secret_slug || null }),
    onSuccess: () => setNotice(t('mailTestOk')),
  })
  const sync = useMutation({
    mutationFn: api.syncMailTemplates,
    onSuccess: (r) => {
      done(t('mailSynced', { created: r.created, updated: r.updated }))
      // La liste des modèles et le modèle affiché reprennent leur nouvel état.
      void queryClient.invalidateQueries({ queryKey: ['mail-templates'] })
    },
  })
  const sendTest = useMutation({
    mutationFn: () => api.sendTestMail(testTo.trim()),
    onSuccess: () => setNotice(t('mailTestSent', { to: testTo.trim() })),
  })
  const createSecret = useMutation({
    mutationFn: () =>
      api.createSecret({ slug: ns.finalSlug, label: ns.label, category: 'listmonk', username: nsUser.trim(), value: nsToken }),
    onSuccess: async () => {
      update({ secret_slug: ns.finalSlug })
      setShowNewSecret(false)
      ns.reset()
      setNsUser('')
      setNsToken('')
      await queryClient.invalidateQueries({ queryKey: ['mail-server'] })
      await queryClient.invalidateQueries({ queryKey: ['secrets'] })
    },
  })
  const gestures = [save, check, sync, sendTest, createSecret]
  // Chaque geste repart d'un écran sans résultat ancien (ticket 3e90f679) : l'erreur d'une
  // mutation reste posée jusqu'à son propre prochain envoi, et celle d'un « Tester » raté
  // masquait la réussite d'un « Enregistrer » lancé ensuite. Le message de réussite est
  // vidé aussi, création de secret comprise.
  const startGesture = (gesture: (typeof gestures)[number]) => {
    setNotice('')
    for (const other of gestures) if (other !== gesture) other.reset()
  }
  const failure = gestures.find((m) => m.error)?.error
  const data = server.data
  const dirty = Boolean(form && data && edits.dirty)
  const synced = data?.templates.synced.length ?? 0
  const expected = data?.templates.expected ?? 0
  const readOnly = !canWrite
  // La connexion (adresse, identifiant, expéditeur ; tester, enregistrer) : le serveur la
  // refuse à qui n'est pas administrateur.
  const serverReadOnly = !capabilities.includes(ADMIN_ONLY)
  useUnsaved(
    'mail-server',
    { label: t('mailConnection'), dirty: !serverReadOnly && dirty, saveable: true, saving: save.isPending },
    () => {
      startGesture(save)
      return save.mutateAsync()
    },
    edits.discard,
  )
  return (
    <PageMain>
      <PageHeader breadcrumb={<SettingsCrumb />} title={t('mailTitle')} subtitle={t('mailIntro')} />
      <ErrorList messages={server.error ? errorMessages(t, server.error) : failure ? errorMessages(t, failure) : []} />
      {notice && !failure ? <p role="status" className="info-note">{notice}</p> : null}
      <EditsChangedElsewhere show={edits.changedElsewhere.length > 0 && !save.isPending} onReload={edits.discard} />
      {form && data ? (
        <div className="page-body stack">
          <section className="panel stack" aria-label={t('mailConnection')}>
            <h2 className="carto-detail-title">{t('mailConnection')}</h2>
            {serverReadOnly ? (
              <p className="muted small" role="note">
                {t('mailServerAdminOnly')}
              </p>
            ) : null}
            <label className="row mail-enabled">
              <input
                type="checkbox"
                checked={form.enabled}
                disabled={serverReadOnly}
                onChange={(e) => update({ enabled: e.target.checked })}
              />
              {t('mailEnabled')}
            </label>
            <p className="muted small">{t('mailEnabledHint')}</p>
            <div className="form-grid">
              <div className="field">
                <label className="field-label" htmlFor="mail-url">
                  {t('mailUrl')}
                </label>
                <input
                  id="mail-url"
                  className="input"
                  placeholder="https://listmonk.exemple.fr"
                  value={form.url}
                  disabled={serverReadOnly}
                  onChange={(e) => update({ url: e.target.value })}
                />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="mail-secret">
                  {t('mailSecret')}
                </label>
                <div className="field-inline">
                  <select
                    id="mail-secret"
                    className="select"
                    value={form.secret_slug ?? ''}
                    disabled={serverReadOnly}
                    onChange={(e) => update({ secret_slug: e.target.value })}
                  >
                    <option value="">{t('mailSecretNone')}</option>
                    {data.secrets.map((s) => (
                      <option key={s.slug} value={s.slug}>
                        {`${s.label} (${s.slug})`}
                      </option>
                    ))}
                  </select>
                  {!serverReadOnly && canCreateSecret ? (
                    <button
                      type="button"
                      className="btn"
                      aria-label={t('newSecretTitle')}
                      title={t('newSecretTitle')}
                      onClick={() => setShowNewSecret((v) => !v)}
                    >
                      +
                    </button>
                  ) : null}
                </div>
                <span className="field-hint">
                  {data.secrets.length === 0 ? t('mailSecretEmpty') : t('mailSecretHint')}{' '}
                  <Link to="/secrets">{t('mailSecretLink')}</Link>
                </span>
              </div>
              <div className="field">
                <label className="field-label" htmlFor="mail-from">
                  {t('mailFromEmail')}
                </label>
                <input
                  id="mail-from"
                  className="input"
                  placeholder="no-reply@exemple.fr"
                  value={form.from_email}
                  disabled={serverReadOnly}
                  onChange={(e) => update({ from_email: e.target.value })}
                />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="mail-from-name">
                  {t('mailFromName')}
                </label>
                <input
                  id="mail-from-name"
                  className="input"
                  placeholder="Ossie Studio"
                  value={form.from_name}
                  disabled={serverReadOnly}
                  onChange={(e) => update({ from_name: e.target.value })}
                />
              </div>
            </div>
            {showNewSecret ? (
              <fieldset className="fieldset mail-new-secret">
                <legend>{t('newSecretTitle')}</legend>
                <LabelSlugFields idPrefix="ns" state={ns} labelText={t('colLabel')} slugText={t('slugLabel')} />
                <div className="field">
                  <label className="field-label" htmlFor="ns-user">
                    {t('secretApiUser')}
                  </label>
                  <input id="ns-user" className="input" autoComplete="off" value={nsUser} onChange={(e) => setNsUser(e.target.value)} />
                  <span className="field-hint">{t('secretApiUserHint')}</span>
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="ns-token">
                    {t('secretApiToken')}
                  </label>
                  <input id="ns-token" className="input" type="password" value={nsToken} onChange={(e) => setNsToken(e.target.value)} />
                </div>
                <div>
                  <BusyButton
                    type="button"
                    className="btn"
                    busy={createSecret.isPending}
                    busyText={t('mailSaveBusy')}
                    disabled={!ns.finalSlug || !nsUser.trim() || !nsToken}
                    onClick={() => {
                      startGesture(createSecret)
                      createSecret.mutate()
                    }}
                  >
                    {t('createAndSelect')}
                  </BusyButton>
                </div>
              </fieldset>
            ) : null}
            {!serverReadOnly ? (
              <div className="row">
                <BusyButton
                  type="button"
                  className="btn"
                  busy={check.isPending}
                  busyText={t('mailTestBusy')}
                  disabled={!form.url || !form.secret_slug}
                  onClick={() => {
                    startGesture(check)
                    check.mutate()
                  }}
                >
                  {t('mailTest')}
                </BusyButton>
                <BusyButton
                  type="button"
                  className="btn btn-primary"
                  busy={save.isPending}
                  busyText={t('mailSaveBusy')}
                  disabled={!dirty}
                  onClick={() => {
                    startGesture(save)
                    save.mutate()
                  }}
                >
                  {t('mailSave')}
                </BusyButton>
              </div>
            ) : null}
          </section>

          <section className="panel stack" aria-label={t('mailTemplates')}>
            <h2 className="carto-detail-title">{t('mailTemplates')}</h2>
            <p className="muted small">{t('mailTemplatesHint')}</p>
            <p>
              <span className={`badge ${synced === expected ? 'badge-ok' : 'badge-warn'}`}>
                {t('mailTemplatesState', { synced, expected })}
              </span>
            </p>
            {!readOnly ? (
              <div className="row">
                <BusyButton
                  type="button"
                  className="btn"
                  busy={sync.isPending}
                  busyText={t('mailSyncBusy')}
                  disabled={!data.url || !data.secret_slug || dirty}
                  title={dirty ? t('mailSaveFirst') : undefined}
                  onClick={() => {
                    startGesture(sync)
                    sync.mutate()
                  }}
                >
                  {t('mailSync')}
                </BusyButton>
              </div>
            ) : null}
            <MailTemplates />
          </section>

          <section className="panel stack" aria-label={t('mailTestSend')}>
            <h2 className="carto-detail-title">{t('mailTestSend')}</h2>
            <p className="muted small">{t('mailTestSendHint')}</p>
            {!readOnly ? (
              <div className="row">
                <input
                  className="input mail-test-to"
                  type="email"
                  aria-label={t('mailTestTo')}
                  placeholder={t('mailTestTo')}
                  value={testTo}
                  onChange={(e) => setTestTo(e.target.value)}
                />
                <BusyButton
                  type="button"
                  className="btn"
                  busy={sendTest.isPending}
                  busyText={t('mailTestSendBusy')}
                  disabled={!testTo.trim() || !data.enabled || dirty}
                  title={dirty ? t('mailSaveFirst') : undefined}
                  onClick={() => {
                    startGesture(sendTest)
                    sendTest.mutate()
                  }}
                >
                  {t('mailTestSendDo')}
                </BusyButton>
              </div>
            ) : null}
          </section>
        </div>
      ) : null}
    </PageMain>
  )
}
