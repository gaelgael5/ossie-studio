import { useState } from 'react'
import type { ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useGlobalCan } from '../hooks'
import { api } from '../apiClient'
import type {
  ApiAuthMode,
  DbEngineSpec,
  ForgeSpec,
  SpaceApiConnection,
  SpaceDbConnection,
  SpaceForgeConnection,
} from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ConnectionStatus } from '../components/ConnectionStatus'
import { ErrorList } from '../components/ErrorList'
import { forgeName } from '../components/ForgePopup'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { ApiAuthFields, modeAuth } from '../imports/ApiSourceParts'
import { authDocument, authDraftOf, authForKind, checkAuth } from '../imports/apiAuth'

// Connexions de l'espace (epic 20eafba0, ticket bafcd5de, décisions de Gael des 17 et
// 18/12/2026) : elles appartiennent à l'espace et ne servent que dans lui.
// - qui administre l'espace (`spaces:admin`) les crée, les modifie, change leur secret et
//   les supprime ;
// - qui y déclare des sources (`sources:declare`) les voit et les teste ;
// - le secret se saisit en valeur et ne se relit jamais : à la modification, un champ vide
//   garde l'actuel. Le serveur exige de le saisir de nouveau quand l'adresse change.
// Le serveur redemande ces droits à chaque appel ; l'écran ne fait que cacher les gestes.
// Connexions d'API (ticket 06e4a2f2) : l'adresse de base, l'authentification et le secret
// que citent les imports par API de l'espace ; l'import n'y ajoute qu'un chemin.

const USE = ['sources:declare', 'spaces:admin']

type Editing =
  | { kind: 'forge'; spec: ForgeSpec; connection?: SpaceForgeConnection }
  | { kind: 'database'; spec: DbEngineSpec; connection?: SpaceDbConnection }
  | { kind: 'api'; connection?: SpaceApiConnection }

type Kind = 'forge' | 'database' | 'api'

const API_MODES: ApiAuthMode[] = ['none', 'bearer', 'basic', 'apikey', 'oauth2']

const engineName = (t: (k: string) => string, engine: string) => t(`dbEngine_${engine}`)

export function SpaceConnectionsSection({ spaceId }: { spaceId: string }) {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const [messages, setMessages] = useState<string[]>([])
  const [editing, setEditing] = useState<Editing | null>(null)
  const [deleting, setDeleting] = useState('')
  const personalPage = useGlobalCan()('connections:read')

  const me = useQuery({ queryKey: ['space-me', spaceId], queryFn: () => api.mySpaceCapabilities(spaceId) })
  const canUse = (me.data?.capabilities ?? []).some((c) => USE.includes(c))
  const list = useQuery({
    queryKey: ['space-connections', spaceId],
    queryFn: () => api.listSpaceConnections(spaceId),
    enabled: canUse,
  })
  const canManage = list.data?.can_manage ?? false
  const kinds = useQuery({
    queryKey: ['space-connection-kinds', spaceId],
    queryFn: () => api.listSpaceConnectionKinds(spaceId),
    enabled: canManage,
  })
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['space-connections', spaceId] })
  const onError = (err: unknown) => setMessages(errorMessages(t, err))

  // Un refus de la forge ou de la base est une réponse 200 qui met la ligne à jour ; une
  // erreur de requête s'affiche.
  const test = useMutation({
    mutationFn: async (target: { kind: Kind; id: string }) => {
      if (target.kind === 'forge') await api.testSpaceForge(spaceId, target.id)
      else if (target.kind === 'api') await api.testSpaceApi(spaceId, target.id)
      else await api.testSpaceDatabase(spaceId, target.id)
    },
    onMutate: () => setMessages([]),
    onSuccess: invalidate,
    onError,
  })
  const remove = useMutation({
    mutationFn: (target: { kind: Kind; id: string }) =>
      target.kind === 'forge'
        ? api.deleteSpaceForge(spaceId, target.id)
        : target.kind === 'api'
          ? api.deleteSpaceApi(spaceId, target.id)
          : api.deleteSpaceDatabase(spaceId, target.id),
    onSuccess: async () => {
      setDeleting('')
      await invalidate()
    },
    onError,
  })

  if (!canUse || !list.data) return null
  const forgeSpecs = kinds.data?.forges ?? []
  const engineSpecs = kinds.data?.engines ?? []
  const formatDate = (iso: string | null) =>
    iso ? new Intl.DateTimeFormat(i18n.resolvedLanguage).format(new Date(iso)) : t('neverChecked')
  const open = (next: Editing) => {
    setMessages([])
    setDeleting('')
    setEditing(next)
  }

  // `canDelete` faux : la connexion du dépôt de l'espace, que le serveur refuse de
  // supprimer (ticket fd8c350e) ; le geste n'est pas proposé.
  const actions = (
    kind: Kind,
    id: string,
    label: string,
    onEdit?: () => void,
    canDelete = true,
  ) => (
    <div className="actions">
      <BusyButton
        type="button"
        className="btn btn-sm"
        busy={test.isPending && test.variables?.id === id}
        busyText={t('testRunning')}
        aria-label={t('spaceConnectionTestNamed', { label })}
        onClick={() => test.mutate({ kind, id })}
      >
        {t('test')}
      </BusyButton>
      {canManage ? (
        <>
          <button
            type="button"
            className="btn btn-sm"
            aria-label={t('editConnectionNamed', { label })}
            disabled={!onEdit}
            onClick={onEdit}
          >
            {t('spaceConnectionEdit')}
          </button>
          {!canDelete ? null : deleting === id ? (
            <span className="actions">
              <span>{t('spaceConnectionDeleteConfirm', { label })}</span>
              <button
                type="button"
                className="btn btn-sm btn-danger"
                disabled={remove.isPending}
                onClick={() => remove.mutate({ kind, id })}
              >
                {t('confirmDelete')}
              </button>
              <button type="button" className="btn btn-sm" onClick={() => setDeleting('')}>
                {t('cancel')}
              </button>
            </span>
          ) : (
            <button
              type="button"
              className="btn btn-sm btn-danger"
              aria-label={t('spaceConnectionDeleteNamed', { label })}
              onClick={() => {
                setMessages([])
                setDeleting(id)
              }}
            >
              {t('delete')}
            </button>
          )}
        </>
      ) : null}
    </div>
  )

  const { forges, databases } = list.data
  const apis = list.data.apis ?? []
  return (
    <section className="page-section">
      <div className="section-head">
        <h2 className="section-title">{t('spaceConnectionsTitle')}</h2>
      </div>
      <p className="muted">{canManage ? t('spaceConnectionsIntroManage') : t('spaceConnectionsIntroUse')}</p>
      {/* Ticket afb659c1 : partagées ici, personnelles sur la page de chacun. */}
      <p className="muted">
        {t('spaceConnectionsPersonalNote')}{' '}
        {personalPage ? <Link to="/forges">{t('forgesTitle')}</Link> : t('forgesTitle')}
      </p>
      <ErrorList messages={messages} />

      <h3 className="panel-title">{t('spaceConnectionsForges')}</h3>
      {forges.length > 0 ? (
        <div className="panel table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('colLabel')}</th>
                <th>{t('colForge')}</th>
                <th>{t('colUrl')}</th>
                <th>{t('colIdentity')}</th>
                <th>{t('colStatus')}</th>
                <th>{t('colLastCheck')}</th>
                <th>{t('colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {forges.map((c) => {
                const spec = forgeSpecs.find((s) => s.forge === c.forge)
                return (
                  <tr key={c.id}>
                    <td>
                      {c.label}
                      {c.is_repo ? (
                        <>
                          {' '}
                          <span className="badge" title={t('spaceConnectionRepoNote')}>
                            {t('spaceConnectionRepoBadge')}
                          </span>
                        </>
                      ) : null}
                      <div className="mono muted small">{c.slug}</div>
                      <div className="muted small">{t('dbUsedBySources', { sources: c.used_by_sources })}</div>
                      {c.needs_feed_token ? (
                        <div className="muted small">
                          {t(c.has_feed_token ? 'spaceConnectionFeedTokenSet' : 'spaceConnectionFeedTokenNone')}
                        </div>
                      ) : null}
                    </td>
                    <td>{forgeName(t, c.forge)}</td>
                    <td>
                      <code>{c.url}</code>
                    </td>
                    <td>{c.identity}</td>
                    <td>
                      <ConnectionStatus status={c.last_status} errorCode={c.last_error_code} />
                    </td>
                    <td>{formatDate(c.last_checked_at)}</td>
                    <td>
                      {actions(
                        'forge',
                        c.id,
                        c.label,
                        spec ? () => open({ kind: 'forge', spec, connection: c }) : undefined,
                        !c.is_repo,
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="empty-note">{t('spaceConnectionsNoForge')}</div>
      )}
      {canManage && forgeSpecs.length > 0 ? (
        <div className="actions">
          {forgeSpecs.map((spec) => (
            <button key={spec.forge} type="button" className="btn btn-sm" onClick={() => open({ kind: 'forge', spec })}>
              {t('spaceConnectionsAddForge', { forge: forgeName(t, spec.forge) })}
            </button>
          ))}
        </div>
      ) : null}

      <h3 className="panel-title">{t('spaceConnectionsDatabases')}</h3>
      {databases.length > 0 ? (
        <div className="panel table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('colLabel')}</th>
                <th>{t('colEngine')}</th>
                <th>{t('colTarget')}</th>
                <th>{t('colIdentity')}</th>
                <th>{t('colStatus')}</th>
                <th>{t('colLastCheck')}</th>
                <th>{t('colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {databases.map((c) => {
                const spec = engineSpecs.find((s) => s.engine === c.engine)
                return (
                  <tr key={c.id}>
                    <td>
                      {c.label}
                      <div className="mono muted small">{c.slug}</div>
                      <div className="muted small">{t('dbUsedBySources', { sources: c.used_by_sources })}</div>
                    </td>
                    <td>{engineName(t, c.engine)}</td>
                    <td>
                      <code>{c.target}</code>
                    </td>
                    <td>{c.identity}</td>
                    <td>
                      <ConnectionStatus status={c.last_status} errorCode={c.last_error_code} />
                    </td>
                    <td>{formatDate(c.last_checked_at)}</td>
                    <td>
                      {actions(
                        'database',
                        c.id,
                        c.label,
                        spec ? () => open({ kind: 'database', spec, connection: c }) : undefined,
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="empty-note">{t('spaceConnectionsNoDatabase')}</div>
      )}
      {canManage && engineSpecs.length > 0 ? (
        <div className="actions">
          {engineSpecs.map((spec) => (
            <button
              key={spec.engine}
              type="button"
              className="btn btn-sm"
              onClick={() => open({ kind: 'database', spec })}
            >
              {t('spaceConnectionsAddDatabase', { engine: engineName(t, spec.engine) })}
            </button>
          ))}
        </div>
      ) : null}

      <h3 className="panel-title">{t('spaceConnectionsApis')}</h3>
      {apis.length > 0 ? (
        <div className="panel table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('colLabel')}</th>
                <th>{t('spaceApiBaseUrl')}</th>
                <th>{t('spaceApiAuthMode')}</th>
                <th>{t('colStatus')}</th>
                <th>{t('colLastCheck')}</th>
                <th>{t('colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {apis.map((c) => (
                <tr key={c.id}>
                  <td>
                    {c.label}
                    <div className="mono muted small">{c.slug}</div>
                    <div className="muted small">{t('spaceApiUsedByImports', { count: c.used_by_imports })}</div>
                  </td>
                  <td>
                    <code className="raw-break">{c.base_url}</code>
                  </td>
                  <td>{t(`spaceApiMode_${c.auth_mode}`, { defaultValue: c.auth_mode })}</td>
                  <td>
                    <ConnectionStatus status={c.last_status} errorCode={c.last_error_code} />
                  </td>
                  <td>{formatDate(c.last_checked_at)}</td>
                  <td>{actions('api', c.id, c.label, () => open({ kind: 'api', connection: c }))}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="empty-note">{t('spaceConnectionsNoApi')}</div>
      )}
      {canManage ? (
        <div className="actions">
          <button type="button" className="btn btn-sm" onClick={() => open({ kind: 'api' })}>
            {t('spaceConnectionsAddApi')}
          </button>
        </div>
      ) : null}

      {editing?.kind === 'forge' ? (
        <ForgeForm
          key={editing.connection?.id ?? `new-${editing.spec.forge}`}
          spaceId={spaceId}
          spec={editing.spec}
          connection={editing.connection}
          onClose={() => setEditing(null)}
          onSaved={invalidate}
        />
      ) : null}
      {editing?.kind === 'database' ? (
        <DatabaseForm
          key={editing.connection?.id ?? `new-${editing.spec.engine}`}
          spaceId={spaceId}
          spec={editing.spec}
          connection={editing.connection}
          onClose={() => setEditing(null)}
          onSaved={invalidate}
        />
      ) : null}
      {editing?.kind === 'api' ? (
        <ApiForm
          key={editing.connection?.id ?? 'new-api'}
          spaceId={spaceId}
          spec={null}
          connection={editing.connection}
          onClose={() => setEditing(null)}
          onSaved={invalidate}
        />
      ) : null}
    </section>
  )
}

interface FormProps<Spec, Item> {
  spaceId: string
  spec: Spec
  connection?: Item
  onClose: () => void
  onSaved: () => Promise<void>
}

/** Le champ du secret : saisi, jamais rendu. À la modification, vide garde l'actuel. */
function SecretField({
  id,
  label,
  value,
  onChange,
  editing,
}: {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
  editing: boolean
}) {
  const { t } = useTranslation()
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {label}
      </label>
      <input
        id={id}
        className="input"
        type="password"
        autoComplete="new-password"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      {editing ? <p className="muted small">{t('spaceConnectionSecretKeep')}</p> : null}
    </div>
  )
}

function FormFrame({
  title,
  errors,
  busy,
  blocked = false,
  onClose,
  onSubmit,
  children,
}: {
  title: string
  errors: string[]
  busy: boolean
  /** Un champ est à corriger (dit sous lui) : rien ne part. */
  blocked?: boolean
  onClose: () => void
  onSubmit: () => void
  children: ReactNode
}) {
  const { t } = useTranslation()
  return (
    <section role="dialog" aria-label={title} className="panel panel-form stack">
      <div className="panel-head">
        <h3 className="panel-title">{title}</h3>
        <button type="button" className="btn btn-sm" onClick={onClose}>
          {t('cancel')}
        </button>
      </div>
      <ErrorList messages={errors} />
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (!blocked) onSubmit()
        }}
      >
        {children}
        <div className="actions">
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={busy}
            busyText={t('spaceConnectionVerifying')}
            disabled={blocked}
          >
            {t('save')}
          </BusyButton>
        </div>
      </form>
    </section>
  )
}

function ForgeForm({ spaceId, spec, connection, onClose, onSaved }: FormProps<ForgeSpec, SpaceForgeConnection>) {
  const { t } = useTranslation()
  const pair = useLabelSlug(connection ? { label: connection.label, slug: connection.slug } : undefined)
  const [url, setUrl] = useState(connection ? connection.url : spec.default_url)
  const [secret, setSecret] = useState('')
  // GitLab : le jeton de flux de la surveillance de branche, second secret de la
  // connexion (ticket fd8c350e) ; écrit, jamais relu.
  const feedable = connection ? connection.needs_feed_token : !!spec.needs_feed_token
  const [feedSecret, setFeedSecret] = useState('')
  const [removeFeed, setRemoveFeed] = useState(false)
  const save = useMutation({
    mutationFn: () =>
      connection
        ? api.updateSpaceForge(spaceId, connection.id, {
            label: pair.label,
            url,
            secret,
            ...(feedable ? { feed_secret: removeFeed ? '' : feedSecret, remove_feed_secret: removeFeed } : {}),
          })
        : api.createSpaceForge(spaceId, {
            label: pair.label,
            slug: pair.finalSlug,
            forge: spec.forge,
            url,
            secret,
            ...(feedable ? { feed_secret: feedSecret } : {}),
          }),
    onSuccess: async () => {
      await onSaved()
      onClose()
    },
  })
  const title = connection
    ? t('editConnectionNamed', { label: connection.label })
    : t('newConnectionFor', { forge: forgeName(t, spec.forge) })
  return (
    <FormFrame
      title={title}
      errors={save.error ? errorMessages(t, save.error) : []}
      busy={save.isPending}
      onClose={onClose}
      onSubmit={() => save.mutate()}
    >
      <LabelSlugFields
        idPrefix="space-forge"
        state={pair}
        labelText={t('colLabel')}
        slugText={t('slugLabel')}
        slugLocked={!!connection}
      />
      <div className="field">
        <label className="field-label" htmlFor="space-forge-url">
          {t('urlLabel')}
        </label>
        <input
          id="space-forge-url"
          className="input"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder={spec.url_required ? t('azureOrgPlaceholder') : ''}
        />
      </div>
      <SecretField
        id="space-forge-secret"
        label={t('tokenLabel')}
        value={secret}
        onChange={setSecret}
        editing={!!connection}
      />
      {connection?.is_repo ? <p className="muted small">{t('spaceConnectionRepoNote')}</p> : null}
      {feedable ? (
        <div className="field">
          <label className="field-label" htmlFor="space-forge-feed">
            {t('spaceConnectionFeedToken')}
          </label>
          <input
            id="space-forge-feed"
            className="input"
            type="password"
            autoComplete="new-password"
            value={feedSecret}
            disabled={removeFeed}
            onChange={(e) => setFeedSecret(e.target.value)}
          />
          <p className="muted small">{t('spaceConnectionFeedTokenHint')}</p>
          {connection?.has_feed_token ? (
            <>
              <p className="muted small">{t('spaceConnectionFeedTokenKeep')}</p>
              <label className="row small">
                <input type="checkbox" checked={removeFeed} onChange={(e) => setRemoveFeed(e.target.checked)} />
                {t('spaceConnectionFeedTokenRemove')}
              </label>
            </>
          ) : null}
        </div>
      ) : null}
    </FormFrame>
  )
}

function DatabaseForm({ spaceId, spec, connection, onClose, onSaved }: FormProps<DbEngineSpec, SpaceDbConnection>) {
  const { t, i18n } = useTranslation()
  const pair = useLabelSlug(connection ? { label: connection.label, slug: connection.slug } : undefined)
  // Les champs du moteur seuls : ce que la vérification a ajouté (org, version) ne se saisit pas.
  const [params, setParams] = useState<Record<string, string>>(
    Object.fromEntries(spec.fields.map((f) => [f.name, connection?.params[f.name] ?? f.default])),
  )
  const [secret, setSecret] = useState('')
  const [keyFile, setKeyFile] = useState('')
  const [passphrase, setPassphrase] = useState('')
  const isKeyfile = spec.secret_kind === 'keyfile'
  const entered = isKeyfile ? { secret, key_file: keyFile, passphrase } : { secret }
  const save = useMutation({
    mutationFn: () =>
      connection
        ? api.updateSpaceDatabase(spaceId, connection.id, { label: pair.label, params, ...entered })
        : api.createSpaceDatabase(spaceId, {
            label: pair.label,
            slug: pair.finalSlug,
            engine: spec.engine,
            params,
            ...entered,
          }),
    onSuccess: async () => {
      await onSaved()
      onClose()
    },
  })
  const onKeyFile = (file: File | undefined) => {
    if (!file) return
    const reader = new FileReader()
    reader.onload = () => setKeyFile(String(reader.result).split(',')[1] ?? '')
    reader.readAsDataURL(file)
  }
  const title = connection
    ? t('editConnectionNamed', { label: connection.label })
    : t('newConnectionFor', { forge: engineName(t, spec.engine) })
  return (
    <FormFrame
      title={title}
      errors={save.error ? errorMessages(t, save.error) : []}
      busy={save.isPending}
      onClose={onClose}
      onSubmit={() => save.mutate()}
    >
      <LabelSlugFields
        idPrefix="space-db"
        state={pair}
        labelText={t('colLabel')}
        slugText={t('slugLabel')}
        slugLocked={!!connection}
      />
      {spec.fields.map((f) => (
        <div key={f.name} className="field">
          <label className="field-label" htmlFor={`space-db-${f.name}`}>
            {t(`dbField_${f.name}`)}
          </label>
          {f.kind === 'select' ? (
            <select
              id={`space-db-${f.name}`}
              className="select"
              value={params[f.name] ?? ''}
              onChange={(e) => setParams((p) => ({ ...p, [f.name]: e.target.value }))}
            >
              {f.options.map((o) => (
                <option key={o} value={o}>
                  {o}
                </option>
              ))}
            </select>
          ) : (
            <input
              id={`space-db-${f.name}`}
              className="input"
              type={f.kind === 'number' ? 'number' : 'text'}
              value={params[f.name] ?? ''}
              onChange={(e) => setParams((p) => ({ ...p, [f.name]: e.target.value }))}
            />
          )}
          {i18n.exists(`dbFieldHelp_${f.name}`) ? <p className="field-hint">{t(`dbFieldHelp_${f.name}`)}</p> : null}
        </div>
      ))}
      <SecretField
        id="space-db-secret"
        label={t(i18n.exists(`dbSecretLabel_${spec.engine}`) ? `dbSecretLabel_${spec.engine}` : 'dbSecretLabel')}
        value={secret}
        onChange={setSecret}
        editing={!!connection}
      />
      {isKeyfile ? (
        <>
          <div className="field">
            <label className="field-label" htmlFor="space-db-keyfile">
              {t('keyFileOptionalLabel')}
            </label>
            <input id="space-db-keyfile" type="file" onChange={(e) => onKeyFile(e.target.files?.[0])} />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="space-db-passphrase">
              {t('passphraseLabel')}
            </label>
            <input
              id="space-db-passphrase"
              className="input"
              type="password"
              autoComplete="new-password"
              value={passphrase}
              onChange={(e) => setPassphrase(e.target.value)}
            />
          </div>
        </>
      ) : null}
    </FormFrame>
  )
}

/** Une connexion d'API de l'espace (ticket 06e4a2f2) : adresse de base, mode
 * d'authentification et ses réglages non secrets, secret. Basic et OAuth2 : l'identifiant
 * (ou celui du client) se saisit avec le secret. Le serveur teste la connexion avant de
 * l'enregistrer ; à la modification, un secret vide garde l'actuel, sauf si l'adresse où
 * il part ou le mode changent. */
function ApiForm({ spaceId, connection, onClose, onSaved }: FormProps<null, SpaceApiConnection>) {
  const { t } = useTranslation()
  const pair = useLabelSlug(connection ? { label: connection.label, slug: connection.slug } : undefined)
  const [baseUrl, setBaseUrl] = useState(connection?.base_url ?? '')
  const [mode, setMode] = useState<ApiAuthMode>(connection?.auth_mode ?? 'bearer')
  const [settings, setSettings] = useState(authDraftOf(connection?.auth))
  const [identifier, setIdentifier] = useState('')
  const [secret, setSecret] = useState('')
  const kind = modeAuth(mode)
  const problems = checkAuth(settings, kind)
  const withIdentifier = mode === 'basic' || mode === 'oauth2'
  const input = () => ({
    label: pair.label,
    base_url: baseUrl.trim(),
    auth_mode: mode,
    auth: authDocument(authForKind(settings, kind)),
    identifier,
    secret,
  })
  const save = useMutation({
    mutationFn: () =>
      connection
        ? api.updateSpaceApi(spaceId, connection.id, input())
        : api.createSpaceApi(spaceId, { ...input(), slug: pair.finalSlug }),
    onSuccess: async () => {
      await onSaved()
      onClose()
    },
  })
  const title = connection ? t('editConnectionNamed', { label: connection.label }) : t('spaceApiNew')
  return (
    <FormFrame
      title={title}
      errors={save.error ? errorMessages(t, save.error) : []}
      busy={save.isPending}
      blocked={problems.length > 0}
      onClose={onClose}
      onSubmit={() => save.mutate()}
    >
      <LabelSlugFields
        idPrefix="space-api"
        state={pair}
        labelText={t('colLabel')}
        slugText={t('slugLabel')}
        slugLocked={!!connection}
      />
      <div className="field">
        <label className="field-label" htmlFor="space-api-base">
          {t('spaceApiBaseUrl')}
        </label>
        <input
          id="space-api-base"
          className="input mono"
          value={baseUrl}
          placeholder="https://api.example.org/v1"
          aria-describedby="space-api-base-hint"
          onChange={(e) => setBaseUrl(e.target.value)}
        />
        <span id="space-api-base-hint" className="field-hint">
          {t('spaceApiBaseUrlHint')}
        </span>
      </div>
      <div className="field">
        <label className="field-label" htmlFor="space-api-mode">
          {t('spaceApiAuthMode')}
        </label>
        <select
          id="space-api-mode"
          className="select"
          value={mode}
          onChange={(e) => setMode(e.target.value as ApiAuthMode)}
        >
          {API_MODES.map((m) => (
            <option key={m} value={m}>
              {t(`spaceApiMode_${m}`)}
            </option>
          ))}
        </select>
      </div>
      <ApiAuthFields auth={kind} draft={settings} readOnly={false} problems={problems} onChange={setSettings} />
      {withIdentifier ? (
        <div className="field">
          <label className="field-label" htmlFor="space-api-identifier">
            {t(mode === 'oauth2' ? 'spaceApiClientId' : 'spaceApiIdentifier')}
          </label>
          <input
            id="space-api-identifier"
            className="input"
            autoComplete="off"
            value={identifier}
            onChange={(e) => setIdentifier(e.target.value)}
          />
        </div>
      ) : null}
      {mode !== 'none' ? (
        <SecretField
          id="space-api-secret"
          label={t(`spaceApiSecret_${mode}`)}
          value={secret}
          onChange={setSecret}
          editing={!!connection && connection.has_secret && connection.auth_mode === mode}
        />
      ) : null}
      {withIdentifier && connection?.has_secret && connection.auth_mode === mode ? (
        <p className="muted small">{t('spaceApiIdentifierKeep')}</p>
      ) : null}
    </FormFrame>
  )
}
