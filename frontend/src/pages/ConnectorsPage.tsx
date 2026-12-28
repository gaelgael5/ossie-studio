import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { OidcConnectorItem, ProfileItem } from '../apiClient'
import { errorMessages } from '../errors'
import { useGlobalCan, useSession } from '../hooks'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { CreateButton, CreatePanel } from '../components/CreatePanel'
import { PageHeader, PageMain, SettingsCrumb } from '../components/PageHeader'
import { CopyButton } from '../components/CopyButton'
import { useFieldEdit, useFormEdits } from '../formEdits'
import { UnsavedProvider, useUnsaved } from '../referentiels/unsaved'

// Ouverte dans les Réglages (`/reglages?section=…`) : changer de section, c'est quitter
// l'écran, même sur le même chemin.
const SETTINGS_SECTION = ['section']

// Qui règle quoi (le serveur reste juge, `api/oidc.py`). Un connecteur décide qui peut se
// connecter et où part le secret du client : le déclarer, ses domaines, sa phrase de connexion
// et ses revendications des rôles et de l'équipe sont réservés à l'administrateur. `oidc:write`
// garde les correspondances de rôle (dans ses propres droits), leur ordre, et le retrait d'un
// connecteur. En lecture seule, les valeurs restent visibles, sans champ ni bouton qui écrive.
function useIsAdmin(): boolean {
  return useSession().data?.is_admin === true
}

function ConnectorMappings({
  connector,
  profiles,
  pinnedCount,
  invalidate,
  onError,
}: {
  connector: OidcConnectorItem
  profiles: ProfileItem[]
  pinnedCount: number
  invalidate: () => Promise<unknown>
  onError: (err: unknown) => void
}) {
  const { t } = useTranslation()
  const canWrite = useGlobalCan()('oidc:write')
  const isAdmin = useIsAdmin()
  // Les champs de ces sections suivent la relecture tant qu'on n'y touche pas (cause C,
  // ticket 133374a1) : « Enregistrer » ne renvoie pas une valeur périmée.
  const claim = useFieldEdit(connector.roles_claim)
  const [roleValue, setRoleValue] = useState('')
  const [profileId, setProfileId] = useState('')

  const saveClaim = useMutation({
    mutationFn: (sent: { value: string }) => api.setRolesClaim(connector.id, sent.value),
    onSuccess: async (_r, sent) => {
      await invalidate()
      claim.settle(sent)
    },
    onError,
  })
  // Garde de sortie (ticket 2, « Ne jamais perdre une saisie ») : chaque section qui
  // s'enregistre à part retient la sortie de la page, sous le titre qu'elle affiche.
  useUnsaved(
    `connector-roles-claim-${connector.id}`,
    {
      label: `${t('roleMappingTitle')} — ${connector.label}`,
      dirty: isAdmin && claim.dirty,
      saveable: true,
      leaveParams: SETTINGS_SECTION,
    },
    () => saveClaim.mutateAsync(claim.sending()),
    claim.discard,
  )
  const addMapping = useMutation({
    mutationFn: () => api.addRoleMapping(connector.id, roleValue, profileId || profiles[0]?.id || ''),
    onSuccess: () => {
      setRoleValue('')
      invalidate()
    },
    onError,
  })
  const removeMapping = useMutation({
    mutationFn: (id: string) => api.deleteRoleMapping(connector.id, id),
    onSuccess: invalidate,
    onError,
  })
  const reorder = useMutation({
    mutationFn: (order: string[]) => api.reorderRoleMappings(connector.id, order),
    onSuccess: invalidate,
    onError,
  })

  const move = (index: number, delta: number) => {
    const target = index + delta
    if (target < 0 || target >= connector.mappings.length) return
    const ids = connector.mappings.map((m) => m.id)
    ;[ids[index], ids[target]] = [ids[target], ids[index]]
    reorder.mutate(ids)
  }

  return (
    <section className="panel stack">
      <h3 className="panel-title">{`${t('roleMappingTitle')} — ${connector.label}`}</h3>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          saveClaim.mutate(claim.sending())
        }}
        className="measure"
      >
        <div className="field">
          <label className="field-label" htmlFor={`claim-${connector.id}`}>
            {t('rolesClaimLabel')}
          </label>
          <div className="field-inline">
            <input
              id={`claim-${connector.id}`}
              className="input"
              value={claim.value}
              readOnly={!isAdmin}
              onChange={(e) => claim.set(e.target.value)}
            />
            {isAdmin ? (
              <button type="submit" className="btn" disabled={saveClaim.isPending}>
                {t('save')}
              </button>
            ) : null}
          </div>
          {canWrite && !isAdmin ? <span className="field-hint">{t('connectorAdminOnlyField')}</span> : null}
        </div>
      </form>

      {connector.mappings.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('colOrder')}</th>
                <th>{t('colRoleValue')}</th>
                <th>{t('colAssignedProfile')}</th>
                <th>{t('colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {connector.mappings.map((m, index) => (
                <tr key={m.id}>
                  <td>{index + 1}</td>
                  <td>
                    <code>{m.role_value}</code>
                  </td>
                  <td>{m.profile_name ?? m.profile_id}</td>
                  <td>
                    {canWrite ? (
                    <div className="actions">
                      <button type="button" className="btn btn-sm" onClick={() => move(index, -1)}>
                        {t('moveUp')}
                      </button>
                      <button type="button" className="btn btn-sm" onClick={() => move(index, 1)}>
                        {t('moveDown')}
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        onClick={() => {
                          if (window.confirm(t('deleteMappingConfirm', { role: m.role_value }))) removeMapping.mutate(m.id)
                        }}
                      >
                        {t('delete')}
                      </button>
                    </div>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {canWrite ? (
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          addMapping.mutate()
        }}
      >
        <div className="form-grid">
          <div className="field">
            <label className="field-label" htmlFor={`rv-${connector.id}`}>
              {t('roleValueLabel')}
            </label>
            <input
              id={`rv-${connector.id}`}
              className="input"
              value={roleValue}
              onChange={(e) => setRoleValue(e.target.value)}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor={`pf-${connector.id}`}>
              {t('colAssignedProfile')}
            </label>
            <select
              id={`pf-${connector.id}`}
              className="select"
              value={profileId}
              onChange={(e) => setProfileId(e.target.value)}
            >
              {profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div>
          <button type="submit" className="btn" disabled={addMapping.isPending || !roleValue.trim()}>
            {t('addMapping')}
          </button>
        </div>
      </form>
      ) : null}

      <p className="muted">{t('roleMappingOrderHint')}</p>
      <p className="muted">{t('roleMappingPinnedHint', { count: pinnedCount })}</p>
    </section>
  )
}

// Orientation à la connexion (ticket 145b1414) : les emails de ces domaines sont
// envoyés vers ce connecteur, et la phrase s'affiche sur l'écran de connexion.
// Par exemple, pour l'entreprise Acme : « @acme.example.com » et la phrase
// « Continuez avec Acme ».
const showDomains = (domains: string[]) => domains.map((d) => `@${d}`).join(', ')

function ConnectorLoginRouting({
  connector,
  invalidate,
  onError,
}: {
  connector: OidcConnectorItem
  invalidate: () => Promise<unknown>
  onError: (err: unknown) => void
}) {
  const { t } = useTranslation()
  const canWrite = useGlobalCan()('oidc:write')
  const isAdmin = useIsAdmin()
  const form = useFormEdits({ domains: showDomains(connector.email_domains), prompt: connector.login_prompt })
  const { domains, prompt } = form.values
  const [saved, setSaved] = useState(false)

  // La route prend les deux champs : le champ non modifié part tel que relu.
  const save = useMutation({
    mutationFn: (sent: Partial<typeof form.values>) => {
      const body = { ...form.values, ...sent }
      return api.setLoginRouting(connector.id, body.domains, body.prompt)
    },
    onMutate: () => setSaved(false),
    onSuccess: async (_r, sent) => {
      await invalidate()
      form.settle(sent)
      setSaved(true)
    },
    onError,
  })
  useUnsaved(
    `connector-login-routing-${connector.id}`,
    {
      label: `${t('loginRoutingTitle')} — ${connector.label}`,
      dirty: isAdmin && form.dirty,
      saveable: true,
      leaveParams: SETTINGS_SECTION,
    },
    () => save.mutateAsync(form.sending()),
    form.discard,
  )

  return (
    <section className="panel stack">
      <h3 className="panel-title">{`${t('loginRoutingTitle')} — ${connector.label}`}</h3>
      <p className="muted measure">{t('loginRoutingHint')}</p>
      <p className="muted measure">{t('loginRoutingAdminBridgeHint')}</p>
      <form
        className="stack measure"
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate(form.sending())
        }}
      >
        <div className="field">
          <label className="field-label" htmlFor={`domains-${connector.id}`}>
            {t('emailDomainsLabel')}
          </label>
          <input
            id={`domains-${connector.id}`}
            className="input"
            placeholder="@example.com"
            value={domains}
            readOnly={!isAdmin}
            onChange={(e) => form.set('domains', e.target.value)}
          />
          <span className="field-hint">{t('emailDomainsHint')}</span>
        </div>
        <div className="field">
          <label className="field-label" htmlFor={`prompt-${connector.id}`}>
            {t('loginPromptLabel')}
          </label>
          <input
            id={`prompt-${connector.id}`}
            className="input"
            placeholder={t('loginWith', { label: connector.label })}
            maxLength={120}
            value={prompt}
            readOnly={!isAdmin}
            onChange={(e) => form.set('prompt', e.target.value)}
          />
        </div>
        <div className="row">
          {isAdmin ? (
            <button type="submit" className="btn" disabled={save.isPending}>
              {t('save')}
            </button>
          ) : canWrite ? (
            <span className="field-hint">{t('connectorAdminOnlyField')}</span>
          ) : null}
          {saved ? <span className="text-ok small">{t('loginRoutingSaved')}</span> : null}
        </div>
      </form>
    </section>
  )
}

function ConnectorTeam({
  connector,
  invalidate,
  onError,
}: {
  connector: OidcConnectorItem
  invalidate: () => Promise<unknown>
  onError: (err: unknown) => void
}) {
  const { t } = useTranslation()
  const canWrite = useGlobalCan()('oidc:write')
  const isAdmin = useIsAdmin()
  const claim = useFieldEdit(connector.team_claim)

  const saveClaim = useMutation({
    mutationFn: (sent: { value: string }) => api.setTeamClaim(connector.id, sent.value),
    onSuccess: async (_r, sent) => {
      await invalidate()
      claim.settle(sent)
    },
    onError,
  })
  useUnsaved(
    `connector-team-claim-${connector.id}`,
    {
      label: `${t('teamBlockTitle')} — ${connector.label}`,
      dirty: isAdmin && claim.dirty,
      saveable: true,
      leaveParams: SETTINGS_SECTION,
    },
    () => saveClaim.mutateAsync(claim.sending()),
    claim.discard,
  )

  return (
    <section className="panel stack">
      <div className="row">
        <h3 className="panel-title">{`${t('teamBlockTitle')} — ${connector.label}`}</h3>
        <span className="pill">{t('teamDisplayOnlyBadge')}</span>
      </div>
      <p className="muted measure">
        {t('teamClaimRulesHint')}
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          saveClaim.mutate(claim.sending())
        }}
        className="measure"
      >
        <div className="field">
          <label className="field-label" htmlFor={`team-claim-${connector.id}`}>
            {t('teamClaimLabel')}
          </label>
          <div className="field-inline">
            <input
              id={`team-claim-${connector.id}`}
              className="input"
              value={claim.value}
              readOnly={!isAdmin}
              onChange={(e) => claim.set(e.target.value)}
            />
            {isAdmin ? (
              <button type="submit" className="btn" disabled={saveClaim.isPending}>
                {t('save')}
              </button>
            ) : null}
          </div>
          {canWrite && !isAdmin ? <span className="field-hint">{t('connectorAdminOnlyField')}</span> : null}
        </div>
      </form>
      <p className="row">
        <span className="muted">{t('teamsFromConnector')}</span>
        {connector.teams.length > 0
          ? connector.teams.map((team) => (
              <span key={team.id} className="pill">
                {team.label ?? team.name}
              </span>
            ))
          : t('teamsFromConnectorNone')}
      </p>
    </section>
  )
}

export function ConnectorsPage() {
  return (
    <UnsavedProvider>
      <ConnectorsScreen />
    </UnsavedProvider>
  )
}

function ConnectorsScreen() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const canWrite = useGlobalCan()('oidc:write')
  const isAdmin = useIsAdmin()
  const [messages, setMessages] = useState<string[]>([])
  const [creating, setCreating] = useState(false)
  const openCreate = () => {
    setMessages([])
    setCreating(true)
  }
  const closeCreate = () => {
    setCreating(false)
    connector.reset()
    setIssuer('')
    setClientId('')
    setSecretSlug('')
  }
  const connector = useLabelSlug()
  const [issuer, setIssuer] = useState('')
  const [clientId, setClientId] = useState('')
  const [secretSlug, setSecretSlug] = useState('')
  const [scopes, setScopes] = useState('')
  const [showNewSecret, setShowNewSecret] = useState(false)
  const newSecret = useLabelSlug()
  const [newSecretValue, setNewSecretValue] = useState('')
  const [deleting, setDeleting] = useState('')
  const [alsoDeleteSecret, setAlsoDeleteSecret] = useState(false)
  const [deleteLabel, setDeleteLabel] = useState('')
  const [checkResult, setCheckResult] = useState<'ok' | 'ko' | null>(null)

  const list = useQuery({ queryKey: ['connectors'], queryFn: api.listConnectors })
  const discovery = useQuery({
    queryKey: ['connectors', 'discovery'],
    queryFn: api.connectorsDiscovery,
  })
  const profiles = useQuery({ queryKey: ['profiles'], queryFn: api.listProfiles })
  // Les secrets que la personne peut choisir (ticket 8b109524) : les secrets partagés et,
  // pour l'administrateur des secrets, tous les secrets sans propriétaire.
  const secrets = useQuery({
    queryKey: ['secrets', 'choices', 'oidc'],
    queryFn: () => api.listSecretChoices('oidc', 'application'),
  })
  const invalidate = async () => {
    await queryClient.invalidateQueries({ queryKey: ['connectors'] })
    await queryClient.invalidateQueries({ queryKey: ['secrets'] })
  }
  const onError = (err: unknown) => setMessages(errorMessages(t, err))

  useEffect(() => {
    if (list.data && !scopes) setScopes(list.data.default_scopes)
  }, [list.data, scopes])

  const create = useMutation({
    mutationFn: () =>
      api.createConnector({
        label: connector.label,
        slug: connector.finalSlug,
        issuer,
        client_id: clientId,
        client_secret_slug: secretSlug,
        scopes,
      }),
    onSuccess: async () => {
      closeCreate()
      await invalidate()
    },
    onError,
  })
  const createSecret = useMutation({
    mutationFn: () =>
      api.createSecret({
        slug: newSecret.finalSlug,
        label: newSecret.label,
        category: 'oidc',
        value: newSecretValue,
      }),
    onSuccess: async () => {
      setSecretSlug(newSecret.finalSlug)
      setShowNewSecret(false)
      newSecret.reset()
      setNewSecretValue('')
      await queryClient.invalidateQueries({ queryKey: ['secrets'] })
    },
    onError,
  })
  const remove = useMutation({
    mutationFn: ({ id, deleteSecret }: { id: string; deleteSecret: boolean }) =>
      api.deleteConnector(id, deleteSecret),
    onSuccess: async () => {
      setDeleting('')
      setAlsoDeleteSecret(false)
      setDeleteLabel('')
      await invalidate()
    },
    onError,
  })

  const check = useMutation({
    mutationFn: () => api.checkDiscovery(issuer),
    onSuccess: (r) => setCheckResult(r.ok ? 'ok' : 'ko'),
    onError: () => setCheckResult('ko'),
  })

  const profileList = profiles.data?.profiles ?? []
  const pinnedCount = list.data?.pinned_count ?? 0
  const oidcSecrets = secrets.data?.secrets ?? []
  const callbackUrl = list.data?.callback_url ?? ''
  const discoveryStatus = discovery.data ?? {}

  return (
    <PageMain>
      <PageHeader
        breadcrumb={<SettingsCrumb />}
        title={t('connectorsTitle')}
        subtitle={t('connectorsIntro')}
        actions={
          isAdmin ? (
            <CreateButton open={creating} onOpen={openCreate}>
              {t('newConnectorButton')}
            </CreateButton>
          ) : undefined
        }
      />
      <ErrorList messages={messages} />
      {canWrite && !isAdmin ? <p className="muted measure">{t('connectorsAdminOnlyHint')}</p> : null}
      {creating && isAdmin ? (
        <div className="page-section">
          <CreatePanel title={t('addConnector')} onCancel={closeCreate}>
            <form
              className="panel stack measure"
              onSubmit={(e) => {
                e.preventDefault()
                setMessages([])
                create.mutate()
              }}
            >
              <LabelSlugFields idPrefix="connector" state={connector} labelText={t('labelFieldLabel')} slugText={t('slugLabel')} />
              <div className="field">
                <label className="field-label" htmlFor="issuer">
                  {t('issuerLabel')}
                </label>
                <input id="issuer" className="input" value={issuer} onChange={(e) => setIssuer(e.target.value)} />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="clientId">
                  {t('clientIdLabel')}
                </label>
                <input
                  id="clientId"
                  className="input"
                  value={clientId}
                  onChange={(e) => setClientId(e.target.value)}
                />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="secretSlug">
                  {t('clientSecretLabel')}
                </label>
                <div className="field-inline">
                  <select
                    id="secretSlug"
                    className="select"
                    value={secretSlug}
                    onChange={(e) => setSecretSlug(e.target.value)}
                  >
                    <option value="">
                      {oidcSecrets.length > 0 ? t('chooseSecret') : t('noOidcSecret')}
                    </option>
                    {oidcSecrets.map((s) => (
                      <option key={s.slug} value={s.slug}>
                        {s.label} ({s.slug})
                      </option>
                    ))}
                  </select>
                  <button type="button" className="btn" onClick={() => setShowNewSecret((v) => !v)}>
                    +
                  </button>
                </div>
              </div>
              {showNewSecret ? (
                <fieldset className="fieldset">
                  <legend>{t('newSecretBlockTitle')}</legend>
                  <LabelSlugFields
                    idPrefix="ns"
                    state={newSecret}
                    labelText={t('colLabel')}
                    slugText={t('slugLabel')}
                  />
                  <div className="field">
                    <label className="field-label" htmlFor="nsValue">
                      {t('valueLabel')}
                    </label>
                    <input
                      id="nsValue"
                      className="input"
                      type="password"
                      value={newSecretValue}
                      onChange={(e) => setNewSecretValue(e.target.value)}
                    />
                  </div>
                  <div>
                    <button
                      type="button"
                      className="btn"
                      disabled={createSecret.isPending || !newSecret.finalSlug || !newSecretValue}
                      onClick={() => {
                        setMessages([])
                        createSecret.mutate()
                      }}
                    >
                      {t('createAndSelect')}
                    </button>
                  </div>
                </fieldset>
              ) : null}
              <div className="field">
                <label className="field-label" htmlFor="scopes">
                  {t('scopesLabel')}
                </label>
                <input id="scopes" className="input" value={scopes} onChange={(e) => setScopes(e.target.value)} />
              </div>
              <div className="row">
                <button
                  type="button"
                  className="btn"
                  disabled={check.isPending || !issuer.trim()}
                  onClick={() => {
                    setCheckResult(null)
                    check.mutate()
                  }}
                >
                  {t('checkDiscovery')}
                </button>
                {checkResult === 'ok' ? (
                  <span className="text-ok">{t('discoveryVerified')}</span>
                ) : checkResult === 'ko' ? (
                  <span className="text-danger">{t('discoveryFailed')}</span>
                ) : null}
              </div>
              {callbackUrl ? (
                <p className="muted">
                  {t('callbackUrlHint')} <code>{callbackUrl}</code>{' '}
                  <CopyButton text={callbackUrl} />
                </p>
              ) : null}
              <div>
                <button type="submit" className="btn btn-primary" disabled={create.isPending}>
                  {t('verifyAndSave')}
                </button>
              </div>
            </form>
          </CreatePanel>
        </div>
      ) : null}

      <div className="page-body">
        {list.data && list.data.connectors.length > 0 ? (
          <>
            <div className="panel table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>{t('colLabel')}</th>
                    <th>{t('colIssuer')}</th>
                    <th>{t('colClientSecret')}</th>
                    <th>{t('colAccounts')}</th>
                    <th>{t('colActions')}</th>
                  </tr>
                </thead>
                <tbody>
                  {list.data.connectors.map((c) => (
                    <tr key={c.id}>
                      <td>
                        {c.label}
                        <div className="mono muted small">{c.slug}</div>
                        {discoveryStatus[c.id] ? (
                          <>
                            {' '}
                            <span className={discoveryStatus[c.id] === 'ok' ? 'pill text-ok' : 'pill text-danger'}>
                              {discoveryStatus[c.id] === 'ok'
                                ? t('discoveryOk')
                                : t('discoveryUnreachable')}
                            </span>
                          </>
                        ) : null}
                      </td>
                      <td>
                        <code>{c.issuer}</code>
                      </td>
                      <td>
                        <code>{c.client_secret_slug}</code>
                        <div className="field-hint">{t('secretReplaceHint')}</div>
                      </td>
                      <td>{c.accounts}</td>
                      <td>
                        <div className="actions">
                          {!canWrite ? null : deleting === c.id ? (
                            <div className="stack stack-tight">
                              <span>{t('deleteConnectorReminder', { count: c.accounts })}</span>
                              <label className="check">
                                <input
                                  type="checkbox"
                                  checked={alsoDeleteSecret}
                                  onChange={(e) => setAlsoDeleteSecret(e.target.checked)}
                                />
                                {t('deleteAlsoSecret')}
                              </label>
                              <div className="field">
                                <label className="field-label" htmlFor={`del-${c.id}`}>
                                  {t('deleteTypeLabel', { label: c.label })}
                                </label>
                                <input
                                  id={`del-${c.id}`}
                                  className="input"
                                  value={deleteLabel}
                                  onChange={(e) => setDeleteLabel(e.target.value)}
                                />
                              </div>
                              <span className="actions">
                                <button
                                  type="button"
                                  className="btn btn-sm btn-danger"
                                  disabled={deleteLabel !== c.label}
                                  onClick={() =>
                                    remove.mutate({ id: c.id, deleteSecret: alsoDeleteSecret })
                                  }
                                >
                                  {t('confirmDelete')}
                                </button>
                                <button type="button" className="btn btn-sm" onClick={() => setDeleting('')}>
                                  {t('cancel')}
                                </button>
                              </span>
                            </div>
                          ) : (
                            <button
                              type="button"
                              className="btn btn-sm btn-danger"
                              onClick={() => {
                                setMessages([])
                                setAlsoDeleteSecret(false)
                                setDeleteLabel('')
                                setDeleting(c.id)
                              }}
                            >
                              {t('delete')}
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {list.data.connectors.map((c) => (
              <ConnectorLoginRouting key={c.id} connector={c} invalidate={invalidate} onError={onError} />
            ))}
            {list.data.connectors.map((c) => (
              <ConnectorMappings
                key={c.id}
                connector={c}
                profiles={profileList}
                pinnedCount={pinnedCount}
                invalidate={invalidate}
                onError={onError}
              />
            ))}
            {list.data.connectors.map((c) => (
              <ConnectorTeam key={c.id} connector={c} invalidate={invalidate} onError={onError} />
            ))}
          </>
        ) : (
          <div className="empty-note">{t('noConnectors')}</div>
        )}
      </div>

    </PageMain>
  )
}
