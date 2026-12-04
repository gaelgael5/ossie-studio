import { useId, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { companionMcpApi } from '../apiClient'
import type { CompanionMcpAccessState, CompanionMcpEntry, MyCompanionMcp } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Mon accès à un MCP du catalogue (ticket e1c4c9ae) : son état, et de quoi le brancher —
// saisir un jeton (il devient un de mes secrets), ou choisir un secret que je peux
// utiliser (le mien, ou un jeton partagé par l'administrateur). Le jeton n'est jamais
// réaffiché : le serveur ne le rend pas.
//
// Le même bloc sert dans ma page de personnalisation et dans le back-office, où
// l'administrateur branche son propre accès pour lire la liste des outils. Il n'est pas
// un formulaire (il vit dans celui de la page de personnalisation) : chaque geste est un
// bouton, appliqué tout de suite.

/** La clé de cache de « mes MCP » : préfixe « compan… », que le volet ne relit pas. */
export const MY_MCP_KEY = ['companion-mcp-mine']

const TONE: Record<CompanionMcpAccessState, string> = {
  ok: 'badge badge-ok',
  open: 'badge badge-muted',
  unchecked: 'badge badge-muted',
  none: 'badge badge-warn',
  missing: 'badge badge-danger',
  refused: 'badge badge-danger',
  expired: 'badge badge-danger',
  unreachable: 'badge badge-danger',
}

/** États où le MCP ne peut pas être branché sur une session. */
export function accessInTrouble(state: CompanionMcpAccessState): boolean {
  return state !== 'ok' && state !== 'open' && state !== 'unchecked'
}

export function McpAccessBadge({ state }: { state: CompanionMcpAccessState }) {
  const { t } = useTranslation()
  return <span className={TONE[state] ?? 'badge'}>{t(`companionMcpAccessState.${state}`)}</span>
}

export function McpAccess({
  entry,
  data,
  onChanged,
}: {
  entry: CompanionMcpEntry
  data: MyCompanionMcp
  onChanged: (next: MyCompanionMcp) => void
}) {
  const { t } = useTranslation()
  const id = useId()
  const [token, setToken] = useState('')
  const [slug, setSlug] = useState('')
  const act = useMutation({
    mutationFn: (run: () => Promise<MyCompanionMcp>) => run(),
    onSuccess: (next) => {
      setToken('')
      setSlug('')
      onChanged(next)
    },
  })
  const { access } = entry
  const secrets = data.secrets ?? []
  const others = secrets.filter((s) => s.slug !== access.secret?.slug)
  const sendToken = () => {
    if (token.trim()) act.mutate(() => companionMcpApi.enterToken(entry.id, token))
  }
  return (
    <div className="stack-tight" role="group" aria-label={t('companionMcpAccessTitle', { label: entry.label })}>
      <p>
        <span className="field-label">{t('companionMcpAccess')}</span> <McpAccessBadge state={access.state} />
      </p>
      <p className="muted small">{t(`companionMcpAccessHint.${access.state}`)}</p>
      {access.secret ? (
        <p className="small">
          {t(access.secret.mine ? 'companionMcpAccessMine' : 'companionMcpAccessShared', { label: access.secret.label })}
        </p>
      ) : null}
      <ErrorList messages={act.error ? errorMessages(t, act.error) : []} />
      {access.secret || entry.open ? (
        <div className="row">
          <BusyButton
            type="button"
            className="btn btn-sm"
            busy={act.isPending}
            busyText={t('companionMcpBusy')}
            onClick={() => act.mutate(() => companionMcpApi.checkAccess(entry.id))}
          >
            {t('companionMcpAccessCheck')}
          </BusyButton>
          {access.secret ? (
            <button
              type="button"
              className="btn btn-sm"
              disabled={act.isPending}
              onClick={() => act.mutate(() => companionMcpApi.removeAccess(entry.id))}
            >
              {t('companionMcpAccessRemove')}
            </button>
          ) : null}
        </div>
      ) : null}
      {entry.open && !access.secret ? null : (
        <>
          <div className="field">
            <label className="field-label" htmlFor={`${id}-token`}>
              {t(access.secret ? 'companionMcpTokenReplace' : 'companionMcpToken')}
            </label>
            <div className="field-inline">
              <input
                id={`${id}-token`}
                className="input"
                type="password"
                autoComplete="off"
                maxLength={data.limits?.token}
                value={token}
                onChange={(e) => setToken(e.target.value)}
                onKeyDown={(e) => {
                  // Entrée enregistre le jeton, sans envoyer le formulaire de la page.
                  if (e.key !== 'Enter') return
                  e.preventDefault()
                  sendToken()
                }}
              />
              <button type="button" className="btn btn-sm" disabled={!token.trim() || act.isPending} onClick={sendToken}>
                {t('companionMcpTokenSave')}
              </button>
            </div>
            <span className="field-hint">{t('companionMcpTokenHint')}</span>
          </div>
          {others.length > 0 ? (
            <div className="field">
              <label className="field-label" htmlFor={`${id}-secret`}>
                {t('companionMcpSecret')}
              </label>
              <div className="field-inline">
                <select id={`${id}-secret`} className="select" value={slug} onChange={(e) => setSlug(e.target.value)}>
                  <option value="">{t('companionMcpSecretNone')}</option>
                  {others.map((s) => (
                    <option key={s.slug} value={s.slug}>
                      {t(s.mine ? 'companionMcpSecretMine' : 'companionMcpSecretShared', { label: s.label })}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={!slug || act.isPending}
                  onClick={() => act.mutate(() => companionMcpApi.chooseAccess(entry.id, slug))}
                >
                  {t('companionMcpSecretUse')}
                </button>
              </div>
            </div>
          ) : null}
        </>
      )}
    </div>
  )
}
