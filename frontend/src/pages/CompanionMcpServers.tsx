import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { companionMcpApi } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type {
  CompanionMcpAccessMode,
  CompanionMcpAdmin,
  CompanionMcpLimits,
  CompanionMcpServer,
  CompanionMcpToolListing,
  MyCompanionMcp,
} from '../apiClient'
import { errorMessages } from '../errors'
import { formatDateTime } from '../format'
import { BusyButton } from '../components/BusyButton'
import { CreateButton, CreatePanel } from '../components/CreatePanel'
import { ErrorList } from '../components/ErrorList'
import { MY_MCP_KEY, McpAccess } from '../companion/McpAccess'
import { McpOAuthReturn } from '../companion/McpOAuthReturn'
import { useSession } from '../hooks'
import { McpAccessModes } from './CompanionMcpAccessModes'
import { useSwitchGuard, useUnsaved } from '../referentiels/unsaved'

// MCP supplémentaires des compagnons (epic « Compagnons — lot 2 », ticket e1c4c9ae ;
// Gael : « L'admin valide. […] Pour tout le monde. Il valide surtout l'URL et le
// catalogue. »). Section du back-office des compagnons : les propositions des
// utilisateurs à valider ou refuser, le catalogue (validé = proposé à tout le monde), et
// pour chaque entrée les outils que les compagnons ont le droit d'appeler.
//
// Aucun outil n'est autorisé tant que l'administrateur ne l'a pas coché, et un MCP sans
// outil coché n'est branché sur aucune session. Chaque appel d'un outil coché demande
// une confirmation à l'utilisateur, sauf si l'administrateur a marqué l'outil « lecture
// seule » : ce qu'annonce le serveur pré-remplit la case, c'est l'administrateur qui
// décide. Lecture : companions:read ; le reste : companions:write.

const QUERY_KEY = ['companion-mcp-admin']
// Le formulaire d'ajout et la fiche ouverte (réglages, outils de chaque accès) déclarent leur
// saisie à la garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») ; fermer ou
// ouvrir autre chose à leur place pose la question.
const UNSAVED_PREFIX = 'companion-mcp:'

type Mode = { kind: 'add' } | { kind: 'open' | 'refuse' | 'remove'; id: string } | null

export function CompanionMcpServers() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const readOnly = !globalCapabilities(useSession().data).includes('companions:write')
  const admin = useQuery({ queryKey: QUERY_KEY, queryFn: companionMcpApi.admin })
  // Retour de « Se connecter » lancé depuis une fiche : la fiche se rouvre.
  const [params] = useSearchParams()
  const returned = params.get('mcp_connected')
  const [mode, setMode] = useState<Mode>(returned ? { kind: 'open', id: returned } : null)
  const [notice, setNotice] = useState('')
  const servers = admin.data?.servers ?? []
  const pending = servers.filter((s) => s.status === 'pending')
  const catalog = servers.filter((s) => s.status === 'validated')
  const refused = servers.filter((s) => s.status === 'refused')
  const target = mode && mode.kind !== 'add' ? servers.find((s) => s.id === mode.id) : undefined
  const { guard, dialog: guardDialog } = useSwitchGuard()
  /** Change ce qui est ouvert, puis fait `then` ; une saisie en cours pose d'abord la question. */
  const show = (next: Mode, then?: () => void) =>
    guard([UNSAVED_PREFIX], () => {
      setNotice('')
      setMode(next)
      then?.()
    })
  // Après un geste : la liste est relue, et « mes MCP » aussi (le catalogue a changé).
  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: QUERY_KEY }),
      queryClient.invalidateQueries({ queryKey: MY_MCP_KEY }),
    ])
  }
  const done = async (text: string, next: Mode = null) => {
    setMode(next)
    setNotice(text)
    await refresh()
  }
  const decide = useMutation({
    mutationFn: (server: CompanionMcpServer) => companionMcpApi.decide(server.id, 'validate'),
    // Validé : la fiche s'ouvre, pour choisir les outils autorisés.
    onSuccess: (server) => done(t('companionMcpAdminValidated', { label: server.label }), { kind: 'open', id: server.id }),
    onError: () => void refresh(),
  })
  const drop = useMutation({
    mutationFn: (server: CompanionMcpServer) => companionMcpApi.remove(server.id),
    onSuccess: (_result, server) => done(t('companionMcpAdminDeleted', { label: server.label })),
    onError: () => void refresh(),
  })
  const failure = admin.error ?? decide.error ?? drop.error
  const title = t('companionMcpAdminTitle')
  return (
    <section className="panel stack" aria-label={title}>
      {guardDialog}
      <div className="panel-head">
        <h2 className="carto-detail-title">{title}</h2>
        {!readOnly && admin.data ? (
          <CreateButton open={mode !== null} onOpen={() => show({ kind: 'add' })}>
            {t('companionMcpAdminAdd')}
          </CreateButton>
        ) : null}
      </div>
      <p className="muted small">{t('companionMcpAdminIntro')}</p>
      <McpOAuthReturn labelOf={(id) => servers.find((s) => s.id === id)?.label} />
      <ErrorList messages={failure ? errorMessages(t, failure) : []} />
      {notice ? (
        <p role="status" className="info-note">
          {notice}
        </p>
      ) : null}
      {admin.data && mode?.kind === 'add' ? (
        <AddForm
          limits={admin.data.limits}
          onAdded={(server) => done(t('companionMcpAdminAdded', { label: server.label }), { kind: 'open', id: server.id })}
          onCancel={() => show(null)}
        />
      ) : null}
      {target && mode?.kind === 'refuse' ? (
        <RefuseDialog
          key={target.id}
          server={target}
          limits={admin.data?.limits}
          onRefused={() => done(t('companionMcpAdminRefused', { label: target.label }))}
          onCancel={() => show(null)}
        />
      ) : null}
      {target && mode?.kind === 'remove' ? (
        <RemoveDialog
          key={target.id}
          server={target}
          onRemoved={(users) =>
            done(
              users > 0
                ? t('companionMcpAdminRemovedUsers', { label: target.label, count: users })
                : t('companionMcpAdminRemoved', { label: target.label }),
            )
          }
          onCancel={() => show(null)}
        />
      ) : null}
      {target && mode?.kind === 'open' ? (
        <ServerPanel
          key={target.id}
          server={target}
          limits={admin.data?.limits}
          callbackUrl={admin.data?.callback_url}
          oauthSecrets={admin.data?.oauth_secrets}
          readOnly={readOnly}
          onSaved={(text) => done(text, { kind: 'open', id: target.id })}
          onClose={() => show(null)}
        />
      ) : null}

      {pending.length > 0 ? (
        <div className="stack-tight" role="group" aria-label={t('companionMcpAdminPending')}>
          <h3 className="panel-title">{t('companionMcpAdminPending')}</h3>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('companionMcpLabel')}</th>
                  <th>{t('companionMcpAdminColProposed')}</th>
                  {!readOnly ? <th>{t('colActions')}</th> : null}
                </tr>
              </thead>
              <tbody>
                {pending.map((server) => (
                  <tr key={server.id}>
                    <td>
                      <strong>{server.label}</strong>
                      <div className="muted small mono">{server.url}</div>
                    </td>
                    <td>
                      <Proposed server={server} />
                    </td>
                    {!readOnly ? (
                      <td>
                        <div className="actions">
                          <BusyButton
                            type="button"
                            className="btn btn-sm btn-primary"
                            busy={decide.isPending && decide.variables?.id === server.id}
                            busyText={t('companionMcpAdminValidateBusy')}
                            disabled={decide.isPending}
                            onClick={() => show(null, () => decide.mutate(server))}
                          >
                            {t('companionMcpAdminValidate')}
                          </BusyButton>
                          <button type="button" className="btn btn-sm" onClick={() => show({ kind: 'refuse', id: server.id })}>
                            {t('companionMcpAdminRefuse')}
                          </button>
                        </div>
                      </td>
                    ) : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      <div className="stack-tight" role="group" aria-label={t('companionMcpAdminCatalog')}>
        <h3 className="panel-title">{t('companionMcpAdminCatalog')}</h3>
        {catalog.length > 0 ? (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('companionMcpLabel')}</th>
                  <th>{t('companionMcpAdminColTools')}</th>
                  <th>{t('companionMcpAdminColUsers')}</th>
                  <th>{t('colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {catalog.map((server) => (
                  <tr key={server.id}>
                    <td>
                      <strong>{server.label}</strong>{' '}
                      {server.open_access ? <span className="badge badge-muted">{t('companionMcpAdminOpenBadge')}</span> : null}
                      <div className="muted small mono">{server.url}</div>
                    </td>
                    <td>
                      {server.tools.length > 0 ? (
                        t('companionMcpAdminToolCount', { count: server.tools.length })
                      ) : (
                        <span className="badge badge-warn">{t('companionMcpAdminNoTool')}</span>
                      )}
                    </td>
                    <td>
                      {server.users === 0
                        ? t('companionMcpAdminNoUser')
                        : t('companionMcpAdminUsers', { count: server.users })}
                    </td>
                    <td>
                      <div className="actions">
                        <button type="button" className="btn btn-sm" onClick={() => show({ kind: 'open', id: server.id })}>
                          {readOnly ? t('companionMcpAdminView') : t('companionMcpAdminConfigure')}
                        </button>
                        {!readOnly ? (
                          <button
                            type="button"
                            className="btn btn-sm btn-danger"
                            onClick={() => show({ kind: 'remove', id: server.id })}
                          >
                            {t('companionMcpAdminRemove')}
                          </button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : admin.data ? (
          <div className="empty-note">{t('companionMcpAdminCatalogEmpty')}</div>
        ) : null}
      </div>

      {refused.length > 0 ? (
        <div className="stack-tight" role="group" aria-label={t('companionMcpAdminRefusedTitle')}>
          <h3 className="panel-title">{t('companionMcpAdminRefusedTitle')}</h3>
          <ul className="stack-tight">
            {refused.map((server) => (
              <li key={server.id} className="stack-tight">
                <div className="row">
                  <strong>{server.label}</strong>
                  {!readOnly ? (
                    <BusyButton
                      type="button"
                      className="btn btn-sm"
                      busy={drop.isPending && drop.variables?.id === server.id}
                      busyText={t('companionMcpBusy')}
                      disabled={drop.isPending}
                      onClick={() => show(null, () => drop.mutate(server))}
                      aria-label={t('companionMcpAdminDeleteLabel', { label: server.label })}
                    >
                      {t('companionMcpAdminDelete')}
                    </BusyButton>
                  ) : null}
                </div>
                <span className="muted small mono">{server.url}</span>
                <span className="small">
                  <Proposed server={server} />
                </span>
                <span className="small">{t('companionMcpAdminRefusedReason', { reason: server.refusal_reason })}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  )
}

/** Qui a proposé, et quand. */
function Proposed({ server }: { server: CompanionMcpServer }) {
  const { t, i18n } = useTranslation()
  const date = formatDateTime(server.proposed_at, i18n.language) ?? server.proposed_at
  return server.proposed_by
    ? t('companionMcpAdminProposedBy', { who: server.proposed_by, date })
    : t('companionMcpAdminProposedByNobody', { date })
}

/** Ajout direct au catalogue : un libellé et une URL en HTTPS, rien d'autre. */
function AddForm({
  limits,
  onAdded,
  onCancel,
}: {
  limits?: CompanionMcpLimits
  onAdded: (server: CompanionMcpServer) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const [label, setLabel] = useState('')
  const [url, setUrl] = useState('')
  const add = useMutation({ mutationFn: () => companionMcpApi.add({ label, url }), onSuccess: onAdded })
  useUnsaved(
    `${UNSAVED_PREFIX}add`,
    { label: t('companionMcpAdminAddTitle'), dirty: label !== '' || url !== '', saveable: true, saving: add.isPending },
    () => add.mutateAsync(),
  )
  return (
    <CreatePanel title={t('companionMcpAdminAddTitle')} onCancel={onCancel}>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          add.mutate()
        }}
      >
        <p className="muted small">{t('companionMcpAdminAddHint')}</p>
        <ErrorList messages={add.error ? errorMessages(t, add.error) : []} />
        <div className="field">
          <label className="field-label" htmlFor="companion-mcp-add-label">
            {t('companionMcpLabel')}
          </label>
          <input
            id="companion-mcp-add-label"
            className="input"
            autoComplete="off"
            maxLength={limits?.label}
            value={label}
            onChange={(e) => setLabel(e.target.value)}
          />
        </div>
        <div className="field">
          <label className="field-label" htmlFor="companion-mcp-add-url">
            {t('companionMcpUrl')}
          </label>
          <input
            id="companion-mcp-add-url"
            className="input mono"
            type="url"
            inputMode="url"
            autoComplete="off"
            placeholder="https://"
            maxLength={limits?.url}
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
          <span className="field-hint">{t('companionMcpUrlHint')}</span>
        </div>
        <div className="actions">
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={add.isPending}
            busyText={t('companionMcpProposeBusy')}
          >
            {t('companionMcpAdminAddConfirm')}
          </BusyButton>
        </div>
      </form>
    </CreatePanel>
  )
}

/** Refus d'une proposition : le motif est obligatoire, son auteur le lira. */
function RefuseDialog({
  server,
  limits,
  onRefused,
  onCancel,
}: {
  server: CompanionMcpServer
  limits?: CompanionMcpLimits
  onRefused: () => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  const refuse = useMutation({
    mutationFn: () => companionMcpApi.decide(server.id, 'refuse', reason),
    onSuccess: onRefused,
  })
  const title = t('companionMcpAdminRefuseTitle', { label: server.label })
  return (
    <section className="panel panel-form stack" role="region" aria-label={title}>
      <div className="panel-head">
        <h3 className="panel-title">{title}</h3>
        <button type="button" className="btn btn-sm" onClick={onCancel}>
          {t('cancel')}
        </button>
      </div>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          refuse.mutate()
        }}
      >
        <p className="muted small mono">{server.url}</p>
        <ErrorList messages={refuse.error ? errorMessages(t, refuse.error) : []} />
        <div className="field">
          <label className="field-label" htmlFor="companion-mcp-reason">
            {t('companionMcpAdminReason')}
          </label>
          <textarea
            id="companion-mcp-reason"
            className="textarea"
            rows={3}
            maxLength={limits?.reason}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          <span className="field-hint">{t('companionMcpAdminReasonHint')}</span>
        </div>
        <div className="actions">
          <BusyButton
            type="submit"
            className="btn btn-danger"
            busy={refuse.isPending}
            busyText={t('companionMcpAdminRefuseBusy')}
            disabled={reason.trim() === ''}
          >
            {t('companionMcpAdminRefuseConfirm')}
          </BusyButton>
        </div>
      </form>
    </section>
  )
}

/** Retrait d'une entrée du catalogue : dit combien d'utilisateurs l'ont activée. */
function RemoveDialog({
  server,
  onRemoved,
  onCancel,
}: {
  server: CompanionMcpServer
  onRemoved: (users: number) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const remove = useMutation({
    mutationFn: () => companionMcpApi.remove(server.id),
    onSuccess: ({ users }) => onRemoved(users),
  })
  return (
    <div className="panel stack" role="alertdialog" aria-label={t('companionMcpAdminRemoveTitle')}>
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <p>{t('companionMcpAdminRemoveText', { label: server.label })}</p>
      <p>
        {server.users === 0
          ? t('companionMcpAdminRemoveNoUser')
          : t('companionMcpAdminRemoveUsers', { count: server.users })}
      </p>
      <div className="row">
        <BusyButton
          type="button"
          className="btn btn-danger"
          busy={remove.isPending}
          busyText={t('companionMcpAdminRemoveBusy')}
          onClick={() => remove.mutate()}
        >
          {t('companionMcpAdminRemoveConfirm')}
        </BusyButton>
        <button type="button" className="btn" onClick={onCancel}>
          {t('cancel')}
        </button>
      </div>
    </div>
  )
}

/** La fiche d'une entrée du catalogue : ses réglages, mon accès, ses outils autorisés. */
function ServerPanel({
  server,
  limits,
  callbackUrl,
  oauthSecrets,
  readOnly,
  onSaved,
  onClose,
}: {
  server: CompanionMcpServer
  limits?: CompanionMcpLimits
  callbackUrl?: string
  oauthSecrets?: CompanionMcpAdmin['oauth_secrets']
  readOnly: boolean
  onSaved: (notice: string) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [label, setLabel] = useState(server.label)
  const [open, setOpen] = useState(server.open_access)
  // L'application OAuth enregistrée chez l'éditeur, quand il en demande une : son
  // identifiant, et le secret de l'administrateur qui porte son secret (par son slug).
  const savedClientId = server.oauth_client_id ?? ''
  const savedSecret = server.oauth_secret_slug ?? ''
  const [clientId, setClientId] = useState(savedClientId)
  const [secretSlug, setSecretSlug] = useState(savedSecret)
  const save = useMutation({
    mutationFn: () =>
      companionMcpApi.update(server.id, {
        label,
        open_access: open,
        oauth_client_id: clientId.trim(),
        oauth_secret_slug: secretSlug,
      }),
    onSuccess: (saved) => onSaved(t('companionMcpAdminSaved', { label: saved.label })),
  })
  const unchanged =
    label === server.label &&
    open === server.open_access &&
    clientId.trim() === savedClientId &&
    secretSlug === savedSecret
  const oauthTitle = t('companionMcpAdminOAuthTitle')
  // Mon propre accès à ce serveur : c'est avec lui que la liste des outils est lue.
  const mine = useQuery({ queryKey: MY_MCP_KEY, queryFn: companionMcpApi.mine, enabled: !readOnly })
  const entry = mine.data?.catalog?.find((e) => e.id === server.id)
  const title = t('companionMcpAdminPanelTitle', { label: server.label })
  useUnsaved(
    `${UNSAVED_PREFIX}server`,
    { label: title, dirty: !readOnly && !unchanged, saveable: true, saving: save.isPending },
    () => save.mutateAsync(),
  )
  return (
    <section className="panel panel-form panel-form-wide stack" role="region" aria-label={title}>
      <div className="panel-head">
        <h3 className="panel-title">{title}</h3>
        <button type="button" className="btn btn-sm" onClick={onClose}>
          {t('close')}
        </button>
      </div>
      <p className="muted small mono">{server.url}</p>
      <p className="muted small">{t('companionMcpAdminSessionName', { name: server.session_name })}</p>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (!readOnly) save.mutate()
        }}
      >
        <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
        <div className="field">
          <label className="field-label" htmlFor="companion-mcp-edit-label">
            {t('companionMcpLabel')}
          </label>
          <input
            id="companion-mcp-edit-label"
            className="input"
            autoComplete="off"
            maxLength={limits?.label}
            value={label}
            disabled={readOnly}
            onChange={(e) => setLabel(e.target.value)}
          />
        </div>
        <label className="check">
          <input type="checkbox" checked={open} disabled={readOnly} onChange={(e) => setOpen(e.target.checked)} />
          <span>{t('companionMcpAdminOpenAccess')}</span>
        </label>
        <span className="field-hint">{t('companionMcpAdminOpenAccessHint')}</span>
        <div className="stack-tight" role="group" aria-label={oauthTitle}>
          <h4 className="field-label">{oauthTitle}</h4>
          <p className="muted small">{t('companionMcpAdminOAuthIntro')}</p>
          {callbackUrl ? (
            <p className="small">
              {t('companionMcpAdminOAuthCallback')} <code className="mono">{callbackUrl}</code>
            </p>
          ) : null}
          <div className="field">
            <label className="field-label" htmlFor="companion-mcp-oauth-client">
              {t('companionMcpAdminOAuthClientId')}
            </label>
            <input
              id="companion-mcp-oauth-client"
              className="input mono"
              autoComplete="off"
              spellCheck={false}
              maxLength={limits?.client_id}
              value={clientId}
              disabled={readOnly}
              onChange={(e) => setClientId(e.target.value)}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="companion-mcp-oauth-secret">
              {t('companionMcpAdminOAuthSecret')}
            </label>
            <select
              id="companion-mcp-oauth-secret"
              className="select"
              value={secretSlug}
              disabled={readOnly}
              onChange={(e) => setSecretSlug(e.target.value)}
            >
              <option value="">{t('companionMcpAdminOAuthSecretNone')}</option>
              {(oauthSecrets ?? []).map((secret) => (
                <option key={secret.slug} value={secret.slug}>
                  {secret.label}
                </option>
              ))}
            </select>
            <span className="field-hint">{t('companionMcpAdminOAuthSecretHint')}</span>
          </div>
          {server.oauth_registered && !savedClientId ? (
            <p className="muted small">{t('companionMcpAdminOAuthRegistered')}</p>
          ) : null}
        </div>
        {!readOnly ? (
          <div className="actions">
            <BusyButton
              type="submit"
              className="btn"
              busy={save.isPending}
              busyText={t('companionMcpAdminSaveBusy')}
              disabled={unchanged}
            >
              {t('companionMcpAdminSave')}
            </BusyButton>
          </div>
        ) : null}
      </form>
      {entry && mine.data ? (
        <>
          <p className="muted small">{t('companionMcpAdminMyAccess')}</p>
          <McpAccess
            entry={entry}
            data={mine.data}
            returnTo="admin"
            onChanged={(next) => void queryClient.setQueryData<MyCompanionMcp>(MY_MCP_KEY, next)}
          />
        </>
      ) : null}
      {/* Ticket 21ea221f : accès individuel, global, ou les deux, chacun avec ses outils. */}
      <McpAccessModes server={server} readOnly={readOnly} onSaved={onSaved} />
      {server.individual_access !== false ? (
        <ToolsEditor key="individual" server={server} mode="individual" readOnly={readOnly} onSaved={onSaved} />
      ) : null}
      {server.global_access ? (
        <ToolsEditor key="global" server={server} mode="global" readOnly={readOnly} onSaved={onSaved} />
      ) : null}
    </section>
  )
}

type ToolRow = {
  name: string
  description: string
  /** Ce que dit le serveur : une indication seulement. */
  hint: boolean
  allowed: boolean
  readOnly: boolean
  /** Coché, mais le serveur ne l'expose plus. */
  missing: boolean
  /** Coché, mais changé par le serveur depuis sa validation : suspendu. */
  changed: boolean
}

function storedTools(server: CompanionMcpServer, mode: CompanionMcpAccessMode) {
  return mode === 'global' ? (server.global_tools ?? []) : server.tools
}

function storedRows(server: CompanionMcpServer, mode: CompanionMcpAccessMode): ToolRow[] {
  return storedTools(server, mode).map((tool) => ({
    name: tool.name,
    description: '',
    hint: false,
    allowed: true,
    readOnly: tool.read_only,
    missing: false,
    changed: tool.suspended ?? false,
  }))
}

/** Ce que le serveur expose, fusionné avec ce qui est coché à l'écran (gardé tel quel). */
function mergeRows(current: ToolRow[], listing: CompanionMcpToolListing): ToolRow[] {
  const before = new Map(current.map((row) => [row.name, row]))
  const exposed: ToolRow[] = (listing.tools ?? []).map((tool) => {
    const row = before.get(tool.name)
    return {
      name: tool.name,
      description: tool.description,
      hint: tool.read_only_hint,
      allowed: row ? row.allowed : tool.allowed,
      readOnly: row ? row.readOnly : tool.read_only,
      missing: false,
      changed: tool.changed ?? false,
    }
  })
  const names = new Set(exposed.map((row) => row.name))
  const gone = current.filter((row) => row.allowed && !names.has(row.name)).map((row) => ({ ...row, missing: true }))
  return [...exposed, ...gone]
}

/** Les outils autorisés d'un mode d'accès : aucun par défaut ; « lecture seule » dispense
 * de confirmation. Deux listes à part (ticket 21ea221f) : l'accès global et l'individuel. */
function ToolsEditor({
  server,
  mode,
  readOnly,
  onSaved,
}: {
  server: CompanionMcpServer
  mode: CompanionMcpAccessMode
  readOnly: boolean
  onSaved: (notice: string) => void
}) {
  const { t } = useTranslation()
  const [rows, setRows] = useState<ToolRow[]>(() => storedRows(server, mode))
  const [listing, setListing] = useState<CompanionMcpToolListing | null>(null)
  const read = useMutation({
    mutationFn: () => companionMcpApi.readTools(server.id, mode),
    onSuccess: (next) => {
      setListing(next)
      setRows((current) => mergeRows(current, next))
    },
  })
  const chosen = rows.filter((row) => row.allowed).map((row) => ({ name: row.name, read_only: row.readOnly }))
  const save = useMutation({
    mutationFn: () => companionMcpApi.setTools(server.id, chosen, mode),
    onSuccess: (saved) =>
      onSaved(
        t('companionMcpAdminToolsSaved', {
          label: saved.label,
          count: storedTools(saved, mode).length,
        }),
      ),
  })
  const stored = new Map(storedTools(server, mode).map((tool) => [tool.name, tool.read_only]))
  // Un outil suspendu se valide à nouveau en enregistrant, une fois la liste relue : c'est
  // la version lue qui est figée.
  const revalidate = listing !== null && rows.some((row) => row.allowed && row.changed)
  // Les cases diffèrent de ce qui est enregistré (la garde de sortie ne lit que cela : relire
  // la liste n'est pas une saisie).
  const edited = chosen.length !== stored.size || chosen.some((tool) => stored.get(tool.name) !== tool.read_only)
  const dirty = revalidate || edited
  const change = (name: string, patch: Partial<ToolRow>) => {
    save.reset()
    setRows((current) => current.map((row) => (row.name === name ? { ...row, ...patch } : row)))
  }
  const failure = read.error ?? save.error
  const global = mode === 'global'
  const title = t(
    global
      ? 'companionMcpAdminGlobalToolsTitle'
      : server.global_access
        ? 'companionMcpAdminIndividualToolsTitle'
        : 'companionMcpAdminToolsTitle',
  )
  // Décision 6 du ticket 21ea221f : un outil qui écrit, permis sur l'accès global, agit
  // dans le service distant sous l'identité du compte de cet accès, pas de la personne.
  const writesAsGlobal = global && chosen.some((tool) => !tool.read_only)
  useUnsaved(
    `${UNSAVED_PREFIX}tools:${mode}`,
    { label: title, dirty: !readOnly && edited, saveable: true, saving: save.isPending },
    () => save.mutateAsync(),
  )
  return (
    <div className="stack" role="group" aria-label={title}>
      <h4 className="panel-title">{title}</h4>
      <p className="muted small">{t(global ? 'companionMcpAdminGlobalToolsIntro' : 'companionMcpAdminToolsIntro')}</p>
      {writesAsGlobal ? (
        <p className="field-hint warn-note" role="note">
          {t('companionMcpAdminGlobalWriteWarning')}
        </p>
      ) : null}
      <ErrorList messages={failure ? errorMessages(t, failure) : []} />
      {!readOnly ? (
        <div className="row">
          <BusyButton
            type="button"
            className="btn btn-sm"
            busy={read.isPending}
            busyText={t('companionMcpAdminToolsReadBusy')}
            onClick={() => read.mutate()}
          >
            {t('companionMcpAdminToolsRead')}
          </BusyButton>
        </div>
      ) : null}
      {listing?.truncated ? <p className="small">{t('companionMcpAdminTruncated')}</p> : null}
      {listing && listing.ignored > 0 ? (
        <p className="small">{t('companionMcpAdminIgnored', { count: listing.ignored })}</p>
      ) : null}
      {rows.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('companionMcpAdminColTool')}</th>
                <th>{t('companionMcpAdminColAllowed')}</th>
                <th>{t('companionMcpAdminColReadOnly')}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.name}>
                  <td>
                    <code>{row.name}</code>{' '}
                    {row.missing ? <span className="badge badge-warn">{t('companionMcpAdminMissing')}</span> : null}
                    {row.changed && !row.missing ? (
                      <span className="badge badge-danger">{t('companionMcpAdminChanged')}</span>
                    ) : null}
                    {row.hint ? <span className="badge badge-muted">{t('companionMcpAdminHint')}</span> : null}
                    {row.description ? <div className="muted small">{row.description}</div> : null}
                  </td>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={t('companionMcpAdminAllow', { name: row.name })}
                      checked={row.allowed}
                      disabled={readOnly}
                      onChange={(e) =>
                        // Coché : l'indication du serveur pré-remplit « lecture seule »,
                        // l'administrateur la garde ou la retire. Décoché : plus rien.
                        change(row.name, { allowed: e.target.checked, readOnly: e.target.checked && row.hint })
                      }
                    />
                  </td>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={t('companionMcpAdminReadOnly', { name: row.name })}
                      checked={row.allowed && row.readOnly}
                      disabled={readOnly || !row.allowed}
                      onChange={(e) => change(row.name, { readOnly: e.target.checked })}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="empty-note">{t(listing ? 'companionMcpAdminToolsNoneExposed' : 'companionMcpAdminToolsNone')}</div>
      )}
      {!readOnly ? (
        <div className="actions">
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={save.isPending}
            busyText={t('companionMcpAdminSaveBusy')}
            disabled={!dirty}
            onClick={() => save.mutate()}
          >
            {t('companionMcpAdminToolsSave')}
          </BusyButton>
        </div>
      ) : null}
    </div>
  )
}
