import { useId, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type { ImportRestTest, ReferentielImportDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CopyButton } from '../components/CopyButton'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { useSession } from '../hooks'
import type { AuthDraft, AuthField, AuthProblem } from './apiAuth'
import type { RestAuth } from './restRequest'

// Ce que les formats d'API de l'onglet Imports partagent : « API REST » (ticket cca4fc61)
// et « GraphQL » (ticket 28032759). Le secret se choisit (ou se crée sur place, comme sur
// les autres écrans) ; l'écran n'en connaît que la référence, le curl l'écrit `***`.
// L'import est fait au nom de la personne (ticket 8b109524) : elle y choisit ses secrets, les
// secrets partagés et, si elle administre les secrets, les secrets sans propriétaire ; « + »
// crée un secret à elle (un secret sans propriétaire pour qui administre les secrets).
// « Tester » demande l'appel au SERVEUR (jamais depuis le navigateur). Clé d'API et client
// OAuth2 (ticket 9f2bbf44) : leurs réglages non secrets se font sous le secret
// (`ApiAuthFields`) et vont dans la déclaration ; le jeton OAuth2 est demandé par le
// serveur, jamais par le navigateur.

const SECRETS_QUERY = ['secrets', 'choices', 'import-rest']
const USER_TOKEN = 'user_token'

/** Les secrets utilisables (catégories que l'appel sait porter : Bearer, Basic, clé d'API,
 * client OAuth2), celui choisi, l'authentification qu'il porte (pour le curl et les
 * réglages), et s'il a disparu ou n'est pas accessible à la personne. */
export function useApiSecret(detail: ReferentielImportDetail, secret: string) {
  const usable = detail.secret_categories ?? {}
  const secrets = useQuery({ queryKey: SECRETS_QUERY, queryFn: () => api.listSecretChoices(), retry: false })
  const choices = (secrets.data?.secrets ?? []).filter((s) => s.category in usable)
  const chosen = choices.find((s) => s.slug === secret)
  /** L'authentification que porte un secret (`category` : celle d'un secret tout juste créé,
   * pas encore dans la liste). */
  const kindOf = (slug: string, category?: string): RestAuth => {
    if (!slug) return null
    const found = category ?? choices.find((s) => s.slug === slug)?.category ?? (slug === detail.secret ? detail.secret_category : null)
    return found && usable[found] ? usable[found] : 'other'
  }
  const auth = kindOf(secret)
  // Partage jamais réglé (décision de Gael, ticket 1491e6ba) : bloquant comme un secret
  // disparu, mais dit à part, avec ce qu'il faut faire.
  const unshared = secret !== '' && secret === detail.secret && detail.secret_unshared === true
  const missing = (secret !== '' && secret === detail.secret && detail.secret_missing === true) || unshared
  const [creating, setCreating] = useState(false)
  return {
    usable,
    categories: secrets.data?.categories ?? {},
    inputs: secrets.data?.category_inputs ?? {},
    choices,
    chosen,
    auth,
    kindOf,
    missing,
    unshared,
    secret,
    creating,
    setCreating,
  }
}

export type ApiSecret = ReturnType<typeof useApiSecret>

/** La liste des secrets, et « + » qui ouvre la création sur place. */
export function ApiSecretSelect({
  state,
  readOnly,
  onChange,
}: {
  state: ApiSecret
  readOnly: boolean
  onChange: (secret: string) => void
}) {
  const { t } = useTranslation()
  const id = useId()
  /** À qui est le secret proposé : à la personne, ou partagé par l'administrateur. */
  const named = (s: ApiSecret['choices'][number]) => {
    const name = `${s.label} (${s.slug})`
    if (s.mine) return t('secretChoiceMine', { name })
    return s.shared ? t('secretChoiceShared', { name }) : name
  }
  return (
    <div className="field">
      <label className="field-label" htmlFor={`${id}-secret`}>
        {t('refImportRestSecret')}
      </label>
      <div className="field-inline">
        <select
          id={`${id}-secret`}
          className="select"
          value={state.secret}
          disabled={readOnly}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">{t('refImportRestSecretNone')}</option>
          {state.choices.map((s) => (
            <option key={s.slug} value={s.slug}>
              {named(s)}
            </option>
          ))}
          {state.secret && !state.chosen ? (
            // Le secret désigné, hors de la liste : supprimé, ou pas accessible à la personne.
            <option value={state.secret}>
              {state.missing ? t('refImportRestSecretGone', { secret: state.secret }) : state.secret}
            </option>
          ) : null}
        </select>
        {!readOnly ? (
          <button
            type="button"
            className="btn"
            aria-label={t('newSecretTitle')}
            title={t('newSecretTitle')}
            onClick={() => state.setCreating((v) => !v)}
          >
            +
          </button>
        ) : null}
      </div>
      <span className="field-hint">{t('refImportRestSecretHint')}</span>
    </div>
  )
}

/** Les libellés des champs d'un secret selon ce qu'il porte : identifiant et mot de passe
 * (Basic), identifiant et secret du client (OAuth2), clé d'API, jeton. */
function secretLabels(auth: RestAuth): { user: string; value: string } {
  if (auth === 'oauth2') return { user: 'refImportRestSecretClientId', value: 'refImportRestSecretClientSecret' }
  if (auth === 'basic') return { user: 'refImportRestSecretUser', value: 'refImportRestSecretPassword' }
  if (auth === 'apikey') return { user: '', value: 'refImportRestSecretKey' }
  return { user: '', value: 'refImportRestSecretToken' }
}

/** Sous la ligne contrat / secret : l'alerte du secret disparu, et la création d'un
 * secret sur place, puis sa sélection (`onChange` reçoit aussi sa catégorie : le secret
 * n'est pas encore dans la liste). */
export function ApiSecretPanel({
  state,
  onChange,
}: {
  state: ApiSecret
  onChange: (secret: string, category: string) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const id = useId()
  const session = useSession()
  // Qui administre les secrets crée, comme avant, un secret sans propriétaire ; les autres
  // créent un secret à eux (« Mes secrets »).
  const admin = globalCapabilities(session.data).includes('secrets:write')
  const pair = useLabelSlug()
  const [kind, setKind] = useState('api_token')
  const [username, setUsername] = useState('')
  const [value, setValue] = useState('')
  const auth = state.usable[kind] ?? null
  // Deux champs (identifiant en clair, secret masqué) que le serveur range ensemble.
  const twoFields = state.inputs[kind] === USER_TOKEN || auth === 'basic' || auth === 'oauth2'
  const labels = secretLabels(auth)
  const create = useMutation({
    mutationFn: () =>
      (admin ? api.createSecret : api.createMySecret)({
        slug: pair.finalSlug,
        label: pair.label.trim(),
        category: kind,
        value,
        ...(twoFields ? { username: username.trim() } : {}),
      }),
    onSuccess: async (created) => {
      onChange(created.slug, kind)
      state.setCreating(false)
      pair.reset()
      setUsername('')
      setValue('')
      await queryClient.invalidateQueries({ queryKey: ['secrets'] })
    },
  })
  return (
    <>
      {state.missing ? (
        <p className="text-warn" role="alert">
          {state.unshared
            ? t('refImportRestSecretUnshared', { secret: state.secret })
            : t('refImportRestSecretMissing', { secret: state.secret })}
        </p>
      ) : null}
      {state.creating ? (
        <fieldset className="fieldset">
          <legend>{t('newSecretTitle')}</legend>
          <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
          <LabelSlugFields idPrefix={`${id}-ns`} state={pair} labelText={t('colLabel')} slugText={t('slugLabel')} />
          <div className="field">
            <label className="field-label" htmlFor={`${id}-ns-kind`}>
              {t('refImportRestSecretKind')}
            </label>
            <select id={`${id}-ns-kind`} className="select" value={kind} onChange={(e) => setKind(e.target.value)}>
              {Object.keys(state.usable).map((cat) => (
                <option key={cat} value={cat}>
                  {t(`refImportRestSecretKind_${cat}`, { defaultValue: state.categories[cat] ?? cat })}
                </option>
              ))}
            </select>
          </div>
          {twoFields ? (
            <div className="field">
              <label className="field-label" htmlFor={`${id}-ns-user`}>
                {t(labels.user || 'refImportRestSecretUser')}
              </label>
              <input
                id={`${id}-ns-user`}
                className="input"
                autoComplete="off"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
              />
            </div>
          ) : null}
          <div className="field">
            <label className="field-label" htmlFor={`${id}-ns-value`}>
              {t(labels.value)}
            </label>
            <input
              id={`${id}-ns-value`}
              className="input"
              type="password"
              autoComplete="new-password"
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
          </div>
          <div>
            <BusyButton
              type="button"
              className="btn"
              busy={create.isPending}
              busyText={t('refSaveBusy')}
              disabled={!pair.label.trim() || !pair.finalSlug || !value || (twoFields && !username.trim())}
              onClick={() => create.mutate()}
            >
              {t('createAndSelect')}
            </BusyButton>
          </div>
        </fieldset>
      ) : null}
    </>
  )
}

/** La ligne de commentaire au-dessus du curl d'un client OAuth2 (ticket 9f2bbf44) : le jeton
 * envoyé en Bearer est obtenu par le serveur auprès de l'adresse du jeton. */
export function authNote(t: TFunction, auth: RestAuth, settings: AuthDraft): string {
  if (auth !== 'oauth2') return ''
  return `# ${t('refImportApiAuthOauthNote', { url: settings.token_url.trim() || '?' })}`
}

/** Les réglages non secrets d'une clé d'API (nom, emplacement) ou d'un client OAuth2
 * (adresse du jeton, portée, audience, envoi de l'identifiant), sous le secret choisi ;
 * rien pour les autres secrets. Ils vont dans la déclaration de l'import. */
export function ApiAuthFields({
  auth,
  draft,
  readOnly,
  problems,
  onChange,
}: {
  auth: RestAuth
  draft: AuthDraft
  readOnly: boolean
  /** Les champs à corriger (`checkAuth`). */
  problems: AuthProblem[]
  onChange: (next: AuthDraft) => void
}) {
  const { t } = useTranslation()
  const id = useId()
  if (auth !== 'apikey' && auth !== 'oauth2') return null
  const set = (patch: Partial<AuthDraft>) => onChange({ ...draft, ...patch })
  const problem = (field: AuthField) => problems.find((p) => p.field === field)
  const text = (field: AuthField, label: string, hint: string, placeholder: string) => {
    const found = problem(field)
    return (
      <div className="field">
        <label className="field-label" htmlFor={`${id}-${field}`}>
          {label}
        </label>
        <input
          id={`${id}-${field}`}
          className="input mono"
          autoComplete="off"
          value={draft[field]}
          readOnly={readOnly}
          placeholder={placeholder}
          aria-invalid={found !== undefined}
          aria-describedby={`${id}-${field}-hint`}
          onChange={(e) => set({ [field]: e.target.value })}
        />
        {found ? (
          <span className="field-error text-danger" role="alert">
            {t(`refImportApiAuthProblem_${found.code}`, { field: label })}
          </span>
        ) : null}
        <span id={`${id}-${field}-hint`} className="field-hint">
          {hint}
        </span>
      </div>
    )
  }
  return (
    <fieldset className="fieldset">
      <legend>{t(auth === 'apikey' ? 'refImportApiAuthKeyTitle' : 'refImportApiAuthOauthTitle')}</legend>
      <p className="field-hint">{t('refImportApiAuthHint')}</p>
      {auth === 'apikey' ? (
        <div className="form-grid">
          {text(
            'name',
            t(draft.location === 'query' ? 'refImportApiAuthParamName' : 'refImportApiAuthHeaderName'),
            t('refImportApiAuthNameHint'),
            draft.location === 'query' ? 'api_key' : 'X-API-Key',
          )}
          <div className="field">
            <label className="field-label" htmlFor={`${id}-location`}>
              {t('refImportApiAuthLocation')}
            </label>
            <select
              id={`${id}-location`}
              className="select"
              value={draft.location}
              disabled={readOnly}
              onChange={(e) => set({ location: e.target.value === 'query' ? 'query' : 'header' })}
            >
              <option value="header">{t('refImportApiAuthLocation_header')}</option>
              <option value="query">{t('refImportApiAuthLocation_query')}</option>
            </select>
          </div>
        </div>
      ) : (
        <div className="form-grid">
          {text('token_url', t('refImportApiAuthTokenUrl'), t('refImportApiAuthTokenUrlHint'), 'https://')}
          {text('scope', t('refImportApiAuthScope'), t('refImportApiAuthOptional'), '')}
          {text('audience', t('refImportApiAuthAudience'), t('refImportApiAuthAudienceHint'), '')}
          <div className="field">
            <label className="field-label" htmlFor={`${id}-client-auth`}>
              {t('refImportApiAuthClientAuth')}
            </label>
            <select
              id={`${id}-client-auth`}
              className="select"
              value={draft.client_auth}
              disabled={readOnly}
              onChange={(e) => set({ client_auth: e.target.value === 'body' ? 'body' : 'basic' })}
            >
              <option value="basic">{t('refImportApiAuthClientAuth_basic')}</option>
              <option value="body">{t('refImportApiAuthClientAuth_body')}</option>
            </select>
          </div>
        </div>
      )}
    </fieldset>
  )
}

/** L'équivalent curl, en lecture seule, avec « Copier » ; `curl` vide : la requête est à
 * corriger. */
export function CurlBlock({ curl }: { curl: string }) {
  const { t } = useTranslation()
  const id = useId()
  return (
    <div className="field">
      <div className="row">
        <span className="field-label" id={`${id}-curl`}>
          {t('refImportRestCurl')}
        </span>
        {curl ? <CopyButton text={curl} /> : null}
      </div>
      {curl ? (
        <pre className="code-block" aria-labelledby={`${id}-curl`}>
          {curl}
        </pre>
      ) : (
        <p className="muted small">{t('refImportRestCurlNone')}</p>
      )}
    </div>
  )
}

/** « Tester », le statut de la dernière réponse, ou le refus du serveur. */
export function ApiTestRow({
  onTest,
  testing,
  disabled,
  tested,
  testError,
}: {
  onTest: () => void
  testing: boolean
  disabled: boolean
  tested: ImportRestTest | null
  testError: unknown
}) {
  const { t } = useTranslation()
  return (
    <>
      <div className="row">
        <BusyButton
          type="button"
          className="btn btn-primary"
          busy={testing}
          busyText={t('refImportRestTestBusy')}
          disabled={disabled}
          onClick={onTest}
        >
          {t('refImportRestTest')}
        </BusyButton>
        {tested && !testError ? (
          <span className="text-ok small" role="status">
            {t('refImportRestTested', {
              status: tested.status,
              reason: tested.reason,
              duration: tested.duration_ms,
              count: tested.count,
            })}
          </span>
        ) : null}
        {tested && !testError && tested.pagination && tested.pagination !== 'none' ? (
          // Pagination (ticket 1d19915c) : « Tester » n'a lu que la première page.
          <span className="small raw-break" role="status">
            {tested.next ? t('refImportApiNextFound', { next: tested.next }) : t('refImportApiSinglePage')}
          </span>
        ) : null}
      </div>
      <ErrorList messages={testError ? errorMessages(t, testError) : []} />
    </>
  )
}
