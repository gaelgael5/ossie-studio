import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router'
import type { TFunction } from 'i18next'
import { api, FORGE_DEFAULT_URL } from '../apiClient'
import { useGlobalCan } from '../hooks'
import { ApiRequestError, errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { RepoPicker } from '../components/RepoPicker'
import { BusyButton } from '../components/BusyButton'
import { CreateButton, CreatePanel } from '../components/CreatePanel'
import { PageHeader } from '../components/PageHeader'
import { WatchBadge } from '../components/BranchWatch'
import { forgeName } from '../components/ForgePopup'
import { NEW_SPACE_PARAM } from '../components/NoSpaceNote'
import { useOptionalWorkspace } from '../workspace'

/** L'accès au dépôt choisi à la création (ticket fd8c350e) : une connexion personnelle,
 * copiée dans l'espace, ou un jeton saisi, rangé dans l'espace. Dans les deux cas la
 * connexion du dépôt appartient à l'espace, pas à la personne qui le crée. */
type RepoAccess = 'copy' | 'token'
const FORGES = Object.keys(FORGE_DEFAULT_URL)

/** Un droit en échec mis en phrases : à la création (erreur `space_probe_failed`) comme à
 * l'épreuve d'un espace existant (réponse 200 `ok: false`, ticket 153d3873). */
function rightFailureMessages(t: TFunction, right: unknown, cause: unknown, residuals: string[] | undefined): string[] {
  const messages = [
    t('probeFailed', {
      right: t(`rights.${right}`, { defaultValue: String(right) }),
      cause: t(`causes.${cause}`, { defaultValue: String(cause) }),
    }),
  ]
  if (residuals && residuals.length > 0) {
    messages.push(t('probeResiduals', { names: residuals.join(', ') }))
  }
  return messages
}

function probeFailureMessages(t: TFunction, err: unknown): string[] {
  if (err instanceof ApiRequestError && err.body.error === 'space_probe_failed') {
    const a = err.body.error_args ?? {}
    return rightFailureMessages(t, a.right, a.cause, a.residuals as string[] | undefined)
  }
  return errorMessages(t, err)
}

export function SpacesPage() {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const ws = useOptionalWorkspace()
  const queryClient = useQueryClient()
  // `spaces:create` est globale : la création n'est jamais permise par un droit d'espace.
  const canCreate = useGlobalCan()('spaces:create')
  const [messages, setMessages] = useState<string[]>([])
  const pair = useLabelSlug()
  const [connectionId, setConnectionId] = useState('')
  const [repoUrl, setRepoUrl] = useState('')
  const [access, setAccess] = useState<RepoAccess | ''>('')
  const [forge, setForge] = useState(FORGES[0])
  const [forgeUrl, setForgeUrl] = useState(FORGE_DEFAULT_URL[FORGES[0]])
  const [token, setToken] = useState('')
  // Formulaire ouvert ou non, dans l'adresse : « Créer mon premier espace » y mène de
  // n'importe quel écran (`NoSpaceNote`), et un rechargement le garde ouvert.
  const [params, setParams] = useSearchParams()
  const creating = params.has(NEW_SPACE_PARAM)
  const openCreate = () => {
    setMessages([])
    setParams({ [NEW_SPACE_PARAM]: '1' }, { replace: true })
  }
  const closeCreate = () => {
    setParams({}, { replace: true })
    pair.reset()
    setRepoUrl('')
    setToken('')
  }

  const spaces = useQuery({ queryKey: ['spaces'], queryFn: api.listSpaces })
  // Les connexions de la personne, lues pour le formulaire seulement : sans elles (aucune,
  // ou pas le droit de les lire), le dépôt s'ouvre avec un jeton saisi.
  const connections = useQuery({
    queryKey: ['connections'],
    queryFn: api.listConnections,
    enabled: creating && canCreate,
    retry: false,
  })
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['spaces'] })
  // L'administrateur global voit aussi les connexions des autres (ticket 88bc0595) : il
  // les gère, mais ne copie pas leur jeton dans un nouvel espace.
  const conns = (connections.data?.connections ?? []).filter((c) => c.owner !== 'person')
  const selected = connectionId || conns[0]?.id || ''
  const mode: RepoAccess = access || (conns.length > 0 ? 'copy' : 'token')

  const create = useMutation({
    // Envoie la connexion AFFICHÉE (la première par défaut), pas seulement celle
    // choisie à la main : sinon, sans toucher la liste, l'id partait vide.
    mutationFn: () =>
      api.createSpace(
        mode === 'copy'
          ? { name: pair.label, slug: pair.finalSlug, connection_id: selected, repo_url: repoUrl }
          : { name: pair.label, slug: pair.finalSlug, forge, url: forgeUrl, token, repo_url: repoUrl },
      ),
    onSuccess: invalidate,
    onError: (err) => setMessages(probeFailureMessages(t, err)),
  })
  const first = spaces.data?.spaces.length === 0
  const submitCreate = () => {
    setMessages([])
    // Suite de la création passée à `mutate`, pas à `useMutation` : elle change de page, et
    // ne doit pas ramener ici une personne partie pendant l'épreuve du dépôt.
    create.mutate(undefined, {
      onSuccess: (created) => {
        if (!first) {
          closeCreate()
          return
        }
        // Premier espace (Gael, 30/12/2026) : il n'a pas encore de branche, sa fiche s'ouvre
        // là où elle se choisit. Sinon l'écran suivant dirait « aucune branche ».
        ws?.setSpace(created.id)
        navigate(`/spaces/${created.id}`, { replace: true })
      },
    })
  }
  // L'épreuve ne finit jamais en silence (ticket 153d3873) : un droit en échec est une
  // réponse 200 `ok: false` que l'écran ignorait, et une erreur de requête était perdue.
  // Après une erreur (504 du relais…), l'épreuve a pu aboutir côté serveur : la liste est
  // relue pour montrer le statut réel.
  const prove = useMutation({
    mutationFn: (id: string) => api.probeSpace(id),
    onMutate: () => setMessages([]),
    onSuccess: async (r) => {
      setMessages(r.ok ? [] : rightFailureMessages(t, r.failed_right, r.cause, r.residuals))
      await invalidate()
    },
    onError: async (err) => {
      setMessages(errorMessages(t, err))
      await invalidate()
    },
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.deleteSpace(id),
    onSuccess: invalidate,
    onError: (err) => setMessages(errorMessages(t, err)),
  })

  const formatDate = (iso: string | null) =>
    iso ? new Intl.DateTimeFormat(i18n.resolvedLanguage).format(new Date(iso)) : '—'

  return (
    <main>
      <PageHeader
        breadcrumb={<Link to="/">{t('home')}</Link>}
        title={t('spacesTitle')}
        subtitle={t('spacesIntro')}
        actions={
          canCreate ? (
            <CreateButton open={creating} onOpen={openCreate}>
              {t('newSpaceButton')}
            </CreateButton>
          ) : undefined
        }
      />
      <ErrorList messages={messages.length > 0 || !spaces.error ? messages : errorMessages(t, spaces.error)} />
      {creating && canCreate ? (
        <div className="page-section">
          <CreatePanel title={t('addSpace')} onCancel={closeCreate}>
            <p className="muted">{t('probeHint')}</p>
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault()
                submitCreate()
              }}
            >
              <LabelSlugFields idPrefix="space" state={pair} labelText={t('spaceNameLabel')} slugText={t('slugLabel')} />
              <fieldset className="field">
                <legend className="field-label">{t('spaceAccessLabel')}</legend>
                <label className="row small">
                  <input
                    type="radio"
                    name="space-access"
                    checked={mode === 'copy'}
                    disabled={conns.length === 0}
                    onChange={() => {
                      setAccess('copy')
                      setRepoUrl('')
                    }}
                  />
                  {t('spaceAccessCopy')}
                </label>
                <label className="row small">
                  <input
                    type="radio"
                    name="space-access"
                    checked={mode === 'token'}
                    onChange={() => {
                      setAccess('token')
                      setRepoUrl('')
                    }}
                  />
                  {t('spaceAccessToken')}
                </label>
                <span className="field-hint">{t('spaceAccessHint')}</span>
              </fieldset>
              {mode === 'copy' ? (
                <>
                  <div className="field">
                    <label className="field-label" htmlFor="connection">
                      {t('connectionSelectLabel')}
                    </label>
                    <select
                      id="connection"
                      className="select"
                      value={selected}
                      onChange={(e) => {
                        setConnectionId(e.target.value)
                        setRepoUrl('') // un dépôt se choisit dans la liste de SA connexion
                      }}
                    >
                      {conns.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  <RepoPicker connectionId={selected} value={repoUrl} onChange={setRepoUrl} />
                </>
              ) : (
                <>
                  <div className="field">
                    <label className="field-label" htmlFor="space-forge">
                      {t('spaceAccessForge')}
                    </label>
                    <select
                      id="space-forge"
                      className="select"
                      value={forge}
                      onChange={(e) => {
                        setForge(e.target.value)
                        setForgeUrl(FORGE_DEFAULT_URL[e.target.value] ?? '')
                      }}
                    >
                      {FORGES.map((f) => (
                        <option key={f} value={f}>
                          {forgeName(t, f)}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="space-forge-url">
                      {t('urlLabel')}
                    </label>
                    <input
                      id="space-forge-url"
                      className="input"
                      value={forgeUrl}
                      onChange={(e) => setForgeUrl(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="space-token">
                      {t('tokenLabel')}
                    </label>
                    <input
                      id="space-token"
                      className="input"
                      type="password"
                      autoComplete="new-password"
                      value={token}
                      onChange={(e) => setToken(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="repo">
                      {t('repoUrlLabel')}
                    </label>
                    <input id="repo" className="input" value={repoUrl} onChange={(e) => setRepoUrl(e.target.value)} />
                  </div>
                </>
              )}
              <div>
                <BusyButton type="submit" className="btn btn-primary" busy={create.isPending} busyText={t('probeRunning')}>
                  {t('createSpace')}
                </BusyButton>
              </div>
            </form>
          </CreatePanel>
        </div>
      ) : null}

      <div className="page-body">
        {spaces.data && spaces.data.spaces.length > 0 ? (
          <div className="panel table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('colLabel')}</th>
                  <th>{t('connectionSelectLabel')}</th>
                  <th>{t('colRepo')}</th>
                  <th>{t('colStatus')}</th>
                  <th>{t('colProbe')}</th>
                  <th>{t('colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {spaces.data.spaces.map((s) => (
                  // Toute la ligne ouvre l'espace ; les boutons d'action arrêtent la propagation.
                  <tr
                    key={s.id}
                    className="row-clickable"
                    tabIndex={0}
                    aria-label={t('openSpaceNamed', { name: s.name })}
                    onClick={() => navigate(`/spaces/${s.id}`)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && e.target === e.currentTarget) navigate(`/spaces/${s.id}`)
                    }}
                  >
                    <td>
                      <span className="link-like">{s.name}</span>
                      <div className="mono muted small">{s.slug}</div>
                    </td>
                    <td>{s.connection_label ?? '—'}</td>
                    <td>
                      <code>{s.repo_url}</code>
                    </td>
                    <td>
                      {s.last_probe_status === 'valid' ? (
                        <span className="text-ok">{t('statusValid')}</span>
                      ) : (
                        <span className="text-danger">{t('statusError')}</span>
                      )}
                      {s.watch?.outdated ? (
                        <div>
                          <WatchBadge watch={s.watch} />
                        </div>
                      ) : null}
                    </td>
                    <td>{formatDate(s.last_probe_at)}</td>
                    <td onClick={(e) => e.stopPropagation()}>
                      <div className="actions">
                        {/* Décision de Gael du 11/12/2026, ticket ff8b024b : la relance écrit
                            sur la forge, « Prouver » seulement avec `spaces:admin` sur cet
                            espace (la liste ne montre que les espaces lus) ; le serveur
                            refait le contrôle. */}
                        {s.my_rights?.includes('spaces:admin') ? (
                          <BusyButton
                            type="button"
                            className="btn btn-sm"
                            busy={prove.isPending && prove.variables === s.id}
                            busyText={t('probeRunningShort')}
                            onClick={() => prove.mutate(s.id)}
                          >
                            {t('prove')}
                          </BusyButton>
                        ) : null}
                        {/* Décision de Gael, ticket 19a24032 : « Supprimer » seulement avec
                            `spaces:delete` sur cet espace ; le serveur refait le contrôle. */}
                        {s.my_rights?.includes('spaces:delete') ? (
                          <button
                            type="button"
                            className="btn btn-sm btn-danger"
                            onClick={() => {
                              if (window.confirm(t('deleteSpaceConfirm'))) remove.mutate(s.id)
                            }}
                          >
                            {t('delete')}
                          </button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : spaces.data ? (
          <div className="empty-note">{t('noSpaces')}</div>
        ) : spaces.isPending ? (
          <p className="muted">{t('loading')}</p>
        ) : null}
      </div>

    </main>
  )
}
