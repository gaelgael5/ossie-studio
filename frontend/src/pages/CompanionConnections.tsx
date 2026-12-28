import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type {
  AnnouncedModel,
  CompanionConnection,
  CompanionConnectionInput,
  CompanionConnectionProtocol,
  CompanionConnectionsAdmin,
} from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CreateButton } from '../components/CreatePanel'
import { ErrorList } from '../components/ErrorList'
import { useSession } from '../hooks'
import { isComposing } from '../keyboard'
import { sameFormValue } from '../formEdits'
import { useSwitchGuard, useUnsaved } from '../referentiels/unsaved'

// Connexions de modèles (epic « Compagnons — lot 3 », ticket 4c851115 ; Gael : « il peut
// faire les deux. soit en mettre une à tout le monde soit laisser la possibilité aux
// utilisateurs de mettre la leur. ça reste l'admin qui choisit les plateformes
// possibles. la clé personnelle prime. »). Section du back-office des compagnons :
// créer, modifier, supprimer une connexion, et lire les modèles qu'elle annonce
// (« Tester ») pour y cocher les modèles autorisés.
//
// La clé commune ne revient jamais du serveur : l'écran sait seulement qu'il y en a une
// (`has_key`). Le champ de la clé reste vide ; le remplir remplace la clé enregistrée.
// Lecture : companions:read ; le reste : companions:write.

const QUERY_KEY = ['companion-connections']
// Le formulaire ouvert déclare sa saisie à la garde de sortie (ticket 2 de l'epic « Ne jamais
// perdre une saisie ») ; le fermer ou en ouvrir un autre pose la question.
const FORM_ID = 'companion-connection-form'

export function CompanionConnections() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const readOnly = !globalCapabilities(useSession().data).includes('companions:write')
  const list = useQuery({ queryKey: QUERY_KEY, queryFn: api.getCompanionConnections })
  const [creating, setCreating] = useState(false)
  const [openId, setOpenId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const [notice, setNotice] = useState('')
  const connections = list.data?.connections ?? []
  const opened = connections.find((c) => c.id === openId)
  const deleting = connections.find((c) => c.id === deletingId)
  const close = () => {
    setCreating(false)
    setOpenId(null)
    setDeletingId(null)
  }
  const done = async (text: string) => {
    close()
    setNotice(text)
    // La section des règles de choix (ticket ecde63ad) liste les connexions : elle se relit.
    void queryClient.invalidateQueries({ queryKey: ['companion-choice-rules'] })
    await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
  }
  const { guard, dialog: guardDialog } = useSwitchGuard()
  const leaving = (go: () => void) => guard([FORM_ID], go)
  const title = t('companionConnectionsTitle')
  return (
    <section className="panel stack" aria-label={title}>
      {guardDialog}
      <div className="panel-head">
        <h2 className="carto-detail-title">{title}</h2>
        {!readOnly && list.data ? (
          <CreateButton
            open={creating || opened !== undefined}
            onOpen={() => {
              close()
              setNotice('')
              setCreating(true)
            }}
          >
            {t('companionConnectionNew')}
          </CreateButton>
        ) : null}
      </div>
      <p className="muted small">{t('companionConnectionsIntro')}</p>
      <ErrorList messages={list.error ? errorMessages(t, list.error) : []} />
      {notice ? (
        <p role="status" className="info-note">
          {notice}
        </p>
      ) : null}
      {list.data && (creating || opened) ? (
        <ConnectionForm
          key={opened?.id ?? 'new'}
          connection={opened}
          admin={list.data}
          readOnly={readOnly}
          onSaved={done}
          onCancel={() => leaving(close)}
        />
      ) : null}
      {deleting ? (
        <DeleteConnectionDialog key={deleting.id} connection={deleting} onDeleted={done} onCancel={close} />
      ) : null}
      {connections.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('companionConnectionLabel')}</th>
                <th>{t('companionConnectionColKeys')}</th>
                <th>{t('companionConnectionColModels')}</th>
                <th>{t('colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {connections.map((c) => (
                <tr key={c.id}>
                  <td>
                    <strong>{c.label}</strong>{' '}
                    <span className="badge badge-muted">{t(`companionConnectionProtocolShort.${c.protocol}`)}</span>
                    <div className="muted small mono">{c.base_url}</div>
                    {c.portal_url ? (
                      <div className="small">
                        <a href={c.portal_url} target="_blank" rel="noreferrer noopener">
                          {t('companionConnectionPortalLink')}
                        </a>
                      </div>
                    ) : null}
                  </td>
                  <td>
                    <div>{c.has_key ? t('companionConnectionHasKey') : t('companionConnectionNoKey')}</div>
                    {c.personal_keys ? <div className="muted small">{t('companionConnectionPersonalAllowed')}</div> : null}
                  </td>
                  <td>
                    {c.models.length === 0
                      ? t('companionConnectionAllModels')
                      : t('companionConnectionModelCount', { count: c.models.length })}
                  </td>
                  <td>
                    <div className="actions">
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() =>
                          leaving(() => {
                            close()
                            setNotice('')
                            setOpenId(c.id)
                          })
                        }
                      >
                        {readOnly ? t('companionConnectionView') : t('companionConnectionEdit')}
                      </button>
                      {!readOnly ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={() =>
                            leaving(() => {
                              close()
                              setNotice('')
                              setDeletingId(c.id)
                            })
                          }
                        >
                          {t('companionConnectionDelete')}
                        </button>
                      ) : null}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : list.data ? (
        <div className="empty-note">{t('companionConnectionsEmpty')}</div>
      ) : null}
    </section>
  )
}

/** Création, modification ou (en lecture seule) consultation d'une connexion. */
function ConnectionForm({
  connection,
  admin,
  readOnly,
  onSaved,
  onCancel,
}: {
  connection?: CompanionConnection
  admin: CompanionConnectionsAdmin
  readOnly: boolean
  onSaved: (notice: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const limits = admin.limits
  const [label, setLabel] = useState(connection?.label ?? '')
  const [protocol, setProtocol] = useState<CompanionConnectionProtocol>(
    connection?.protocol ?? admin.protocols[0] ?? 'anthropic',
  )
  const [baseUrl, setBaseUrl] = useState(connection?.base_url ?? '')
  const [key, setKey] = useState('')
  const [removeKey, setRemoveKey] = useState(false)
  const [personalKeys, setPersonalKeys] = useState(connection?.personal_keys ?? false)
  const [models, setModels] = useState<string[]>(connection?.models ?? [])
  const [identityHeader, setIdentityHeader] = useState(connection?.identity_header ?? '')
  const [portalUrl, setPortalUrl] = useState(connection?.portal_url ?? '')
  const hasKey = connection?.has_key ?? false
  // La clé enregistrée n'est envoyée qu'à l'adresse pour laquelle elle a été saisie : le
  // serveur refuse de la garder si l'adresse change. On le dit avant l'envoi.
  const urlMoved = hasKey && !removeKey && !key.trim() && baseUrl.trim().replace(/\/+$/, '') !== connection?.base_url

  const probe = useMutation({
    mutationFn: () =>
      api.probeCompanionConnection({
        protocol,
        base_url: baseUrl,
        ...(key.trim() ? { key } : connection && !removeKey ? { connection_id: connection.id } : {}),
      }),
  })
  const save = useMutation({
    mutationFn: () => {
      const body: CompanionConnectionInput = {
        label,
        protocol,
        base_url: baseUrl,
        personal_keys: personalKeys,
        models,
        identity_header: identityHeader,
        portal_url: portalUrl,
        ...(key.trim() ? { key } : {}),
        ...(removeKey && !key.trim() ? { remove_key: true } : {}),
      }
      return connection ? api.updateCompanionConnection(connection.id, body) : api.createCompanionConnection(body)
    },
    onSuccess: (saved) =>
      onSaved(t(connection ? 'companionConnectionSaved' : 'companionConnectionCreated', { label: saved.label })),
  })
  const title = readOnly
    ? t('companionConnectionViewTitle', { label })
    : connection
      ? t('companionConnectionEditTitle')
      : t('companionConnectionCreateTitle')
  // Modifié : une valeur diffère de celle de l'ouverture (la connexion, ou un formulaire vide).
  const dirty =
    label !== (connection?.label ?? '') ||
    protocol !== (connection?.protocol ?? admin.protocols[0] ?? 'anthropic') ||
    baseUrl !== (connection?.base_url ?? '') ||
    key !== '' ||
    removeKey ||
    personalKeys !== (connection?.personal_keys ?? false) ||
    !sameFormValue(models, connection?.models ?? []) ||
    identityHeader !== (connection?.identity_header ?? '') ||
    portalUrl !== (connection?.portal_url ?? '')
  useUnsaved(FORM_ID, { label: title, dirty: !readOnly && dirty, saveable: true, saving: save.isPending }, () =>
    save.mutateAsync(),
  )
  return (
    <section className="panel panel-form panel-form-wide stack" role="region" aria-label={title}>
      <div className="panel-head">
        <h3 className="panel-title">{title}</h3>
        <button type="button" className="btn btn-sm" onClick={onCancel}>
          {readOnly ? t('close') : t('cancel')}
        </button>
      </div>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (!readOnly) save.mutate()
        }}
      >
        <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
        <div className="field">
          <label className="field-label" htmlFor="companion-connection-label">
            {t('companionConnectionLabel')}
          </label>
          <input
            id="companion-connection-label"
            className="input"
            autoComplete="off"
            maxLength={limits.label}
            value={label}
            disabled={readOnly}
            onChange={(e) => setLabel(e.target.value)}
          />
          <span className="field-hint">{t('companionConnectionLabelHint')}</span>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="companion-connection-protocol">
            {t('companionConnectionProtocol')}
          </label>
          <select
            id="companion-connection-protocol"
            className="select"
            value={protocol}
            disabled={readOnly}
            onChange={(e) => {
              setProtocol(e.target.value as CompanionConnectionProtocol)
              probe.reset()
            }}
          >
            {admin.protocols.map((p) => (
              <option key={p} value={p}>
                {t(`companionConnectionProtocolName.${p}`)}
              </option>
            ))}
          </select>
          <span className="field-hint">{t('companionConnectionProtocolHint')}</span>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="companion-connection-url">
            {t('companionConnectionUrl')}
          </label>
          <input
            id="companion-connection-url"
            className="input mono"
            autoComplete="off"
            spellCheck={false}
            maxLength={limits.url}
            value={baseUrl}
            disabled={readOnly}
            placeholder={protocol === 'anthropic' ? 'https://api.anthropic.com' : 'https://api.openai.com/v1'}
            onChange={(e) => setBaseUrl(e.target.value)}
          />
          <span className="field-hint">{t(`companionConnectionUrlHint.${protocol}`)}</span>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="companion-connection-key">
            {t('companionConnectionKey')}
          </label>
          {hasKey ? (
            <p className="small">
              <span className="badge badge-muted">{t('companionConnectionHasKey')}</span>
            </p>
          ) : null}
          {!readOnly ? (
            <input
              id="companion-connection-key"
              className="input mono"
              type="password"
              autoComplete="new-password"
              spellCheck={false}
              maxLength={limits.key}
              value={key}
              disabled={removeKey}
              placeholder={hasKey ? t('companionConnectionKeyKeepPlaceholder') : ''}
              onChange={(e) => {
                setKey(e.target.value)
                probe.reset()
              }}
            />
          ) : null}
          <span className="field-hint">{t('companionConnectionKeyHint')}</span>
          {hasKey && !readOnly ? (
            <label className="check">
              <input
                type="checkbox"
                checked={removeKey}
                onChange={(e) => {
                  setRemoveKey(e.target.checked)
                  if (e.target.checked) setKey('')
                  probe.reset()
                }}
              />
              <span>{t('companionConnectionRemoveKey')}</span>
            </label>
          ) : null}
          {urlMoved && !readOnly ? (
            <p className="field-hint warn-note" role="note">
              {t('companionConnectionKeyReenterHint')}
            </p>
          ) : null}
        </div>
        <label className="check">
          <input
            type="checkbox"
            checked={personalKeys}
            disabled={readOnly}
            onChange={(e) => setPersonalKeys(e.target.checked)}
          />
          <span>{t('companionConnectionPersonalKeys')}</span>
        </label>
        <span className="field-hint">{t('companionConnectionPersonalKeysHint')}</span>
        <ModelsField
          models={models}
          onChange={setModels}
          limits={limits}
          readOnly={readOnly}
          announced={probe.data?.models}
          probing={probe.isPending}
          probeError={probe.error}
          onProbe={() => probe.mutate()}
          canProbe={baseUrl.trim() !== ''}
        />
        <div className="field">
          <label className="field-label" htmlFor="companion-connection-header">
            {t('companionConnectionHeader')}
          </label>
          <input
            id="companion-connection-header"
            className="input mono"
            autoComplete="off"
            spellCheck={false}
            maxLength={limits.header}
            value={identityHeader}
            disabled={readOnly}
            placeholder="x-litellm-customer-id"
            onChange={(e) => setIdentityHeader(e.target.value)}
          />
          <span className="field-hint">{t('companionConnectionHeaderHint')}</span>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="companion-connection-portal">
            {t('companionConnectionPortal')}
          </label>
          <input
            id="companion-connection-portal"
            className="input mono"
            autoComplete="off"
            spellCheck={false}
            maxLength={limits.url}
            value={portalUrl}
            disabled={readOnly}
            onChange={(e) => setPortalUrl(e.target.value)}
          />
          <span className="field-hint">{t('companionConnectionPortalHint')}</span>
        </div>
        {!readOnly ? (
          <div className="actions">
            <BusyButton
              type="submit"
              className="btn btn-primary"
              busy={save.isPending}
              busyText={t('companionConnectionSaveBusy')}
            >
              {connection ? t('companionConnectionSave') : t('companionConnectionCreate')}
            </BusyButton>
          </div>
        ) : null}
      </form>
    </section>
  )
}

/** Les modèles autorisés : cochés dans la liste lue par « Tester », ou saisis à la main
 * quand la connexion ne sert pas (ou mal) sa liste. Aucun modèle : tous sont permis. */
function ModelsField({
  models,
  onChange,
  limits,
  readOnly,
  announced,
  probing,
  probeError,
  onProbe,
  canProbe,
}: {
  models: string[]
  onChange: (models: string[]) => void
  limits: CompanionConnectionsAdmin['limits']
  readOnly: boolean
  announced?: AnnouncedModel[]
  probing: boolean
  probeError: unknown
  onProbe: () => void
  canProbe: boolean
}) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [manual, setManual] = useState('')
  const selected = new Set(models)
  const shown = useMemo(() => {
    const needle = search.trim().toLowerCase()
    if (!announced) return []
    if (!needle) return announced
    return announced.filter((m) => m.id.toLowerCase().includes(needle) || m.display_name.toLowerCase().includes(needle))
  }, [announced, search])
  const toggle = (id: string, on: boolean) =>
    onChange(on ? (selected.has(id) ? models : [...models, id]) : models.filter((m) => m !== id))
  const addManual = () => {
    const name = manual.trim()
    if (!name) return
    if (!selected.has(name)) onChange([...models, name])
    setManual('')
  }
  const title = t('companionConnectionModels')
  return (
    <div className="stack-tight" role="group" aria-label={title}>
      <h4 className="field-label">{title}</h4>
      <span className="field-hint">{t('companionConnectionModelsHint')}</span>
      {!readOnly ? (
        <div className="row">
          <BusyButton
            type="button"
            className="btn"
            busy={probing}
            busyText={t('companionConnectionProbeBusy')}
            disabled={!canProbe}
            onClick={onProbe}
          >
            {t('companionConnectionProbe')}
          </BusyButton>
        </div>
      ) : null}
      <ErrorList messages={probeError ? errorMessages(t, probeError) : []} />
      {announced ? (
        <>
          <p role="status" className="small">
            {announced.length === 0
              ? t('companionConnectionProbeEmpty')
              : t('companionConnectionProbeFound', { count: announced.length })}
          </p>
          {announced.length > 0 ? (
            <>
              <input
                type="search"
                className="input"
                aria-label={t('companionConnectionModelSearch')}
                placeholder={t('companionConnectionModelSearch')}
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              <ul className="model-pick-list">
                {shown.map((m) => (
                  <li key={m.id}>
                    <label className="check">
                      <input
                        type="checkbox"
                        checked={selected.has(m.id)}
                        onChange={(e) => toggle(m.id, e.target.checked)}
                      />
                      <span className="mono">{m.id}</span>
                      {m.display_name && m.display_name !== m.id ? (
                        <span className="muted small">{m.display_name}</span>
                      ) : null}
                    </label>
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </>
      ) : null}
      {models.length > 0 ? (
        <ul className="chip-row" aria-label={t('companionConnectionModelsChosen')}>
          {models.map((m) => (
            <li key={m} className="chip mono">
              {m}
              {!readOnly ? (
                <button
                  type="button"
                  className="chip-remove"
                  aria-label={t('companionConnectionModelRemove', { model: m })}
                  onClick={() => toggle(m, false)}
                >
                  ×
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted small">{t('companionConnectionAllModels')}</p>
      )}
      {!readOnly ? (
        <div className="row">
          <input
            className="input mono"
            aria-label={t('companionConnectionModelManual')}
            placeholder={t('companionConnectionModelManual')}
            maxLength={limits.model}
            value={manual}
            onChange={(e) => setManual(e.target.value)}
            onKeyDown={(e) => {
              // Pas pendant une composition : Entrée y valide les caractères (61153ea5).
              if (e.key === 'Enter' && !isComposing(e)) {
                e.preventDefault()
                addManual()
              }
            }}
          />
          <button type="button" className="btn" disabled={!manual.trim()} onClick={addManual}>
            {t('companionConnectionModelAdd')}
          </button>
        </div>
      ) : null}
    </div>
  )
}

/** Confirmation d'une suppression : la clé commune part avec la connexion. */
function DeleteConnectionDialog({
  connection,
  onDeleted,
  onCancel,
}: {
  connection: CompanionConnection
  onDeleted: (notice: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const remove = useMutation({
    mutationFn: () => api.deleteCompanionConnection(connection.id),
    onSuccess: () => onDeleted(t('companionConnectionDeleted', { label: connection.label })),
  })
  // Les règles de choix qui la citent (ticket ecde63ad) : nommées avant la suppression,
  // puisqu'elle en sortira.
  const rules = (connection.rules ?? []).map((r) => r.role_label ?? t('companionRuleEveryone'))
  return (
    <div className="panel stack" role="alertdialog" aria-label={t('companionConnectionDeleteTitle')}>
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <p>{t('companionConnectionDeleteConfirmText', { label: connection.label })}</p>
      {connection.has_key ? <p>{t('companionConnectionDeleteKey')}</p> : null}
      {rules.length > 0 ? <p>{t('companionConnectionDeleteRules', { rules: rules.join(', ') })}</p> : null}
      <div className="row">
        <BusyButton
          type="button"
          className="btn btn-danger"
          busy={remove.isPending}
          busyText={t('companionConnectionDeleteBusy')}
          onClick={() => remove.mutate()}
        >
          {t('companionConnectionDeleteConfirm')}
        </BusyButton>
        <button type="button" className="btn" onClick={onCancel}>
          {t('cancel')}
        </button>
      </div>
    </div>
  )
}
