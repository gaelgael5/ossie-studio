import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import type { DbEngineSpec } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { ConnectionSpaceField } from '../components/ConnectionOwnership'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { BusyButton } from '../components/BusyButton'
import { CopyButton } from '../components/CopyButton'
import { ErrorList } from '../components/ErrorList'

// Connexion à une org Salesforce (ticket 8f6ce237). Deux modes au choix :
// - compte technique (OAuth client credentials) : vérifié puis enregistré, comme une
//   connexion de base ;
// - connexion utilisateur (OAuth web, PKCE) : la personne part s'identifier chez
//   Salesforce et revient sur la page ; rien n'est enregistré avant son retour.
// Aucun jeton ne passe par l'interface : le secret client est choisi dans la liste des
// secrets, le jeton de rafraîchissement est rangé par le serveur.

export const SF_MODE_CLIENT = 'client_credentials'
export const SF_MODE_USER = 'user'

/** Le départ vers Salesforce (isolé pour les tests, comme `mcpNavigation`). */
export const salesforceNavigation = {
  go: (url: string) => window.location.assign(url),
}

/** Ce que la popup garde le temps de l'aller-retour chez Salesforce : la saisie en
 * clair, jamais un secret. Si la personne revient avec un refus, la popup se rouvre
 * telle qu'elle l'avait laissée. */
export interface SalesforceDraft {
  label: string
  slug: string
  domain: string
  clientId: string
  secretSlug: string
  /** L'espace choisi (ticket 88bc0595). */
  spaceId?: string
}

const DRAFT_KEY = 'ossie.salesforceDraft'

export function saveSalesforceDraft(draft: SalesforceDraft): void {
  try {
    sessionStorage.setItem(DRAFT_KEY, JSON.stringify(draft))
  } catch {
    // Stockage indisponible : la popup se rouvrira vide.
  }
}

/** Lit la saisie gardée, sans l'effacer (lecture sans effet : React peut l'appeler deux
 * fois). `clearSalesforceDraft` l'efface quand elle a servi. */
export function readSalesforceDraft(): SalesforceDraft | null {
  try {
    const raw = sessionStorage.getItem(DRAFT_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<SalesforceDraft>
    return {
      label: String(parsed.label ?? ''),
      slug: String(parsed.slug ?? ''),
      domain: String(parsed.domain ?? ''),
      clientId: String(parsed.clientId ?? ''),
      secretSlug: String(parsed.secretSlug ?? ''),
      spaceId: String(parsed.spaceId ?? ''),
    }
  } catch {
    return null
  }
}

export function clearSalesforceDraft(): void {
  try {
    sessionStorage.removeItem(DRAFT_KEY)
  } catch {
    // Stockage indisponible : rien à effacer.
  }
}

// L'adresse de retour peut avoir été écrite par n'importe qui : seuls les refus connus
// s'affichent, tout autre texte devient l'échec générique.
const KNOWN_ERROR = /^(sf|db)_[a-z_]+$/

export function salesforceReturnError(t: TFunction, code: string): string {
  const known = KNOWN_ERROR.test(code) ? code : 'sf_oauth_failed'
  return translateError(t, { error: known, error_args: {} })
}

export function SalesforcePopup({
  spec,
  onClose,
  invalidate,
  draft,
  returnError,
}: {
  spec: DbEngineSpec
  onClose: () => void
  invalidate: () => Promise<void>
  /** Saisie d'avant le départ chez Salesforce, quand la personne revient avec un refus. */
  draft?: SalesforceDraft | null
  returnError?: string
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const conn = useLabelSlug(draft ? { label: draft.label, slug: draft.slug } : undefined)
  const [mode, setMode] = useState(draft ? SF_MODE_USER : SF_MODE_CLIENT)
  const [domain, setDomain] = useState(draft?.domain ?? '')
  const [clientId, setClientId] = useState(draft?.clientId ?? '')
  const [secretSlug, setSecretSlug] = useState(draft?.secretSlug ?? '')
  const [spaceId, setSpaceId] = useState(draft?.spaceId ?? '')
  const [showNew, setShowNew] = useState(false)
  const ns = useLabelSlug()
  const [nsValue, setNsValue] = useState('')
  const [nsVerified, setNsVerified] = useState('')

  const setup = useQuery({ queryKey: ['salesforce-setup'], queryFn: api.salesforceSetup })
  const secrets = useQuery({
    queryKey: ['secrets', 'choices', spec.secret_category],
    queryFn: () => api.listSecretChoices(spec.secret_category, 'person'),
  })
  const choices = secrets.data?.secrets ?? []
  const params = { domain, client_id: clientId, mode }
  const isUser = mode === SF_MODE_USER

  const create = useMutation({
    mutationFn: () =>
      api.createDbConnection({
        label: conn.label,
        slug: conn.finalSlug,
        engine: spec.engine,
        params,
        secret_slug: secretSlug,
        space_id: spaceId,
      }),
    onSuccess: async () => {
      await invalidate()
      onClose()
    },
  })
  const connect = useMutation({
    mutationFn: () =>
      api.startSalesforceOAuth({
        label: conn.label,
        slug: conn.finalSlug,
        domain,
        client_id: clientId,
        secret_slug: secretSlug,
        space_id: spaceId,
      }),
    onSuccess: (res) => {
      saveSalesforceDraft({ label: conn.label, slug: conn.finalSlug, domain, clientId, secretSlug, spaceId })
      salesforceNavigation.go(res.url)
    },
  })
  const createSecret = useMutation({
    mutationFn: () =>
      api.createMySecret({
        slug: ns.finalSlug,
        label: ns.label,
        category: spec.secret_category,
        value: nsValue,
        // Compte technique : le secret est éprouvé avec la saisie avant d'être rangé.
        // Connexion utilisateur : il ne peut l'être qu'au retour de Salesforce.
        ...(isUser ? {} : { verify: { engine: spec.engine, params } }),
      }),
    onMutate: () => setNsVerified(''),
    onSuccess: async (res) => {
      setNsVerified(
        isUser
          ? t('sfSecretStored')
          : t('secretVerified', { identity: res.identity ?? '', version: res.server_version ?? '' }),
      )
      setSecretSlug(ns.finalSlug)
      setShowNew(false)
      ns.reset()
      setNsValue('')
      await queryClient.invalidateQueries({ queryKey: ['secrets'] })
    },
  })
  const errors = [
    ...(returnError && !create.error && !connect.error && !createSecret.error ? [returnError] : []),
    ...[create.error, connect.error, createSecret.error].flatMap((e) => (e ? errorMessages(t, e) : [])),
  ]
  const callbackUrl = setup.data?.callback_url ?? ''

  return (
    <section role="dialog" aria-label={t('sfPopupTitle')} className="panel panel-form stack">
      <div className="panel-head">
        <h3 className="panel-title">{t('sfPopupTitle')}</h3>
        <button type="button" className="btn btn-sm" onClick={onClose}>
          {t('cancel')}
        </button>
      </div>
      <ErrorList messages={errors} />
      <p className="info-note">{t('sfAppHelp')}</p>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (isUser) connect.mutate()
          else create.mutate()
        }}
      >
        <LabelSlugFields idPrefix="sf" state={conn} labelText={t('colLabel')} slugText={t('slugLabel')} />
        <ConnectionSpaceField id="sf-space" value={spaceId} onChange={setSpaceId} />
        <fieldset className="fieldset">
          <legend>{t('sfModeLegend')}</legend>
          <label className="check">
            <input
              type="radio"
              name="sf-mode"
              checked={!isUser}
              onChange={() => setMode(SF_MODE_CLIENT)}
            />
            {t('sfMode_client_credentials')}
          </label>
          <p className="field-hint">{t('sfModeHelp_client_credentials')}</p>
          <label className="check">
            <input type="radio" name="sf-mode" checked={isUser} onChange={() => setMode(SF_MODE_USER)} />
            {t('sfMode_user')}
          </label>
          <p className="field-hint">{t('sfModeHelp_user')}</p>
        </fieldset>
        <div className="field">
          <label className="field-label" htmlFor="sf-domain">
            {t('dbField_domain')}
          </label>
          <input
            id="sf-domain"
            className="input"
            type="text"
            placeholder="https://mon-domaine.my.salesforce.com"
            value={domain}
            onChange={(e) => setDomain(e.target.value)}
          />
          <p className="field-hint">{t('sfDomainHelp')}</p>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="sf-client-id">
            {t('dbField_client_id')}
          </label>
          <input
            id="sf-client-id"
            className="input"
            type="text"
            value={clientId}
            onChange={(e) => setClientId(e.target.value)}
          />
        </div>
        <div className="field">
          <label className="field-label" htmlFor="sf-secret">
            {t('sfSecretLabel')}
          </label>
          <div className="field-inline">
            <select id="sf-secret" className="select" value={secretSlug} onChange={(e) => setSecretSlug(e.target.value)}>
              <option value="">{choices.length > 0 ? t('chooseSecret') : t('sfNoSecret')}</option>
              {choices.map((s) => (
                <option key={s.slug} value={s.slug}>
                  {s.label} ({s.slug})
                </option>
              ))}
            </select>
            <button type="button" className="btn" aria-label={t('newSecretTitle')} onClick={() => setShowNew((v) => !v)}>
              +
            </button>
          </div>
        </div>
        {showNew ? (
          <fieldset className="fieldset">
            <legend>{t('newSecretTitle')}</legend>
            <LabelSlugFields idPrefix="sf-ns" state={ns} labelText={t('colLabel')} slugText={t('slugLabel')} />
            <div className="field">
              <label className="field-label" htmlFor="sf-ns-value">
                {t('sfSecretValueLabel')}
              </label>
              <input
                id="sf-ns-value"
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
                busyText={t('verifyRunning')}
                disabled={!ns.finalSlug || !nsValue}
                onClick={() => createSecret.mutate()}
              >
                {isUser ? t('sfSecretCreate') : t('testAndCreate')}
              </BusyButton>
            </div>
          </fieldset>
        ) : null}
        {nsVerified ? <p className="badge badge-ok">{nsVerified}</p> : null}
        {isUser ? (
          <div className="field">
            <span className="field-label">{t('sfCallbackLabel')}</span>
            <div className="field-inline">
              <code data-testid="sf-callback-url">{callbackUrl}</code>
              {callbackUrl ? <CopyButton text={callbackUrl} /> : null}
            </div>
            <p className="field-hint">{t('sfCallbackHelp')}</p>
          </div>
        ) : null}
        {isUser ? <p className="info-note">{t('sfUserRightsNote')}</p> : null}
        <div>
          {isUser ? (
            <BusyButton type="submit" className="btn btn-primary" busy={connect.isPending} busyText={t('sfConnecting')}>
              {t('sfConnect')}
            </BusyButton>
          ) : (
            <BusyButton type="submit" className="btn btn-primary" busy={create.isPending} busyText={t('verifyRunning')}>
              {t('verifyAndSave')}
            </BusyButton>
          )}
        </div>
      </form>
    </section>
  )
}
