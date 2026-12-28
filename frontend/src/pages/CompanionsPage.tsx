import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type { CompanionAdmin, CompanionBounds, CompanionsAdmin } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CopyButton } from '../components/CopyButton'
import { ErrorList } from '../components/ErrorList'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { useFormEdits } from '../formEdits'
import { PageHeader, SettingsCrumb } from '../components/PageHeader'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { useSession } from '../hooks'
import { UnsavedProvider, useUnsaved } from '../referentiels/unsaved'
import { CompanionImportSources } from './CompanionImportSources'
import { CompanionConnections } from './CompanionConnections'
import { CompanionChoiceRules } from './CompanionChoiceRules'
import { CompanionRoles } from './CompanionRoles'
import { CompanionSkills } from './CompanionSkills'
import { CompanionMcpServers } from './CompanionMcpServers'

// Back-office des compagnons (epic « Compagnons », ticket b4ebfb45 ; Gael : « en
// back-office il faut pouvoir choisir les compagnons que l'on accepte sur
// l'application »). La page ne connaît pas Copilot : elle affiche ce que chaque
// compagnon du catalogue demande (`app_requires`). Le secret de l'application OAuth se
// CHOISIT parmi les secrets de sa catégorie, avec « + » pour le créer sur place, comme
// sur la page du serveur de mail. Lecture : companions:read ; le reste : companions:write.
// Chaque compagnon a aussi ses réglages de conversation (ticket b44dd67c, Gael le
// 11/12/2026 : « paramétrages dans le compagnon ») : le délai sans activité qui
// interrompt une réponse et le nombre de messages qui peuvent attendre leur tour.

const QUERY_KEY = ['companions-admin']

// Les nombres restent du texte tant qu'on les saisit : un champ vidé n'est pas zéro.
type Form = { client_id: string; secret_slug: string; turn_idle_minutes: string; queue_max: string }

function formOf(c: CompanionAdmin): Form {
  return {
    client_id: c.client_id,
    secret_slug: c.secret_slug ?? '',
    turn_idle_minutes: String(c.turn_idle_minutes),
    queue_max: String(c.queue_max),
  }
}

/** Vrai si la saisie est un entier dans les bornes : le serveur refuse le reste. */
function withinBounds(value: string, bounds: CompanionBounds): boolean {
  const n = Number(value)
  return value.trim() !== '' && Number.isInteger(n) && n >= bounds.min && n <= bounds.max
}

export function CompanionsPage() {
  const { t } = useTranslation()
  const data = useQuery({ queryKey: QUERY_KEY, queryFn: api.getCompanionsAdmin })
  const admin = data.data
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : chaque section de la
  // page déclare sa saisie. Sans ce registre, `useUnsaved` ne déclare rien.
  return (
    <UnsavedProvider>
      <main>
        <PageHeader breadcrumb={<SettingsCrumb />} title={t('companionsTitle')} subtitle={t('companionsIntro')} />
        <ErrorList messages={data.error ? errorMessages(t, data.error) : []} />
        <div className="page-body stack">
          {admin ? admin.companions.map((c) => <CompanionPanel key={c.id} companion={c} admin={admin} />) : null}
          {/* Connexions de modèles (ticket 4c851115) : ce que les moteurs Claude et « OpenAI et compatibles » utiliseront. */}
          <CompanionConnections />
          {/* Les TOC d'où importer rôles et skills (boutons « Importer » des deux sections suivantes). */}
          <CompanionImportSources />
          {/* Catalogue des rôles d'agent (ticket 35bdf5ea) : sa propre lecture, ses propres erreurs. */}
          <CompanionRoles />
          {/* Règles de choix du moteur (ticket ecde63ad) : après les connexions et les rôles qu'elles citent. */}
          <CompanionChoiceRules />
          <CompanionSkills />
          {/* MCP supplémentaires (ticket e1c4c9ae) : propositions à valider, catalogue, outils autorisés. */}
          <CompanionMcpServers />
        </div>
      </main>
    </UnsavedProvider>
  )
}

function CompanionPanel({ companion, admin }: { companion: CompanionAdmin; admin: CompanionsAdmin }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const capabilities = globalCapabilities(useSession().data)
  const readOnly = !capabilities.includes('companions:write')
  // La saisie est gardée à part de la lecture (`useFormEdits`, cause B du ticket a4bc300a) :
  // seuls les champs modifiés sont gardés, un champ non modifié suit la lecture. Une relecture
  // (enregistrement, nouveau secret, écriture faite ailleurs) ne remplace donc plus la saisie,
  // et le secret qu'on vient de créer et de choisir reste choisi.
  const read = useMemo(() => formOf(companion), [companion])
  const edits = useFormEdits(read)
  const form = edits.values
  const change = (patch: Partial<Form>) => {
    for (const key of Object.keys(patch) as (keyof Form)[]) edits.set(key, patch[key] as Form[typeof key])
  }
  const [notice, setNotice] = useState('')
  const [confirmRefuse, setConfirmRefuse] = useState(false)
  const refresh = (next: CompanionsAdmin, text: string) => {
    queryClient.setQueryData(QUERY_KEY, next)
    setNotice(text)
  }
  const save = useMutation({
    // Les réglages partent entiers (la route les remplace) : la dernière lecture, les champs
    // modifiés par-dessus.
    mutationFn: async () => {
      const sent = edits.sending()
      const values = { ...read, ...sent }
      const next = await api.saveCompanionSettings(companion.id, {
        client_id: values.client_id,
        secret_slug: values.secret_slug || null,
        turn_idle_minutes: Number(values.turn_idle_minutes),
        queue_max: Number(values.queue_max),
      })
      return { next, sent }
    },
    onSuccess: ({ next, sent }) => {
      refresh(next, t('companionSaved'))
      edits.settle(sent)
    },
  })
  const accept = useMutation({
    mutationFn: (accepted: boolean) => api.setCompanionAcceptance(companion.id, accepted),
    onSuccess: (next, accepted) => {
      setConfirmRefuse(false)
      refresh(next, accepted ? t('companionAcceptedNotice') : t('companionRefusedNotice'))
      void queryClient.invalidateQueries({ queryKey: ['companions'] })
    },
  })
  const failure = [save, accept].find((m) => m.error)?.error
  const dirty = edits.dirty
  const bounds = admin.turn_bounds
  const invalid =
    !withinBounds(form.turn_idle_minutes, bounds.turn_idle_minutes) || !withinBounds(form.queue_max, bounds.queue_max)
  const needsOAuth = companion.app_requires.includes('github_oauth_app')
  useUnsaved(
    `companion:${companion.id}`,
    { label: companion.label, dirty: !readOnly && dirty, saveable: !invalid, saving: save.isPending },
    () => {
      setNotice('')
      return save.mutateAsync()
    },
    edits.discard,
  )
  return (
    <section className="panel stack" aria-label={companion.label}>
      <div className="row">
        <h2 className="carto-detail-title">{companion.label}</h2>
        <span className={`badge ${companion.accepted ? 'badge-ok' : 'badge-warn'}`}>
          {companion.accepted ? t('companionAccepted') : t('companionNotAccepted')}
        </span>
      </div>
      <ErrorList messages={failure ? errorMessages(t, failure) : []} />
      {notice && !failure ? <p role="status" className="info-note">{notice}</p> : null}
      <EditsChangedElsewhere show={edits.changedElsewhere.length > 0 && !save.isPending} onReload={edits.discard} />
      {needsOAuth ? (
        <OAuthAppFields
          companion={companion}
          admin={admin}
          form={form}
          readOnly={readOnly}
          onChange={change}
        />
      ) : null}
      <TurnFields
        companionId={companion.id}
        bounds={bounds}
        form={form}
        readOnly={readOnly}
        onChange={change}
      />
      {companion.missing.length > 0 ? (
        <div className="muted small">
          {t('companionMissing')}
          <ul>
            {companion.missing.map((f) => (
              <li key={f}>{t(`fields.${f}`)}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {!readOnly ? (
        <div className="row">
          <BusyButton
            type="button"
            className="btn"
            busy={save.isPending}
            busyText={t('mailSaveBusy')}
            disabled={!dirty || invalid}
            onClick={() => {
              setNotice('')
              save.mutate()
            }}
          >
            {t('mailSave')}
          </BusyButton>
          {companion.accepted ? (
            <button type="button" className="btn btn-danger" onClick={() => setConfirmRefuse(true)}>
              {t('companionRefuse')}
            </button>
          ) : (
            <BusyButton
              type="button"
              className="btn btn-primary"
              busy={accept.isPending}
              busyText={t('mailSaveBusy')}
              disabled={dirty}
              title={dirty ? t('mailSaveFirst') : undefined}
              onClick={() => {
                setNotice('')
                accept.mutate(true)
              }}
            >
              {t('companionAccept')}
            </BusyButton>
          )}
        </div>
      ) : null}
      {confirmRefuse ? (
        <div className="panel stack" role="alertdialog" aria-label={t('companionRefuseTitle')}>
          <p>{t('companionRefuseConfirmText', { label: companion.label })}</p>
          <div className="row">
            <BusyButton
              type="button"
              className="btn btn-danger"
              busy={accept.isPending}
              busyText={t('mailSaveBusy')}
              onClick={() => accept.mutate(false)}
            >
              {t('companionRefuseConfirm')}
            </BusyButton>
            <button type="button" className="btn" onClick={() => setConfirmRefuse(false)}>
              {t('cancel')}
            </button>
          </div>
        </div>
      ) : null}
    </section>
  )
}

// Réglages de conversation (ticket b44dd67c) : bornes données par le serveur, vérifiées
// ici pour le dire tout de suite ; le serveur les fait respecter de son côté.
function TurnFields({
  companionId,
  bounds,
  form,
  readOnly,
  onChange,
}: {
  companionId: string
  bounds: CompanionsAdmin['turn_bounds']
  form: Form
  readOnly: boolean
  onChange: (patch: Partial<Form>) => void
}) {
  const { t } = useTranslation()
  const prefix = `companion-${companionId}`
  const idle = bounds.turn_idle_minutes
  const queue = bounds.queue_max
  return (
    <fieldset className="fieldset">
      <legend>{t('companionConversationTitle')}</legend>
      <div className="form-grid">
        <div className="field">
          <label className="field-label" htmlFor={`${prefix}-idle`}>
            {t('companionTurnIdleMinutes')}
          </label>
          <input
            id={`${prefix}-idle`}
            className="input"
            type="number"
            inputMode="numeric"
            min={idle.min}
            max={idle.max}
            step={1}
            value={form.turn_idle_minutes}
            disabled={readOnly}
            onChange={(e) => onChange({ turn_idle_minutes: e.target.value })}
          />
          <span className="field-hint">
            {t('companionTurnIdleHint', { min: idle.min, max: idle.max, default: idle.default })}
          </span>
          {withinBounds(form.turn_idle_minutes, idle) ? null : (
            <span className="field-error">
              {t('fields.companion_turn_idle_minutes_invalid', { min_minutes: idle.min, max_minutes: idle.max })}
            </span>
          )}
        </div>
        <div className="field">
          <label className="field-label" htmlFor={`${prefix}-queue`}>
            {t('companionQueueMax')}
          </label>
          <input
            id={`${prefix}-queue`}
            className="input"
            type="number"
            inputMode="numeric"
            min={queue.min}
            max={queue.max}
            step={1}
            value={form.queue_max}
            disabled={readOnly}
            onChange={(e) => onChange({ queue_max: e.target.value })}
          />
          <span className="field-hint">
            {t('companionQueueMaxHint', { min: queue.min, max: queue.max, default: queue.default })}
          </span>
          {withinBounds(form.queue_max, queue) ? null : (
            <span className="field-error">
              {t('fields.companion_queue_max_invalid', { min_messages: queue.min, max_messages: queue.max })}
            </span>
          )}
        </div>
      </div>
    </fieldset>
  )
}

function OAuthAppFields({
  companion,
  admin,
  form,
  readOnly,
  onChange,
}: {
  companion: CompanionAdmin
  admin: CompanionsAdmin
  form: Form
  readOnly: boolean
  onChange: (patch: Partial<Form>) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  // Le secret créé ici est sans propriétaire : seul l'administrateur de l'instance peut le
  // choisir ensuite (faille H11), « + » n'est donc proposé qu'à lui.
  const canCreateSecret = useSession().data?.is_admin === true
  const [showNewSecret, setShowNewSecret] = useState(false)
  const ns = useLabelSlug()
  const [nsValue, setNsValue] = useState('')
  const createSecret = useMutation({
    mutationFn: () => api.createSecret({ slug: ns.finalSlug, label: ns.label, category: admin.secret_category, value: nsValue }),
    onSuccess: async () => {
      onChange({ secret_slug: ns.finalSlug })
      setShowNewSecret(false)
      ns.reset()
      setNsValue('')
      await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      await queryClient.invalidateQueries({ queryKey: ['secrets'] })
    },
  })
  const prefix = `companion-${companion.id}`
  return (
    <>
      <p className="muted small">{t('companionOAuthHint')}</p>
      <div className="field">
        <span className="field-label">{t('companionCallbackUrl')}</span>
        <div className="row">
          <code>{companion.callback_url}</code>
          <CopyButton text={companion.callback_url} />
        </div>
        <span className="field-hint">{t('companionCallbackHint')}</span>
      </div>
      <div className="form-grid">
        <div className="field">
          <label className="field-label" htmlFor={`${prefix}-client`}>
            {t('companionClientId')}
          </label>
          <input
            id={`${prefix}-client`}
            className="input"
            autoComplete="off"
            value={form.client_id}
            disabled={readOnly}
            onChange={(e) => onChange({ client_id: e.target.value })}
          />
        </div>
        <div className="field">
          <label className="field-label" htmlFor={`${prefix}-secret`}>
            {t('companionClientSecret')}
          </label>
          <div className="field-inline">
            <select
              id={`${prefix}-secret`}
              className="select"
              value={form.secret_slug}
              disabled={readOnly}
              onChange={(e) => onChange({ secret_slug: e.target.value })}
            >
              <option value="">{t('companionSecretNone')}</option>
              {admin.secrets.map((s) => (
                <option key={s.slug} value={s.slug}>
                  {`${s.label} (${s.slug})`}
                </option>
              ))}
            </select>
            {!readOnly && canCreateSecret ? (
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
            {admin.secrets.length === 0 ? t('companionSecretEmpty') : t('companionSecretHint')}{' '}
            <Link to="/secrets">{t('mailSecretLink')}</Link>
          </span>
        </div>
      </div>
      {showNewSecret ? (
        <fieldset className="fieldset mail-new-secret">
          <legend>{t('newSecretTitle')}</legend>
          <ErrorList messages={createSecret.error ? errorMessages(t, createSecret.error) : []} />
          <LabelSlugFields idPrefix={`${prefix}-ns`} state={ns} labelText={t('colLabel')} slugText={t('slugLabel')} />
          <div className="field">
            <label className="field-label" htmlFor={`${prefix}-ns-value`}>
              {t('companionClientSecret')}
            </label>
            <input
              id={`${prefix}-ns-value`}
              className="input"
              type="password"
              autoComplete="off"
              value={nsValue}
              onChange={(e) => setNsValue(e.target.value)}
            />
          </div>
          <div>
            <BusyButton
              type="button"
              className="btn"
              busy={createSecret.isPending}
              busyText={t('mailSaveBusy')}
              disabled={!ns.finalSlug || !nsValue}
              onClick={() => createSecret.mutate()}
            >
              {t('createAndSelect')}
            </BusyButton>
          </div>
        </fieldset>
      ) : null}
    </>
  )
}
