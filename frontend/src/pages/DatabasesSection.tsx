import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { AttachSpace, ConnectionSpaceField, OwnerBadge } from '../components/ConnectionOwnership'
import { useGlobalCan } from '../hooks'
import { api } from '../apiClient'
import type { DbConnectionItem, DbEngineSpec } from '../apiClient'
import { errorMessages } from '../errors'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { ConnectionStatus } from '../components/ConnectionStatus'
import { NO_FILTER, matchesFilter } from '../components/ConnectionFilter'
import type { ConnectionFilterValue } from '../components/ConnectionFilter'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import {
  SF_MODE_USER,
  SalesforcePopup,
  clearSalesforceDraft,
  readSalesforceDraft,
  salesforceNavigation,
  salesforceReturnError,
} from './SalesforcePopup'
import type { SalesforceDraft } from './SalesforcePopup'

const SALESFORCE = 'salesforce'
const DBT_CLOUD = 'dbt-cloud'
// Jeton de rafraîchissement révoqué ou expiré côté Salesforce : il faut se reconnecter.
const SF_TOKEN_REVOKED = 'sf_token_revoked'

function isSalesforceUser(c: DbConnectionItem): boolean {
  return c.engine === SALESFORCE && c.details?.mode === SF_MODE_USER
}

function engineName(t: (k: string) => string, e: string): string {
  return t(`dbEngine_${e}`)
}

// Popup générique d'un moteur, construite à partir de sa description de formulaire.
// Ses erreurs s'affichent dans la popup (ticket fd8223ac, comme la popup de forge).
function DbEnginePopup({
  spec,
  onClose,
  invalidate,
}: {
  spec: DbEngineSpec
  onClose: () => void
  invalidate: () => Promise<void>
}) {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const conn = useLabelSlug()
  const [params, setParams] = useState<Record<string, string>>(
    Object.fromEntries(spec.fields.map((f) => [f.name, f.default])),
  )
  const [secretSlug, setSecretSlug] = useState('')
  const [spaceId, setSpaceId] = useState('')
  const [showNew, setShowNew] = useState(false)
  const ns = useLabelSlug()
  const [nsValue, setNsValue] = useState('')
  const [nsKeyFile, setNsKeyFile] = useState('')
  const [nsPassphrase, setNsPassphrase] = useState('')

  // Les secrets que la personne peut choisir (ticket 8b109524) : les secrets partagés et,
  // pour l'administrateur des secrets, tous les secrets sans propriétaire.
  const secrets = useQuery({
    queryKey: ['secrets', 'choices', spec.secret_category],
    queryFn: () => api.listSecretChoices(spec.secret_category, 'person'),
  })
  const engineSecrets = secrets.data?.secrets ?? []
  const isKeyfile = spec.secret_kind === 'keyfile'

  const create = useMutation({
    mutationFn: () => api.createDbConnection({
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
  const [nsVerified, setNsVerified] = useState('')
  // La connexion est éprouvée avec les paramètres déjà saisis avant que le
  // secret soit enregistré (0d575422) : un secret faux n'est jamais stocké.
  const verify = { engine: spec.engine, params }
  const createSecret = useMutation({
    mutationFn: () =>
      api.createMySecret({
        verify,
        ...(isKeyfile
          ? // Clé privée facultative (dc22b381) : sans fichier, la valeur saisie
            // (mot de passe ou jeton d'accès programmatique) est envoyée à la place.
            nsKeyFile
            ? { slug: ns.finalSlug, label: ns.label, category: spec.secret_category, key_file: nsKeyFile, passphrase: nsPassphrase }
            : { slug: ns.finalSlug, label: ns.label, category: spec.secret_category, value: nsValue }
          : { slug: ns.finalSlug, label: ns.label, category: spec.secret_category, value: nsValue }),
      }),
    onMutate: () => setNsVerified(''),
    onSuccess: async (res) => {
      setNsVerified(t('secretVerified', { identity: res.identity ?? '', version: res.server_version ?? '' }))
      setSecretSlug(ns.finalSlug)
      setShowNew(false)
      ns.reset()
      setNsValue('')
      setNsKeyFile('')
      setNsPassphrase('')
      await queryClient.invalidateQueries({ queryKey: ['secrets'] })
    },
  })
  const errors = [create.error, createSecret.error].flatMap((e) => (e ? errorMessages(t, e) : []))

  const onKeyFile = (file: File | undefined) => {
    if (!file) return
    const reader = new FileReader()
    reader.onload = () => setNsKeyFile(String(reader.result).split(',')[1] ?? '')
    reader.readAsDataURL(file)
  }

  const setParam = (name: string, value: string) => setParams((p) => ({ ...p, [name]: value }))

  return (
    <section
      role="dialog"
      aria-label={t('newConnectionFor', { forge: engineName(t, spec.engine) })}
      className="panel panel-form stack"
    >
      <div className="panel-head">
        <h3 className="panel-title">{t('newConnectionFor', { forge: engineName(t, spec.engine) })}</h3>
        <button type="button" className="btn btn-sm" onClick={onClose}>
          {t('cancel')}
        </button>
      </div>
      <ErrorList messages={errors} />
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          create.mutate()
        }}
      >
        <LabelSlugFields idPrefix="db" state={conn} labelText={t('colLabel')} slugText={t('slugLabel')} />
        <ConnectionSpaceField id="db-space" value={spaceId} onChange={setSpaceId} />
        {spec.fields.map((f) => (
          <div key={f.name} className="field">
            <label className="field-label" htmlFor={`db-${f.name}`}>
              {t(`dbField_${f.name}`)}
            </label>
            {f.kind === 'select' ? (
              <select
                id={`db-${f.name}`}
                className="select"
                value={params[f.name] ?? ''}
                onChange={(e) => setParam(f.name, e.target.value)}
              >
                {f.options.map((o) => (
                  <option key={o} value={o}>
                    {o}
                  </option>
                ))}
              </select>
            ) : (
              <input
                id={`db-${f.name}`}
                className="input"
                type={f.kind === 'number' ? 'number' : 'text'}
                value={params[f.name] ?? ''}
                onChange={(e) => setParam(f.name, e.target.value)}
              />
            )}
            {/* Aide d'un champ, quand le moteur en a une (dbt Cloud : où lire ses adresses). */}
            {i18n.exists(`dbFieldHelp_${f.name}`) ? <p className="field-hint">{t(`dbFieldHelp_${f.name}`)}</p> : null}
          </div>
        ))}
        <div className="field">
          <label className="field-label" htmlFor="db-secret">
            {t(i18n.exists(`dbSecretLabel_${spec.engine}`) ? `dbSecretLabel_${spec.engine}` : 'dbSecretLabel')}
          </label>
          <div className="field-inline">
            <select id="db-secret" className="select" value={secretSlug} onChange={(e) => setSecretSlug(e.target.value)}>
              <option value="">{engineSecrets.length > 0 ? t('chooseSecret') : t('noSecretForForge')}</option>
              {engineSecrets.map((s) => (
                <option key={s.slug} value={s.slug}>
                  {s.label} ({s.slug})
                </option>
              ))}
            </select>
            <button type="button" className="btn" onClick={() => setShowNew((v) => !v)}>
              +
            </button>
          </div>
        </div>
        {showNew ? (
          <fieldset className="fieldset">
            <legend>{t('newSecretTitle')}</legend>
            <LabelSlugFields idPrefix="db-ns" state={ns} labelText={t('colLabel')} slugText={t('slugLabel')} />
            {isKeyfile ? (
              <>
                <div className="field">
                  <label className="field-label" htmlFor="db-ns-key">
                    {t('keyFileOptionalLabel')}
                  </label>
                  <input id="db-ns-key" type="file" onChange={(e) => onKeyFile(e.target.files?.[0])} />
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="db-ns-pass">
                    {t('passphraseLabel')}
                  </label>
                  <input
                    id="db-ns-pass"
                    className="input"
                    type="password"
                    value={nsPassphrase}
                    onChange={(e) => setNsPassphrase(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="db-ns-password">
                    {t('keyfilePasswordLabel')}
                  </label>
                  <input
                    id="db-ns-password"
                    className="input"
                    type="password"
                    value={nsValue}
                    disabled={!!nsKeyFile}
                    onChange={(e) => setNsValue(e.target.value)}
                  />
                  <p className="field-hint">{t('keyfilePasswordHelp')}</p>
                </div>
              </>
            ) : (
              <div className="field">
                <label className="field-label" htmlFor="db-ns-value">
                  {t('valueLabel')}
                </label>
                <input
                  id="db-ns-value"
                  className="input"
                  type="password"
                  value={nsValue}
                  onChange={(e) => setNsValue(e.target.value)}
                />
              </div>
            )}
            <div>
              <BusyButton
                type="button"
                className="btn"
                busy={createSecret.isPending}
                busyText={t('verifyRunning')}
                disabled={!ns.finalSlug || (isKeyfile ? !nsKeyFile && !nsValue : !nsValue)}
                onClick={() => createSecret.mutate()}
              >
                {t('testAndCreate')}
              </BusyButton>
            </div>
          </fieldset>
        ) : null}
        {nsVerified ? <p className="badge badge-ok">{nsVerified}</p> : null}
        <div>
          <BusyButton type="submit" className="btn btn-primary" busy={create.isPending} busyText={t('verifyRunning')}>
            {t('verifyAndSave')}
          </BusyButton>
        </div>
      </form>
    </section>
  )
}

export function DatabasesSection({ filter = NO_FILTER }: { filter?: ConnectionFilterValue }) {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  // Écrire une connexion exige `connections:write` (toutes les routes). Le serveur ne liste que
  // les connexions de la personne (ou de l'application pour l'administrateur) : qui la voit la gère.
  const canWrite = useGlobalCan()('connections:write')
  const [messages, setMessages] = useState<string[]>([])
  const [menuOpen, setMenuOpen] = useState(false)
  const [menuSearch, setMenuSearch] = useState('')
  const [popupEngine, setPopupEngine] = useState<DbEngineSpec | null>(null)
  const [deleting, setDeleting] = useState('')
  const [alsoDeleteSecret, setAlsoDeleteSecret] = useState(false)
  // Retour du parcours OAuth Salesforce (ticket 8f6ce237) : `sf_connected` (la connexion
  // enregistrée) ou `sf_error` (un code) dans l'adresse. Lu une fois, puis retiré. Sur un
  // refus, la popup se rouvre avec la saisie d'avant le départ et le message.
  const [searchParams, setSearchParams] = useSearchParams()
  const sfConnected = searchParams.get('sf_connected')
  const sfError = searchParams.get('sf_error')
  const [sfDraft] = useState<SalesforceDraft | null>(() => (sfError ? readSalesforceDraft() : null))
  const [sfReturnOpen, setSfReturnOpen] = useState(Boolean(sfError))
  const sectionRef = useRef<HTMLElement>(null)
  const dismissSfReturn = () => {
    const next = new URLSearchParams(searchParams)
    next.delete('sf_connected')
    next.delete('sf_error')
    setSearchParams(next, { replace: true })
    setSfReturnOpen(false)
    clearSalesforceDraft()
  }
  useEffect(() => {
    // Connexion enregistrée : la saisie gardée pour l'aller-retour n'a plus d'objet.
    if (sfConnected) clearSalesforceDraft()
    // Le résultat s'affiche dans cette section, plus bas dans la page : on y amène.
    // `scrollIntoView` manque dans certains environnements (tests) : sans lui, rien.
    if (sfConnected || sfError) sectionRef.current?.scrollIntoView?.({ block: 'start' })
  }, [sfConnected, sfError])

  const list = useQuery({ queryKey: ['db-connections'], queryFn: api.listDbConnections })
  const engines = useQuery({ queryKey: ['db-engines'], queryFn: api.listDbEngines })
  const invalidate = async () => {
    await queryClient.invalidateQueries({ queryKey: ['db-connections'] })
    await queryClient.invalidateQueries({ queryKey: ['secrets'] })
  }
  // Les erreurs de la section (suppression refusée) ; celles de la popup y restent
  // (ticket fd8223ac).
  const onError = (err: unknown) => setMessages(errorMessages(t, err))
  const closePopup = () => setPopupEngine(null)

  // Comme « Tester » d'une forge (ticket 153d3873) : une erreur de requête s'affiche.
  const test = useMutation({
    mutationFn: (id: string) => api.testDbConnection(id),
    onMutate: () => setMessages([]),
    onSuccess: invalidate,
    onError,
  })
  const reconnect = useMutation({
    mutationFn: (id: string) => api.startSalesforceOAuth({ reconnect: id }),
    onSuccess: (res) => salesforceNavigation.go(res.url),
    onError,
  })
  const remove = useMutation({
    mutationFn: ({ id, deleteSecret }: { id: string; deleteSecret: boolean }) => api.deleteDbConnection(id, deleteSecret),
    onSuccess: async () => {
      setDeleting('')
      setAlsoDeleteSecret(false)
      await invalidate()
    },
    onError,
  })

  const formatDate = (iso: string | null) =>
    iso ? new Intl.DateTimeFormat(i18n.resolvedLanguage).format(new Date(iso)) : t('neverChecked')
  const engineSpecs = engines.data?.engines ?? []
  const menuEngines = engineSpecs.filter((e) =>
    engineName(t, e.engine).toLowerCase().includes(menuSearch.toLowerCase()),
  )
  const connections = list.data?.connections ?? []
  const shown = connections.filter((c) => matchesFilter(c, filter))
  const salesforceSpec = engineSpecs.find((e) => e.engine === SALESFORCE)
  const connectedRow = sfConnected ? connections.find((c) => c.id === sfConnected) : undefined
  // Refus au retour d'une **reconnexion** (pas de saisie gardée) : le message suffit.
  const sfReturnMessage = sfError ? salesforceReturnError(t, sfError) : ''
  const reopenSalesforce = sfReturnOpen && sfDraft !== null && salesforceSpec !== undefined && !popupEngine

  return (
    <section className="page-section" ref={sectionRef}>
      <div className="section-head">
        <h2 className="section-title">{t('databasesList')}</h2>
        {canWrite ? (
        <div className="menu-anchor">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              setMenuOpen((v) => !v)
              if (popupEngine) closePopup()
            }}
          >
            {t('addDatabase')}
          </button>
          {menuOpen ? (
            <div className="menu-popover">
              <input
                className="input"
                aria-label={t('searchEngine')}
                placeholder={t('searchEngine')}
                value={menuSearch}
                onChange={(e) => setMenuSearch(e.target.value)}
              />
              <ul className="list-plain">
                {menuEngines.map((e) => (
                  <li key={e.engine}>
                    <button
                      type="button"
                      className="menu-item"
                      onClick={() => {
                        setMessages([])
                        if (sfError || sfConnected) dismissSfReturn()
                        setPopupEngine(e)
                        setMenuOpen(false)
                        setMenuSearch('')
                      }}
                    >
                      {engineName(t, e.engine)} — {t(`dbPrecision_${e.engine}`)}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
        ) : null}
      </div>
      <ErrorList messages={messages} />
      {sfConnected ? (
        <div className="stack-tight" role="group" aria-label={t('sfReturnGroup')}>
          <p role="status" className="info-note">
            {connectedRow
              ? t('sfConnected', { label: connectedRow.label, user: connectedRow.identity })
              : t('sfConnectedUnknown')}
          </p>
          <div className="row">
            <button type="button" className="btn-link" onClick={dismissSfReturn}>
              {t('close')}
            </button>
          </div>
        </div>
      ) : null}
      {sfError && !reopenSalesforce && sfReturnOpen ? (
        <div className="stack-tight" role="group" aria-label={t('sfReturnGroup')}>
          <ErrorList messages={[sfReturnMessage]} />
          <div className="row">
            <button type="button" className="btn-link" onClick={dismissSfReturn}>
              {t('close')}
            </button>
          </div>
        </div>
      ) : null}

      {reopenSalesforce ? (
        <SalesforcePopup
          spec={salesforceSpec}
          onClose={dismissSfReturn}
          invalidate={invalidate}
          draft={sfDraft}
          returnError={sfReturnMessage}
        />
      ) : null}
      {popupEngine && popupEngine.engine === SALESFORCE ? (
        <SalesforcePopup spec={popupEngine} onClose={closePopup} invalidate={invalidate} />
      ) : null}
      {popupEngine && popupEngine.engine !== SALESFORCE ? (
        <DbEnginePopup key={popupEngine.engine} spec={popupEngine} onClose={closePopup} invalidate={invalidate} />
      ) : null}

      {shown.length > 0 ? (
        <div className="panel table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('colLabel')}</th>
                <th>{t('colEngine')}</th>
                <th>{t('colTarget')}</th>
                <th>{t('colIdentity')}</th>
                <th>{t('colServerVersion')}</th>
                <th>{t('colStatus')}</th>
                <th>{t('colLastCheck')}</th>
                <th>{t('colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((c) => (
                <tr key={c.id}>
                  <td>
                    {c.label} <OwnerBadge connection={c} />
                    <div className="mono muted small">{c.slug}</div>
                    {canWrite && c.needs_space ? (
                      <AttachSpace kind="database" connectionId={c.id} invalidate={invalidate} />
                    ) : null}
                  </td>
                  <td>
                    {engineName(t, c.engine)}
                    {c.engine === SALESFORCE && c.details?.mode ? (
                      <div className="muted small">{t(`sfMode_${c.details.mode}`)}</div>
                    ) : null}
                  </td>
                  <td>
                    {c.engine === SALESFORCE && (c.details?.org_name || c.details?.org_id) ? (
                      <div>
                        {c.details.org_name || t('sfOrgUnnamed')}
                        {c.details.org_id ? <span className="mono muted small"> {c.details.org_id}</span> : null}
                      </div>
                    ) : null}
                    {c.engine === DBT_CLOUD && c.details?.account_name ? (
                      // Ticket 6bddc167 : le compte (nom et identifiant), puis son adresse.
                      <div>
                        {c.details.account_name}
                        <span className="mono muted small"> {c.details.account_id}</span>
                      </div>
                    ) : null}
                    <code>{c.target}</code>
                  </td>
                  <td>{c.engine === SALESFORCE ? t('sfCollectsAs', { user: c.identity }) : c.identity}</td>
                  <td>{c.server_version}</td>
                  <td>
                    <ConnectionStatus status={c.last_status} errorCode={c.last_error_code} />
                  </td>
                  <td>{formatDate(c.last_checked_at)}</td>
                  <td>
                    {canWrite ? (
                    <div className="actions">
                      <BusyButton
                        type="button"
                        className="btn btn-sm"
                        busy={test.isPending && test.variables === c.id}
                        busyText={t('testRunning')}
                        onClick={() => test.mutate(c.id)}
                      >
                        {t('test')}
                      </BusyButton>
                      {isSalesforceUser(c) && c.last_error_code === SF_TOKEN_REVOKED ? (
                        <BusyButton
                          type="button"
                          className="btn btn-sm btn-primary"
                          busy={reconnect.isPending && reconnect.variables === c.id}
                          busyText={t('sfConnecting')}
                          onClick={() => {
                            setMessages([])
                            reconnect.mutate(c.id)
                          }}
                        >
                          {t('sfReconnect')}
                        </BusyButton>
                      ) : null}
                      {deleting === c.id ? (
                        <div className="stack stack-tight">
                          {c.secret_used_by_others > 0 ? (
                            <span>
                              {t('deleteConnectionSecretShared', { slug: c.secret_slug, count: c.secret_used_by_others })}
                            </span>
                          ) : !c.secret_deletable ? null : (
                            // Ticket 0c59c37d : la case n'est proposée que si le secret partira
                            // (le serveur répond 204 même quand il le garde).
                            <label className="check">
                              <input
                                type="checkbox"
                                checked={alsoDeleteSecret}
                                onChange={(e) => setAlsoDeleteSecret(e.target.checked)}
                              />
                              {t('deleteAlsoSecretNamed', { label: c.secret_label, slug: c.secret_slug })}
                            </label>
                          )}
                          <span className="actions">
                            <button
                              type="button"
                              className="btn btn-sm btn-danger"
                              onClick={() => remove.mutate({ id: c.id, deleteSecret: alsoDeleteSecret })}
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
                            setDeleting(c.id)
                          }}
                        >
                          {t('delete')}
                        </button>
                      )}
                    </div>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="empty-note">{t(connections.length > 0 ? 'connectionFilterNone' : 'noDatabases')}</div>
      )}
    </section>
  )
}
