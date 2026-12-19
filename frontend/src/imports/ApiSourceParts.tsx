import { useId } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import type { ApiAuthMode, ImportRestTest, ReferentielImportDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CopyButton } from '../components/CopyButton'
import { ErrorList } from '../components/ErrorList'
import { authDraftOf } from './apiAuth'
import type { AuthDraft, AuthField, AuthProblem } from './apiAuth'
import type { RestAuth } from './restRequest'

// Ce que les formats d'API de l'onglet Imports partagent : « API REST » (ticket cca4fc61)
// et « GraphQL » (ticket 28032759). Depuis le ticket 06e4a2f2 (epic « Connexions
// d'espace »), l'import cite une **connexion d'API de l'espace** : son adresse de base,
// son authentification et son secret ; l'import n'y ajoute qu'un chemin. Qui déclare des
// sources dans l'espace (`sources:declare`) ou l'administre choisit la connexion ; les
// autres lancent l'import avec celle enregistrée. Le secret ne se voit jamais, le curl
// l'écrit `***`. « Tester » demande l'appel au SERVEUR (jamais depuis le navigateur), qui
// relit la connexion dans l'espace de l'import à chaque appel.

// Les capacités qui permettent de lister et de choisir les connexions de l'espace.
const CHOOSE = ['sources:declare', 'spaces:admin']

/** L'authentification que porte un mode de connexion, pour le curl. */
export function modeAuth(mode: ApiAuthMode | string | null | undefined): RestAuth {
  if (!mode || mode === 'none') return null
  if (mode === 'bearer' || mode === 'basic' || mode === 'apikey' || mode === 'oauth2') return mode
  return 'other'
}

interface ShownConnection {
  slug: string
  label: string
  base_url: string
  auth_mode: string
  auth: Record<string, unknown>
}

/** Les connexions d'API de l'espace que la personne peut choisir, celle choisie (relue dans
 * la liste, ou celle enregistrée telle que la fiche de l'import la décrit pour qui ne peut
 * pas lister), son adresse de base et son authentification (pour le curl), et si elle
 * manque dans l'espace. */
export function useApiConnection(spaceId: string, detail: ReferentielImportDetail, connection: string) {
  const me = useQuery({ queryKey: ['space-me', spaceId], queryFn: () => api.mySpaceCapabilities(spaceId) })
  const canChoose = (me.data?.capabilities ?? []).some((c) => CHOOSE.includes(c))
  const list = useQuery({
    queryKey: ['space-connections', spaceId],
    queryFn: () => api.listSpaceConnections(spaceId),
    enabled: canChoose,
    retry: false,
  })
  const choices = list.data?.apis ?? []
  const listed = choices.find((c) => c.slug === connection)
  const saved: ShownConnection | null =
    connection !== '' && connection === detail.connection && !detail.connection_missing && detail.connection_base_url
      ? {
          slug: connection,
          label: detail.connection_label ?? connection,
          base_url: detail.connection_base_url,
          auth_mode: detail.connection_auth_mode ?? 'none',
          auth: detail.connection_auth ?? {},
        }
      : null
  const chosen: ShownConnection | null = listed ?? saved
  const missing =
    connection !== '' &&
    (connection === detail.connection ? detail.connection_missing === true : list.isSuccess && listed === undefined)
  return {
    connection,
    canChoose,
    choices,
    listed: list.isSuccess,
    chosen,
    missing,
    base: chosen?.base_url ?? '',
    auth: modeAuth(chosen?.auth_mode),
    settings: authDraftOf(chosen?.auth),
  }
}

export type ApiConnectionState = ReturnType<typeof useApiConnection>

/** La liste des connexions d'API de l'espace ; sans le droit de choisir, celle enregistrée
 * seulement. Sous elle : l'adresse de base où part l'appel. */
export function ApiConnectionSelect({
  state,
  readOnly,
  onChange,
}: {
  state: ApiConnectionState
  readOnly: boolean
  onChange: (connection: string) => void
}) {
  const { t } = useTranslation()
  const id = useId()
  const inList = state.choices.some((c) => c.slug === state.connection)
  return (
    <div className="field">
      <label className="field-label" htmlFor={`${id}-connection`}>
        {t('refImportApiConnection')}
      </label>
      <select
        id={`${id}-connection`}
        className="select"
        value={state.connection}
        disabled={readOnly || !state.canChoose}
        aria-describedby={`${id}-connection-hint`}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">{t('refImportApiConnectionNone')}</option>
        {state.choices.map((c) => (
          <option key={c.slug} value={c.slug}>
            {`${c.label} (${c.slug})`}
          </option>
        ))}
        {state.connection && !inList ? (
          // La connexion désignée, hors de la liste : absente de l'espace, ou la personne ne
          // peut pas lister ses connexions.
          <option value={state.connection}>
            {state.missing
              ? t('refImportApiConnectionGone', { connection: state.connection })
              : `${state.chosen?.label ?? state.connection} (${state.connection})`}
          </option>
        ) : null}
      </select>
      {state.chosen ? (
        <span className="field-hint mono raw-break">{t('refImportApiConnectionBase', { url: state.chosen.base_url })}</span>
      ) : null}
      <span id={`${id}-connection-hint`} className="field-hint">
        {state.canChoose
          ? state.listed && state.choices.length === 0
            ? t('refImportApiConnectionEmpty')
            : t('refImportApiConnectionHint')
          : t('refImportApiConnectionHintFixed')}
      </span>
    </div>
  )
}

/** Sous la ligne contrat / connexion : la connexion absente de l'espace, et l'ancien
 * format (secret, adresse complète ou réglages d'authentification dans la déclaration),
 * refusé tant que l'import n'est pas enregistré avec une connexion. */
export function ApiConnectionNotice({ state, detail }: { state: ApiConnectionState; detail: ReferentielImportDetail }) {
  const { t } = useTranslation()
  const legacy = detail.legacy ?? []
  return (
    <>
      {legacy.length > 0 ? (
        <p className="text-warn" role="alert">
          {t('refImportApiLegacy', { keys: legacy.join(', ') })}
        </p>
      ) : null}
      {state.missing ? (
        <p className="text-warn" role="alert">
          {t('refImportApiConnectionMissing', { connection: state.connection })}
        </p>
      ) : null}
    </>
  )
}

/** La ligne de commentaire au-dessus du curl d'un client OAuth2 (ticket 9f2bbf44) : le jeton
 * envoyé en Bearer est obtenu par le serveur auprès de l'adresse du jeton de la connexion. */
export function authNote(t: TFunction, auth: RestAuth, settings: AuthDraft): string {
  if (auth !== 'oauth2') return ''
  return `# ${t('refImportApiAuthOauthNote', { url: settings.token_url.trim() || '?' })}`
}

/** Les réglages non secrets d'une clé d'API (nom, emplacement) ou d'un client OAuth2
 * (adresse du jeton, portée, audience, envoi de l'identifiant) ; rien pour les autres
 * modes. Ils sont ceux de la connexion d'API de l'espace (ticket 06e4a2f2), et se
 * règlent dans son formulaire (`SpaceConnectionsSection`). */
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

/** L'équivalent curl, en lecture seule, avec « Copier » ; `curl` vide : `empty` dit
 * pourquoi (requête à corriger, connexion à choisir). */
export function CurlBlock({ curl, empty }: { curl: string; empty?: string }) {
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
        <p className="muted small">{empty ?? t('refImportRestCurlNone')}</p>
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
