import { Fragment, type ReactNode, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { CompanionAttachmentInfo, CompanionMessage } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CopyButton, EditIcon, RetryIcon } from '../components/CopyButton'
import { ErrorList } from '../components/ErrorList'
import { SafeMarkdown } from '../components/SafeMarkdown'
import { formatSize } from '../components/formatSize'
import { CompanionComposer } from './CompanionComposer'
import { CompanionEngineSelect } from './CompanionEngineSelect'
import { CompanionEngineRuleNotes, CompanionRuleBlocked, ruleBlocked } from './CompanionEngineRuleNotes'
import { RobotBubble } from './CompanionToggle'
import {
  type LiveReply,
  type LiveTurn,
  replyText,
  sentMessages,
  useCompanion,
} from './CompanionProvider'
import { McpGlobalNotice } from './McpGlobalNotice'
import { WriteConfirmation } from './WriteConfirmation'

// Contenu du volet (ticket 39c6c26c) : la conversation stockée, la réponse en cours
// rendue en Markdown au fil de l'eau, les appels d'outils en forme compacte, la
// saisie, et « Nouvelle conversation » (avec confirmation). Rendu de messagerie depuis
// le 07/12/2026 (Gael : « rends-le un peu plus convivial ») : avatar du compagnon,
// heure des messages, copie d'une réponse, accueil avec questions pour démarrer, et
// fichiers joints (CompanionComposer).

export function CompanionPanel() {
  const { t } = useTranslation()
  const companion = useCompanion()
  // Demandé dans un espace, le bandeau ne vaut que pour lui (ticket b8198b6f) : passer dans
  // un autre ne doit pas faire effacer une autre conversation que celle qu'on lisait.
  const [resetAsked, setResetAsked] = useState<{ space: string | null | undefined } | null>(null)
  // Échec de la remise à zéro (ticket 81da3cb6) : dit dans le bandeau, qui reste ouvert
  // pour réessayer ou annuler, au lieu d'une promesse rejetée sans gestionnaire.
  const [resetError, setResetError] = useState<unknown>(null)
  if (!companion?.companion) return null
  const { label, linked, connection_engine: connectionEngine } = companion.companion
  const confirmReset = resetAsked !== null && resetAsked.space === companion.spaceId
  const closeReset = () => {
    setResetAsked(null)
    setResetError(null)
  }
  const { elsewhere, sending } = companion
  const status = elsewhere
    ? 'companionStatusElsewhere'
    : sending
      ? 'companionStatusBusy'
      : linked
        ? 'companionStatusReady'
        : 'companionStatusNotLinked'
  return (
    <div className="companion-panel">
      <header className="companion-head">
        <span className="companion-avatar companion-avatar-head" aria-hidden="true">
          <RobotBubble className="companion-avatar-robot" />
        </span>
        <div className="companion-title-block">
          <h2 className="companion-title">{label}</h2>
          <span className={`companion-status${sending || elsewhere ? ' companion-status-busy' : ''}`}>{t(status)}</span>
        </div>
        {linked ? (
          <button
            type="button"
            className="btn btn-sm"
            disabled={companion.sending || (companion.messages.length === 0 && companion.turns.length === 0)}
            onClick={() => {
              setResetError(null)
              setResetAsked({ space: companion.spaceId })
            }}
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
          <p>{t(companion.spaceId ? 'companionResetConfirmSpaceText' : 'companionResetConfirmText')}</p>
          {/* Ticket 81da3cb6 : comme le bouton d'en-tête, la confirmation attend la fin d'un
              tour (envoi, « Renvoyer », reprise à l'ouverture) — vider en plein tour
              interrompt la réponse. La saisie, elle, reste libre. */}
          {companion.sending ? <p className="muted small">{t('companionResetWaitTurn')}</p> : null}
          <ErrorList messages={resetError ? errorMessages(t, resetError) : []} />
          <div className="row">
            <BusyButton
              type="button"
              className="btn btn-danger"
              busy={companion.resetting}
              busyText={t('companionResetBusy')}
              disabled={companion.sending}
              onClick={async () => {
                setResetError(null)
                try {
                  await companion.reset()
                  setResetAsked(null)
                } catch (error) {
                  setResetError(error)
                }
              }}
            >
              {t('companionResetConfirm')}
            </BusyButton>
            <button
              type="button"
              className="btn"
              onClick={closeReset}
            >
              {t('cancel')}
            </button>
          </div>
        </div>
      ) : null}
      <CompanionEngineSelect />
      {/* Effets des règles de choix de l'administrateur (ticket ecde63ad). */}
      <CompanionEngineRuleNotes />
      {/* Accès global d'un MCP indisponible (ticket 21ea221f) : dit, sans bloquer. */}
      {linked ? <McpGlobalNotice busy={companion.busy} /> : null}
      <PanelBody linked={linked} connectionEngine={Boolean(connectionEngine)} label={label} />
    </div>
  )
}

/** Le corps du volet. Moteur sur connexion (Claude, ticket 9ab86ed6) : aucun compte à
 * relier ; sans connexion ouverte à la personne, le volet le dit ; sans choix utilisable
 * (rien de choisi, connexion supprimée, modèle retiré), il demande de choisir. */
function PanelBody({ linked, connectionEngine, label }: { linked: boolean; connectionEngine: boolean; label: string }) {
  const { t } = useTranslation()
  const companion = useCompanion()
  // Règle de choix qui ne laisse rien à utiliser (ticket ecde63ad) : dit avant tout le reste,
  // sinon le volet inviterait à relier un compte ou dirait « aucune connexion ouverte ».
  const blocked = ruleBlocked(companion?.engine)
  if (blocked) return <CompanionRuleBlocked kind={blocked} />
  if (!linked) {
    if (connectionEngine) return <p className="companion-empty muted">{t('companionNoConnection')}</p>
    return <LinkInvitation label={label} />
  }
  if (companion?.needsChoice) return <p className="companion-empty muted">{t('companionChooseEngine')}</p>
  return <Conversation />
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
  const thread = useRef<HTMLDivElement>(null)
  // Pas en bas du fil : une pastille ramène en bas (Gael, 13/12/2026 : « quand on n'est pas en
  // bas de la conversation, je voudrais qu'une pastille apparaisse dans le code couleur
  // d'Ossie »). Marge de quelques pixels : un arrondi de défilement n'est pas « remonté ».
  const [away, setAway] = useState(false)
  const measure = () => {
    const box = thread.current
    if (box) setAway(box.scrollHeight - box.scrollTop - box.clientHeight > AWAY_MARGIN)
  }
  const turns = companion?.turns ?? []
  const count = companion?.messages.length ?? 0
  const spaceId = companion?.spaceId
  // Ce qui doit faire descendre le fil : le message envoyé lui-même (Gael, 07/12/2026 : au
  // moment de l'envoi, il restait caché jusqu'à la réponse — la réponse vide ne changeait
  // pas la longueur suivie), un message mis en attente puis parti (ticket b44dd67c), la
  // réponse qui s'écrit, ses outils, ses demandes de confirmation, et le dernier message à
  // l'ouverture ou au changement d'espace.
  const follow =
    turns
      .map(
        (turn) =>
          `${turn.key}:${turn.phase}:${turn.prompt.length}:${replyText(turn).length}:${turn.tools.length}:${turn.confirmations.length}`,
      )
      .join('|') || 'idle'
  // Corps entre accolades : les navigateurs récents font rendre une promesse à
  // scrollIntoView, que React prendrait pour la fonction de nettoyage et appellerait
  // (« u is not a function »).
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: 'end' })
    measure()
  }, [follow, count, spaceId])
  if (!companion?.companion) return null
  const messages = companion.messages
  const waiting = turns.map(companion.isWaiting)
  // Où est rangé le message de chaque tour en cours (-1 : pas encore, ou en attente).
  const echoes = turns.map((turn, index) => (waiting[index] ? -1 : storedEcho(messages, turn)))
  // Une réponse suit toujours sa question (troisième tour du ticket b44dd67c) : la réponse
  // en cours s'affiche juste après son message rangé ; ce qui a été rangé après lui (un
  // refus « file pleine » pendant le tour) vient ensuite, comme dans le fil enregistré.
  const cut = echoes.find((at) => at >= 0) ?? -1
  const before = cut >= 0 ? messages.slice(0, cut + 1) : messages
  const after = cut >= 0 ? messages.slice(cut + 1) : []
  const stored = (list: CompanionMessage[]) =>
    list.map((m) => <StoredBubble key={m.id} message={m} onEdit={setDraft} />)
  return (
    <>
      <div className="companion-thread">
      <div className="companion-messages" aria-live="polite" ref={thread} onScroll={measure}>
        {companion.loading ? <p className="muted small">{t('loading')}</p> : null}
        {!companion.loading && count === 0 && turns.length === 0 ? <Welcome onPick={setDraft} /> : null}
        {stored(before)}
        {/* Les messages en route, dans l'ordre d'envoi (ticket b44dd67c) : celui dont le
            tour tourne avec sa réponse, puis ceux qui attendent le leur. */}
        {turns.map((turn, index) =>
          waiting[index] ? (
            <QueuedBubble key={turn.key} turn={turn} />
          ) : (
            <Fragment key={turn.key}>
              <LiveBubbles live={turn} echoed={echoes[index]! >= 0} />
              {echoes[index] === cut && cut >= 0 ? stored(after) : null}
            </Fragment>
          ),
        )}
        <div ref={end} />
      </div>
      {away ? (
        <button
          type="button"
          className="companion-to-bottom"
          aria-label={t('companionToBottom')}
          title={t('companionToBottom')}
          onClick={() => end.current?.scrollIntoView?.({ block: 'end', behavior: 'smooth' })}
        >
          <svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
            <path d="M10 4v12M4.5 10.5 10 16l5.5-5.5" />
          </svg>
        </button>
      ) : null}
      </div>
      <ElsewhereNote />
      <ErrorList messages={companion.sendError ? errorMessages(t, companion.sendError) : []} />
      <CompanionComposer draft={draft} setDraft={setDraft} />
    </>
  )
}

/** Le compagnon répond dans un autre espace (ticket b8198b6f) : dit au-dessus de la saisie,
 * pour qu'un message qui attend ici ne passe pas pour une panne. Une modification qui y
 * attend l'accord de la personne le bloque : c'est elle qu'il faut aller voir. */
function ElsewhereNote() {
  const { t } = useTranslation()
  const elsewhere = useCompanion()?.elsewhere
  if (!elsewhere) return null
  const { space, awaiting } = elsewhere
  const text = awaiting ? 'companionElsewhereAwaiting' : 'companionElsewhere'
  return (
    <p className={`${awaiting ? 'warn-note' : 'info-note'} small companion-elsewhere`} role="status">
      {space === null ? t(text) : t(`${text}Named`, { space })}
    </p>
  )
}

/** Conversation vide : un accueil et quelques questions pour démarrer, qui remplissent
 * la saisie sans l'envoyer (la personne peut la compléter). */
/** Au-delà de cette distance au bas du fil (pixels), la pastille « aller en bas » paraît. */
const AWAY_MARGIN = 24

const SUGGESTIONS = ['companionSuggestScreen', 'companionSuggestDraft', 'companionSuggestFile'] as const

function Welcome({ onPick }: { onPick: (text: string) => void }) {
  const { t } = useTranslation()
  return (
    <div className="companion-welcome">
      <span className="companion-welcome-icon">
        <RobotBubble className="companion-welcome-robot" />
      </span>
      <p className="companion-welcome-title">{t('companionWelcome')}</p>
      <p className="muted small">{t('companionEmpty')}</p>
      <div className="companion-suggestions">
        {SUGGESTIONS.map((key) => (
          <button key={key} type="button" className="companion-suggestion" onClick={() => onPick(t(key))}>
            {t(key)}
          </button>
        ))}
      </div>
    </div>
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

function Files({ files }: { files?: CompanionAttachmentInfo[] }) {
  const { t } = useTranslation()
  if (!files || files.length === 0) return null
  return (
    <ul className="companion-files companion-files-sent" aria-label={t('companionAttachedFiles')}>
      {files.map((f) => (
        <li key={f.name} className="companion-file">
          <span className="companion-file-name">{f.name}</span>
          <span className="companion-file-size">{formatSize(f.size)}</span>
        </li>
      ))}
    </ul>
  )
}

function time(iso?: string): string {
  if (!iso) return ''
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

function fullDate(iso?: string): string {
  if (!iso) return ''
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
}

function Time({ at }: { at?: string }) {
  if (!at) return null
  return (
    <time className="companion-time" dateTime={at} title={fullDate(at)}>
      {time(at)}
    </time>
  )
}

// Actions d'un message au survol (Gael, 08/12/2026 : « sur les dialogues de l'agent j'ai
// la possibilité de copier le message, pas sur les miens ni de repousser le message ») :
// copier pour tous ; pour ceux de la personne, aussi « modifier » (le texte revient dans
// la saisie, à compléter) et « renvoyer » (tel quel). Les fichiers joints ne repartent
// pas : seul leur nom est gardé avec la conversation, pas leur contenu.
function UserBubble({
  text,
  files,
  at,
  onEdit,
  queued = false,
}: {
  text: string
  files?: CompanionAttachmentInfo[]
  at?: string
  onEdit?: (text: string) => void
  /** Message qui attend son tour (ticket b44dd67c) : dessiné à part, et dit. */
  queued?: boolean
}) {
  const { t } = useTranslation()
  const companion = useCompanion()
  const stored = onEdit !== undefined
  return (
    <div className="companion-row companion-row-user">
      <div className={`companion-bubble companion-user${queued ? ' companion-user-queued' : ''}`}>
        <Files files={files} />
        {text ? <div className="companion-user-text">{text}</div> : null}
      </div>
      {queued ? (
        <div className="companion-meta">
          <span className="companion-queued small" role="status">
            {t('companionQueued')}
          </span>
        </div>
      ) : null}
      {at || (stored && text) ? (
        <div className="companion-meta">
          <Time at={at} />
          {stored && text ? (
            <>
              <button
                type="button"
                className="icon-action"
                aria-label={t('companionEditMessage')}
                title={t('companionEditMessage')}
                onClick={() => onEdit(text)}
              >
                <EditIcon />
              </button>
              <button
                type="button"
                className="icon-action"
                aria-label={t('companionResendMessage')}
                title={t('companionResendMessage')}
                // Renvoyer pendant une réponse met le message en attente (ticket b44dd67c).
                disabled={!companion}
                onClick={() => void companion?.send(text)}
              >
                <RetryIcon />
              </button>
              <CopyButton text={text} icon />
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

function AssistantRow({ children, copy, at }: { children: ReactNode; copy?: string; at?: string }) {
  return (
    <div className="companion-row companion-row-assistant">
      <span className="companion-avatar" aria-hidden="true">
        <RobotBubble className="companion-avatar-robot" />
      </span>
      <div className="companion-row-body">
        <div className="companion-bubble companion-assistant">{children}</div>
        {copy || at ? (
          <div className="companion-meta">
            <Time at={at} />
            {copy ? <CopyButton text={copy} icon /> : null}
          </div>
        ) : null}
      </div>
    </div>
  )
}

function StoredBubble({ message, onEdit }: { message: CompanionMessage; onEdit: (text: string) => void }) {
  const { t } = useTranslation()
  if (message.role === 'user') {
    return <UserBubble text={message.content} files={message.attachments} at={message.created_at} onEdit={onEdit} />
  }
  return (
    <AssistantRow copy={message.content || undefined} at={message.created_at}>
      <Tools tools={message.tools} />
      {message.content ? <SafeMarkdown markdown={message.content} appLinks /> : null}
      {message.error ? <p className="text-danger small">{t(`errors.${message.error}`)}</p> : null}
    </AssistantRow>
  )
}

/** Le message du tour en cours est-il déjà dans la conversation stockée (ticket 84a2fc7b) ?
 * Rend sa place, ou -1.
 * Le serveur le range dès le tour accepté, la réponse seulement à la fin : relue pendant le
 * tour (page rouverte, retour sur l'onglet), la conversation finit par lui. Le texte seul
 * ne suffit pas (« ok » deux fois, ou un tour précédent resté sans réponse) : pour un envoi
 * d'ici, il faut aussi un message stocké de plus qu'à l'envoi. Avec la file d'attente
 * (ticket b44dd67c), cela reste vrai : le message suivant n'est rangé qu'au début de son
 * tour, donc après la réponse de celui-ci. Seuls comptent les messages envoyés au moteur :
 * un message refusé pendant le tour (file pleine) est rangé avec son erreur après celui du
 * tour, sans qu'il ait sa réponse (second tour du ticket b44dd67c). */
function storedEcho(messages: CompanionMessage[], live: LiveReply): number {
  const sent = sentMessages(messages)
  const last = sent[sent.length - 1]
  if (!last || last.role !== 'user' || last.content !== live.prompt) return -1
  if (live.storedBefore !== undefined && sent.length <= live.storedBefore) return -1
  return messages.indexOf(last)
}

/** Un message envoyé pendant que le compagnon répond (ticket b44dd67c) : il attend la fin
 * du tour en cours, et n'est jamais montré comme envoyé au compagnon. */
function QueuedBubble({ turn }: { turn: LiveTurn }) {
  return <UserBubble text={turn.prompt} files={turn.attachments} queued />
}

function LiveBubbles({ live, echoed }: { live: LiveReply; echoed: boolean }) {
  const { t } = useTranslation()
  const text = replyText(live)
  return (
    <>
      {echoed ? null : <UserBubble text={live.prompt} files={live.attachments} />}
      <AssistantRow>
        <Tools tools={live.tools} />
        {live.confirmations.map((request) => (
          <WriteConfirmation key={request.id} request={request} />
        ))}
        {text ? (
          <SafeMarkdown markdown={text} appLinks />
        ) : (
          <span className="companion-typing" role="status" aria-label={t('companionThinking')}>
            <span />
            <span />
            <span />
          </span>
        )}
        {live.error ? <p className="text-danger small">{t(`errors.${live.error}`)}</p> : null}
      </AssistantRow>
    </>
  )
}
