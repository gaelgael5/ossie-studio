import type { ReactNode } from 'react'
import type { TFunction } from 'i18next'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { PublishReadiness } from '../apiClient'
import { errorMessages } from '../errors'
import type { useCommitMessage } from '../pages/useCommitMessage'
import { CredentialBlock } from './CredentialBlock'
import { ErrorList } from './ErrorList'
import { impactsQuery } from './ImpactsSection'

// Le bloc du haut de la page Publier : combien de modifications partent, ce qui bloque, mon
// jeton s'il manque, le commentaire et le bouton. Il fallait descendre de deux hauteurs
// d'écran pour trouver « Publier » et la raison qui le grisait. Chaque raison qui se règle
// sur la page mène à sa partie, par un lien qui en porte le titre ; une raison qui ne dépend
// pas de la personne n'en a pas.

// Relecture de l'avancement pendant que « Publier » attend sa réponse (ticket cae6084d).
const PROGRESS_POLL_MS = 500
const COMMENT_ROWS = 3

/** Les parties de la page où mènent les raisons. */
export const PUBLISH_ANCHORS = {
  pending: 'publication-en-attente',
  files: 'fichiers-valides',
  changes: 'mes-modifications',
  impacts: 'impacts',
  snapshots: 'cliches',
}

/** Décision de Gael (ticket 15183a72) : la publication attend les sources déclarées
 * seulement dans le brouillon d'une autre personne ; le message nomme chacune. */
export function pendingSourcesText(t: TFunction, sources: string[]): string {
  return t('publishReason_source_pending_publication', {
    count: sources.length,
    sources: sources.map((source) => t('publishPendingSourceName', { source })).join(', '),
  })
}

function reasonText(t: TFunction, reason: string, readiness: PublishReadiness | undefined): string {
  const v = readiness?.validation
  if (reason === 'source_pending_publication') return pendingSourcesText(t, readiness?.pending_sources ?? [])
  if (reason === 'validation_errors' && v)
    return t('publishReason_validation_errors', { count: v.errors, outside: v.errors_outside_draft })
  if (reason === 'validation_pending' && v)
    return v.queue.state
      ? t('publishReason_validation_running', { count: v.to_validate })
      : t('publishReason_validation_pending', { count: v.to_validate })
  if (reason === 'publication_queue') return t('publishReason_publication_queue', { count: readiness?.queue ?? 0 })
  return t(`publishReason_${reason}`)
}

function ReasonLink({ anchor, onClick, children }: { anchor: string; onClick?: () => void; children: ReactNode }) {
  return (
    <a className="publish-reason-link" href={`#${anchor}`} onClick={onClick}>
      <span aria-hidden="true">→ </span>
      {children}
    </a>
  )
}

/** Porte le titre de la partie « Impacts », avec son compte : la même lecture qu'elle. */
function ImpactsLink({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const impacts = useQuery(impactsQuery(spaceId, branchId))
  if (!impacts.data?.impacts.length) return null
  return (
    <ReasonLink anchor={PUBLISH_ANCHORS.impacts}>{t('impactsTitle', { count: impacts.data.pending })}</ReasonLink>
  )
}

/** L'étape visible pendant que « Publier » attend (ticket cae6084d, Gael : « Il faut que le
 * publish soit bloqué le temps que ça finisse ») : l'avancement du calcul des fiches, relu
 * tant que la réponse n'est pas arrivée. */
function PublishProgressNote({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const progress = useQuery({
    queryKey: ['publish-progress', spaceId, branchId],
    queryFn: () => api.publishProgress(spaceId, branchId),
    refetchInterval: PROGRESS_POLL_MS,
    gcTime: 0,
  })
  const step = progress.data?.step
  return (
    <span className="muted" role="status">
      {step === 'fiches'
        ? t('publishProgress_fiches', { done: progress.data?.done ?? 0, total: progress.data?.total ?? 0 })
        : t('publishProgressRunning')}
    </span>
  )
}

export function PublishForm({
  spaceId,
  branchId,
  count,
  readiness,
  readinessError,
  comment,
  refusal,
  publishing,
  onPublish,
  onShowErrors,
}: {
  spaceId: string
  branchId: string
  /** Le nombre de modifications de mon brouillon. */
  count: number
  /** Ce qui bloque, dit par le serveur ; absent tant qu'il n'a pas répondu. */
  readiness: PublishReadiness | undefined
  readinessError: unknown
  comment: ReturnType<typeof useCommitMessage>
  /** Le refus de la dernière demande de publication, dit à côté du bouton. */
  refusal: string[]
  publishing: boolean
  onPublish: () => void
  /** Montre les seuls fichiers en erreur ; absent tant que leur liste n'est pas lue. */
  onShowErrors?: () => void
}) {
  const { t } = useTranslation()
  const reasons = readiness?.reasons ?? []
  const loading = !readiness && !readinessError
  // Un brouillon vide n'est pas une erreur : rien à publier, dit sans l'encadré rouge des
  // blocages (Gael, 20/12/2026 : « un peu bizarre l'erreur pour dire qu'il n'y a rien à
  // livrer »). Les autres raisons ne comptent pas tant qu'il n'y a rien.
  const nothing = reasons.includes('empty_draft')
  const credentialIssue = reasons.includes('credential_missing') || reasons.includes('credential_not_valid')
  const commentMissing = !comment.text.trim()

  const link = (reason: string): ReactNode => {
    switch (reason) {
      case 'validation_errors':
        return onShowErrors ? (
          <ReasonLink anchor={PUBLISH_ANCHORS.files} onClick={onShowErrors}>
            {t('publishSeeErrors')}
          </ReasonLink>
        ) : null
      case 'conflicts':
        return <ReasonLink anchor={PUBLISH_ANCHORS.changes}>{t('publishMyChanges')}</ReasonLink>
      case 'impacts_pending':
        return <ImpactsLink spaceId={spaceId} branchId={branchId} />
      case 'snapshots_stale':
        return <ReasonLink anchor={PUBLISH_ANCHORS.snapshots}>{t('snapshotSyncTitle')}</ReasonLink>
      case 'publication_pending':
        return <ReasonLink anchor={PUBLISH_ANCHORS.pending}>{t('publishPendingTitle')}</ReasonLink>
      default:
        return null
    }
  }

  return (
    <section className="panel panel-form publish-form stack" aria-label={t('publishButton')}>
      {count > 0 ? <h2 className="section-title">{t('publishCount', { count })}</h2> : null}
      {loading ? <p className="muted">{t('loading')}</p> : null}
      <ErrorList messages={!readiness && readinessError ? errorMessages(t, readinessError) : []} />
      {nothing ? (
        <p className="muted publish-nothing" role="status">
          {t('publishNothing')}
        </p>
      ) : reasons.length > 0 ? (
        <div className="publish-blocked">
          <p className="publish-blocked-title">{t('publishBlocked')}</p>
          <ul className="list-plain stack stack-tight" aria-label={t('publishBlocked')}>
            {reasons.map((r) => (
              <li key={r} className="publish-reason">
                <span>{reasonText(t, r, readiness)}</span>
                {link(r)}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {/* Hors du formulaire : le jeton a le sien, et s'enregistre à part. */}
      {credentialIssue ? (
        <div className="publish-credential stack stack-tight">
          <p className="text-warn">{t('publishCredentialHint')}</p>
          <CredentialBlock spaceId={spaceId} compact />
        </div>
      ) : null}
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          onPublish()
        }}
      >
        <div className="field">
          <label className="field-label" htmlFor="publish-comment">
            {t('publishComment')}
          </label>
          <textarea
            id="publish-comment"
            className="textarea"
            rows={COMMENT_ROWS}
            value={comment.text}
            maxLength={comment.max}
            aria-describedby="publish-comment-hint"
            onChange={(e) => comment.change(e.target.value)}
          />
          <span id="publish-comment-hint" className="field-hint">
            {t('publishCommentHint')}
          </span>
          <ErrorList messages={comment.error ? errorMessages(t, comment.error) : []} />
        </div>
        <ErrorList messages={refusal} />
        <div className="row">
          <button
            type="submit"
            className="btn btn-primary"
            disabled={loading || reasons.length > 0 || commentMissing || publishing}
          >
            {t('publishButton')}
          </button>
          {publishing ? (
            <PublishProgressNote spaceId={spaceId} branchId={branchId} />
          ) : commentMissing && !loading && !nothing && !reasons.includes('no_publish_right') ? (
            <span className="muted">{t('publishCommentMissing')}</span>
          ) : null}
        </div>
      </form>
    </section>
  )
}
