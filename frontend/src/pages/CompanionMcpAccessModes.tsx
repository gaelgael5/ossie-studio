import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { companionMcpApi } from '../apiClient'
import type { CompanionMcpServer } from '../apiClient'
import { errorMessages } from '../errors'
import { formatDateTime } from '../format'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// MCP supplémentaires : accès global, individuel ou les deux (ticket 21ea221f ; Gael :
// « on peut imaginer une connexion globale en lecture seule et des connexions
// individuelles pour updater »). Sur la fiche d'un MCP du catalogue : les modes d'accès,
// et l'accès global que l'administrateur fournit une fois pour tout le monde — un jeton,
// ou une connexion OAuth avec le compte qu'il choisit. Le secret n'est jamais montré :
// l'écran n'en connaît que le genre et l'état. Les outils permis de chaque mode se
// règlent dans les listes d'outils, sous ce bloc.

export function McpAccessModes({
  server,
  readOnly,
  onSaved,
}: {
  server: CompanionMcpServer
  readOnly: boolean
  onSaved: (notice: string) => void
}) {
  const { t } = useTranslation()
  const savedIndividual = server.individual_access !== false
  const savedGlobal = server.global_access === true
  const [individual, setIndividual] = useState(savedIndividual)
  const [global, setGlobal] = useState(savedGlobal)
  const save = useMutation({
    mutationFn: () => companionMcpApi.setModes(server.id, { individual, global }),
    onSuccess: (saved) => onSaved(t('companionMcpAdminModesSaved', { label: saved.label })),
  })
  const unchanged = individual === savedIndividual && global === savedGlobal
  const title = t('companionMcpAdminModesTitle')
  return (
    <div className="stack" role="group" aria-label={title}>
      <h4 className="panel-title">{title}</h4>
      <p className="muted small">{t('companionMcpAdminModesIntro')}</p>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      <label className="check">
        <input
          type="checkbox"
          checked={individual}
          disabled={readOnly}
          onChange={(e) => {
            save.reset()
            setIndividual(e.target.checked)
          }}
        />
        <span>{t('companionMcpAdminModeIndividual')}</span>
      </label>
      <label className="check">
        <input
          type="checkbox"
          checked={global}
          disabled={readOnly}
          onChange={(e) => {
            save.reset()
            setGlobal(e.target.checked)
          }}
        />
        <span>{t('companionMcpAdminModeGlobal')}</span>
      </label>
      {individual && global ? <span className="field-hint">{t('companionMcpAdminModeBothHint')}</span> : null}
      {!individual && !global ? (
        <span className="field-hint warn-note" role="note">
          {t('companionMcpAdminModeNoneHint')}
        </span>
      ) : null}
      {!readOnly ? (
        <div className="actions">
          <BusyButton
            type="button"
            className="btn"
            busy={save.isPending}
            busyText={t('companionMcpAdminSaveBusy')}
            disabled={unchanged || (!individual && !global)}
            onClick={() => save.mutate()}
          >
            {t('companionMcpAdminModesSave')}
          </BusyButton>
        </div>
      ) : null}
      {savedGlobal ? <GlobalAccess server={server} readOnly={readOnly} onSaved={onSaved} /> : null}
    </div>
  )
}

/** L'accès global fourni : son état, et de quoi le fournir, le revérifier ou le retirer. */
function GlobalAccess({
  server,
  readOnly,
  onSaved,
}: {
  server: CompanionMcpServer
  readOnly: boolean
  onSaved: (notice: string) => void
}) {
  const { t, i18n } = useTranslation()
  const [token, setToken] = useState('')
  const [confirming, setConfirming] = useState(false)
  const global = server.global ?? { kind: '', state: 'none', checked_at: null }
  const saveToken = useMutation({
    mutationFn: () => companionMcpApi.setGlobalToken(server.id, token),
    onSuccess: (saved) => {
      setToken('')
      onSaved(t('companionMcpAdminGlobalSaved', { label: saved.label }))
    },
  })
  const connect = useMutation({
    mutationFn: () => companionMcpApi.globalOAuthStart(server.id),
    // Le navigateur part chez l'éditeur, où l'administrateur s'identifie avec le compte
    // de l'accès global ; il revient sur cette page.
    onSuccess: ({ url }) => window.location.assign(url),
  })
  const check = useMutation({
    mutationFn: () => companionMcpApi.checkGlobal(server.id),
    onSuccess: (saved) => onSaved(t('companionMcpAdminGlobalChecked', { label: saved.label })),
  })
  const remove = useMutation({
    mutationFn: () => companionMcpApi.removeGlobal(server.id),
    onSuccess: (saved) => {
      setConfirming(false)
      onSaved(t('companionMcpAdminGlobalRemoved', { label: saved.label }))
    },
  })
  const failure = saveToken.error ?? connect.error ?? check.error ?? remove.error
  const title = t('companionMcpAdminGlobalTitle')
  const provided = global.kind !== ''
  return (
    <div className="stack-tight" role="group" aria-label={title}>
      <h4 className="field-label">{title}</h4>
      <p className="muted small">{t('companionMcpAdminGlobalIntro')}</p>
      <p className="small">
        {t(`companionMcpAdminGlobalState_${global.state}`)}
        {provided ? ` — ${t(`companionMcpAdminGlobalKind_${global.kind}`)}` : null}
        {global.checked_at ? ` (${t('companionMcpAdminGlobalCheckedAt', { at: formatDateTime(global.checked_at, i18n.language) ?? global.checked_at })})` : null}
      </p>
      <ErrorList messages={failure ? errorMessages(t, failure) : []} />
      {!readOnly ? (
        <>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault()
              if (token.trim()) saveToken.mutate()
            }}
          >
            <label className="sr-only" htmlFor={`companion-mcp-global-token-${server.id}`}>
              {t('companionMcpAdminGlobalToken')}
            </label>
            <input
              id={`companion-mcp-global-token-${server.id}`}
              className="input mono"
              type="password"
              autoComplete="off"
              spellCheck={false}
              placeholder={t(provided ? 'companionMcpAdminGlobalTokenReplace' : 'companionMcpAdminGlobalToken')}
              value={token}
              onChange={(e) => setToken(e.target.value)}
            />
            <BusyButton
              type="submit"
              className="btn btn-sm"
              busy={saveToken.isPending}
              busyText={t('companionMcpAdminSaveBusy')}
              disabled={!token.trim()}
            >
              {t('companionMcpAdminGlobalTokenSave')}
            </BusyButton>
          </form>
          <div className="row">
            <BusyButton
              type="button"
              className="btn btn-sm"
              busy={connect.isPending}
              busyText={t('companionMcpAdminGlobalConnectBusy')}
              onClick={() => connect.mutate()}
            >
              {t('companionMcpAdminGlobalConnect')}
            </BusyButton>
            {provided ? (
              <BusyButton
                type="button"
                className="btn btn-sm"
                busy={check.isPending}
                busyText={t('companionMcpAdminGlobalCheckBusy')}
                onClick={() => check.mutate()}
              >
                {t('companionMcpAdminGlobalCheck')}
              </BusyButton>
            ) : null}
            {provided && !confirming ? (
              <button type="button" className="btn btn-sm btn-danger" onClick={() => setConfirming(true)}>
                {t('companionMcpAdminGlobalRemove')}
              </button>
            ) : null}
          </div>
          {confirming ? (
            <div className="row" role="alert">
              <span className="small">{t('companionMcpAdminGlobalRemoveConfirm')}</span>
              <BusyButton
                type="button"
                className="btn btn-sm btn-danger"
                busy={remove.isPending}
                busyText={t('companionMcpAdminGlobalRemoveBusy')}
                onClick={() => remove.mutate()}
              >
                {t('companionMcpAdminGlobalRemoveYes')}
              </BusyButton>
              <button type="button" className="btn btn-sm" onClick={() => setConfirming(false)}>
                {t('cancel')}
              </button>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  )
}
