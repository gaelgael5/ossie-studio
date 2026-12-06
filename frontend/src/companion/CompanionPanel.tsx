import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import type { CompanionMessage } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { SafeMarkdown } from '../components/SafeMarkdown'
import { type LiveReply, replyText, useCompanion } from './CompanionProvider'
import { WriteConfirmation } from './WriteConfirmation'

// Contenu du volet (ticket 39c6c26c) : la conversation stockée, la réponse en cours
// rendue en Markdown au fil de l'eau, les appels d'outils en forme compacte, la
// saisie, et « Nouvelle conversation » (avec confirmation).

export function CompanionPanel() {
  const { t } = useTranslation()
  const companion = useCompanion()
  const [confirmReset, setConfirmReset] = useState(false)
  if (!companion?.companion) return null
  const { label, linked } = companion.companion
  return (
    <div className="companion-panel">
      <header className="companion-head">
        <h2 className="companion-title">{label}</h2>
        {linked ? (
          <button
            type="button"
            className="btn btn-sm"
            disabled={companion.sending || (companion.messages.length === 0 && !companion.live)}
            onClick={() => setConfirmReset(true)}
          >
            {t('companionNewConversation')}
          </button>
        ) : null}
        <button
          type="button"
          className="btn btn-sm"
          aria-label={t('companionClose')}
          title={t('companionClose')}
          onClick={() => companion.setOpen(false)}
        >
          ×
        </button>
      </header>
      {confirmReset ? (
        <div className="companion-confirm" role="alertdialog" aria-label={t('companionNewConversation')}>
          <p>{t('companionResetConfirmText')}</p>
          <div className="row">
            <BusyButton
              type="button"
              className="btn btn-danger"
              busy={companion.resetting}
              busyText={t('companionResetBusy')}
              onClick={async () => {
                await companion.reset()
                setConfirmReset(false)
              }}
            >
              {t('companionResetConfirm')}
            </BusyButton>
            <button type="button" className="btn" onClick={() => setConfirmReset(false)}>
              {t('cancel')}
            </button>
          </div>
        </div>
      ) : null}
      {linked ? <Conversation /> : <LinkInvitation label={label} />}
    </div>
  )
}

function LinkInvitation({ label }: { label: string }) {
  const { t } = useTranslation()
  return (
    <div className="companion-empty">
      <p>{t('companionNotLinked', { label })}</p>
      <Link to="/agent-connections" className="btn btn-primary">
        {t('companionLinkAccount')}
      </Link>
    </div>
  )
}

function Conversation() {
  const { t } = useTranslation()
  const companion = useCompanion()
  const [draft, setDraft] = useState('')
  const end = useRef<HTMLDivElement>(null)
  const live = companion?.live ?? null
  const liveLength = live ? replyText(live).length + live.tools.length : 0
  const count = companion?.messages.length ?? 0
  // Suivre la réponse qui s'écrit, et le dernier message à l'ouverture. Corps entre
  // accolades : les navigateurs récents font rendre une promesse à scrollIntoView, que
  // React prendrait pour la fonction de nettoyage et appellerait (« u is not a function »).
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: 'end' })
  }, [liveLength, count])
  if (!companion?.companion) return null
  const max = companion.companion.max_chars
  const tooLong = draft.length > max
  const canSend = draft.trim().length > 0 && !tooLong && !companion.sending
  const submit = (e?: FormEvent) => {
    e?.preventDefault()
    if (!canSend) return
    companion.send(draft)
    setDraft('')
  }
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Entrée envoie, Maj+Entrée va à la ligne (comme dans une messagerie).
    if (e.key === 'Enter' && !e.shiftKey) submit(e)
  }
  return (
    <>
      <div className="companion-messages" aria-live="polite">
        {companion.loading ? <p className="muted small">{t('loading')}</p> : null}
        {!companion.loading && count === 0 && !live ? (
          <p className="muted small companion-empty">{t('companionEmpty')}</p>
        ) : null}
        {companion.messages.map((m) => (
          <StoredBubble key={m.id} message={m} />
        ))}
        {live ? <LiveBubbles live={live} /> : null}
        <div ref={end} />
      </div>
      <ErrorList messages={companion.sendError ? errorMessages(t, companion.sendError) : []} />
      <form className="companion-input" onSubmit={submit}>
        <textarea
          className="textarea"
          aria-label={t('companionInput')}
          placeholder={t('companionInputPlaceholder')}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
          rows={3}
        />
        <div className="row companion-input-row">
          <span className={`small ${tooLong ? 'text-danger' : 'muted'}`}>
            {tooLong ? t('companionTooLong', { max }) : t('companionCount', { count: draft.length, max })}
          </span>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={companion.sending}
            busyText={t('companionSending')}
            disabled={!canSend}
          >
            {t('companionSend')}
          </BusyButton>
        </div>
      </form>
    </>
  )
}

function Tools({ tools }: { tools: { tool: string; success?: boolean }[] }) {
  const { t } = useTranslation()
  if (tools.length === 0) return null
  return (
    <ul className="companion-tools">
      {tools.map((tool, i) => {
        const state = tool.success === undefined ? 'running' : tool.success ? 'ok' : 'refused'
        return (
          <li key={`${tool.tool}-${i}`} className={`companion-tool companion-tool-${state}`}>
            <code>{tool.tool}</code> {t(`companionTool_${state}`)}
          </li>
        )
      })}
    </ul>
  )
}

function StoredBubble({ message }: { message: CompanionMessage }) {
  const { t } = useTranslation()
  if (message.role === 'user') return <div className="companion-bubble companion-user">{message.content}</div>
  return (
    <div className="companion-bubble companion-assistant">
      <Tools tools={message.tools} />
      {message.content ? <SafeMarkdown markdown={message.content} /> : null}
      {message.error ? <p className="text-danger small">{t(`errors.${message.error}`)}</p> : null}
    </div>
  )
}

function LiveBubbles({ live }: { live: LiveReply }) {
  const { t } = useTranslation()
  const text = replyText(live)
  return (
    <>
      <div className="companion-bubble companion-user">{live.prompt}</div>
      <div className="companion-bubble companion-assistant">
        <Tools tools={live.tools} />
        {live.confirmations.map((request) => (
          <WriteConfirmation key={request.id} request={request} />
        ))}
        {text ? <SafeMarkdown markdown={text} /> : <span className="spinner" aria-label={t('companionThinking')} />}
        {live.error ? <p className="text-danger small">{t(`errors.${live.error}`)}</p> : null}
      </div>
    </>
  )
}
