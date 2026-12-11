import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { PublicationQueueState, QueueItem, ReviewFile, ReviewState } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { lineDiff } from '../lineDiff'
import { ErrorList } from './ErrorList'
import { documentPath } from './PublicationValidation'

// La file des publications en attente et le traitement de la première (ticket
// 64a91c1c). La file est visible par tous, dans l'ordre d'arrivée ; seule la première
// se traite, par qui a le droit de fusion et a mis ses modifications de côté. Traiter
// charge la branche dans la vue du relecteur : « base + branche ». La règle d'or est la
// validation de cette vue (affichée plus haut sur la page) ; « Éditer » ouvre l'éditeur
// du type de document ; les corrections s'enregistrent sur la branche ; « Accepter et
// fusionner » passe par la forge ; « Refuser » rend le contenu à l'auteur.

/** Refus d'une action du traitement. « Accepter et fusionner » s'arrête quand le brouillon
 * de traitement a changé entre la vérification de la règle d'or et la lecture des
 * corrections (`publish_not_ready`, raison `draft_changed`, ticket 74096333) : l'écran le
 * dit par un message dédié (décision de Gael du 11/12/2026), comme « Publier ». */
function reviewErrorMessages(t: TFunction, err: unknown): string[] {
  if (err instanceof ApiRequestError && err.body.error === 'publish_not_ready') {
    const reasons = err.body.error_args?.reasons
    if (Array.isArray(reasons) && reasons.includes('draft_changed')) return [t('reviewDraftChanged')]
  }
  return errorMessages(t, err)
}

// Le bail du traitement est renouvelé tant que la page est ouverte.
const HEARTBEAT_MS = 60_000

function since(date: string, language: string): string {
  return new Date(date).toLocaleString(language)
}

function Nature({ item }: { item: QueueItem }) {
  const { t } = useTranslation()
  if (item.outcome === 'pr' && item.pr_url)
    return (
      <a href={item.pr_url} target="_blank" rel="noreferrer">
        {t('queuePr', { number: item.pr_id ?? '' })}
      </a>
    )
  return <span>{t('queueReady')}</span>
}

function QueueRow({
  item,
  first,
  onProcess,
  busy,
}: {
  item: QueueItem
  first: QueueItem
  onProcess: () => void
  busy: boolean
}) {
  const { t, i18n } = useTranslation()
  return (
    <li className="panel stack stack-tight" aria-label={item.comment || item.branch}>
      <div className="row">
        <strong>
          {item.position}. {item.comment || item.branch}
        </strong>
        <span className="muted small">
          {t('queueMeta', {
            author: item.author,
            branch: item.branch,
            date: since(item.created_at, i18n.language),
            count: item.files,
          })}
        </span>
      </div>
      <div className="row small">
        <Nature item={item} />
        {item.reviewer ? <span className="muted">{t('queueInReview', { name: item.reviewer })}</span> : null}
        {item.position > 1 ? <span className="muted">{t('queueAfter', { position: first.position })}</span> : null}
        {item.position === 1 ? (
          <button type="button" className="btn" disabled={!item.processable || busy} onClick={onProcess}>
            {t('queueProcess')}
          </button>
        ) : null}
      </div>
    </li>
  )
}

function DiffView({ spaceId, branchId, path }: { spaceId: string; branchId: string; path: string }) {
  const { t } = useTranslation()
  const diff = useQuery({
    queryKey: ['review-diff', spaceId, branchId, path],
    queryFn: () => api.reviewDiff(spaceId, branchId, path),
  })
  if (!diff.data) return <div className="muted small">{t('loading')}</div>
  const rows = lineDiff(diff.data.base, diff.data.mine)
  return (
    <pre className="review-diff" aria-label={t('reviewDiffOf', { path })}>
      {rows.map((row, i) => (
        <div key={i} className={`review-diff-${row.kind}`}>
          {row.kind === 'add' ? '+ ' : row.kind === 'del' ? '- ' : '  '}
          {row.text}
        </div>
      ))}
    </pre>
  )
}

function ReviewFileRow({ spaceId, branchId, file }: { spaceId: string; branchId: string; file: ReviewFile }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const to = documentPath(file.document_type, file.identity)
  return (
    <>
      <tr>
        <td className="mono">{file.path}</td>
        <td>{file.document_type ?? '—'}</td>
        <td>
          {t(`draftState_${file.state}`)}
          {file.corrected ? <em> · {t('reviewCorrected')}</em> : null}
        </td>
        <td>
          <div className="row">
            <button type="button" className="btn btn-sm" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
              {t('reviewSee')}
            </button>
            {to ? (
              <Link className="btn btn-sm" to={to}>
                {t('reviewEdit')}
              </Link>
            ) : null}
          </div>
        </td>
      </tr>
      {open ? (
        <tr>
          <td colSpan={4}>
            <DiffView spaceId={spaceId} branchId={branchId} path={file.path} />
          </td>
        </tr>
      ) : null}
    </>
  )
}

function ReviewPanel({
  spaceId,
  branchId,
  base,
  review,
  onDone,
}: {
  spaceId: string
  branchId: string
  base: string
  review: ReviewState
  onDone: (notes: string[]) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [messages, setMessages] = useState<string[]>([])
  const [refusing, setRefusing] = useState(false)
  const [comment, setComment] = useState('')
  const publication = review.publication
  useEffect(() => {
    const timer = window.setInterval(() => {
      api.reviewHeartbeat(spaceId, branchId).catch(() => undefined)
    }, HEARTBEAT_MS)
    return () => window.clearInterval(timer)
  }, [spaceId, branchId])
  const action = useMutation({
    mutationFn: async (kind: 'commit' | 'accept' | 'refuse' | 'release') => {
      if (kind === 'commit') {
        const res = await api.commitReview(spaceId, branchId)
        return [t('reviewCommitted', { count: res.corrected })]
      }
      if (kind === 'accept') {
        await api.acceptReview(spaceId, branchId)
        return [t('reviewAccepted', { base })]
      }
      if (kind === 'refuse') {
        await api.refuseReview(spaceId, branchId, comment.trim())
        return [t('reviewRefused')]
      }
      await api.releaseReview(spaceId, branchId)
      return [t('reviewReleased')]
    },
    onSuccess: async (notes) => {
      setMessages([])
      setRefusing(false)
      onDone(notes)
      await queryClient.invalidateQueries()
    },
    onError: async (err) => {
      setMessages(reviewErrorMessages(t, err))
      await queryClient.invalidateQueries({ queryKey: ['publication-queue', spaceId, branchId] })
    },
  })
  return (
    <section className="panel stack" aria-label={t('reviewTitle')}>
      <h2 className="section-title">{t('reviewTitle')}</h2>
      <ErrorList messages={messages} />
      <div className="stack stack-tight">
        <strong>{publication.comment || publication.branch}</strong>
        <span className="muted small">
          {t('reviewHeader', { author: publication.author, branch: publication.branch, base })}
        </span>
      </div>
      <div className={review.golden.ok ? 'banner' : 'publish-blocked'} role="status">
        {review.golden.ok ? (
          t('reviewGoldenOk')
        ) : (
          <ul className="list-plain stack stack-tight" aria-label={t('reviewGoldenBlocked')}>
            {review.golden.reasons.map((r) => (
              <li key={r}>{t(`reviewGolden_${r}`)}</li>
            ))}
          </ul>
        )}
      </div>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>{t('reviewColPath')}</th>
              <th>{t('reviewColType')}</th>
              <th>{t('reviewColChange')}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {review.files.map((file) => (
              <ReviewFileRow key={file.path} spaceId={spaceId} branchId={branchId} file={file} />
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">{t('reviewEditHint')}</p>
      <div className="row">
        <button
          type="button"
          className="btn"
          disabled={!review.corrections || action.isPending}
          onClick={() => action.mutate('commit')}
        >
          {t('reviewCommit', { count: review.corrections })}
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={!review.golden.ok || action.isPending}
          onClick={() => action.mutate('accept')}
        >
          {t('reviewAccept', { base })}
        </button>
        <button type="button" className="btn" disabled={action.isPending} onClick={() => setRefusing((v) => !v)}>
          {t('reviewRefuse')}
        </button>
        <button
          type="button"
          className="btn"
          disabled={action.isPending}
          onClick={() => {
            if (!review.corrections || window.confirm(t('reviewReleaseConfirm'))) action.mutate('release')
          }}
        >
          {t('reviewRelease')}
        </button>
      </div>
      {refusing ? (
        <form
          className="stack stack-tight"
          onSubmit={(e) => {
            e.preventDefault()
            action.mutate('refuse')
          }}
        >
          <label className="field-label" htmlFor="review-refuse-comment">
            {t('reviewRefuseComment')}
          </label>
          <textarea
            id="review-refuse-comment"
            className="textarea"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />
          <div>
            <button type="submit" className="btn btn-danger" disabled={action.isPending}>
              {t('reviewRefuseConfirm')}
            </button>
          </div>
        </form>
      ) : null}
    </section>
  )
}

/** « Publications en attente sur <base> » et, pendant un traitement, son panneau. */
export function PublicationQueue({
  spaceId,
  branchId,
  onNotes,
}: {
  spaceId: string
  branchId: string
  onNotes: (notes: string[]) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [messages, setMessages] = useState<string[]>([])
  const queue = useQuery({
    queryKey: ['publication-queue', spaceId, branchId],
    queryFn: () => api.publicationQueue(spaceId, branchId),
  })
  const start = useMutation({
    mutationFn: (publicationId: string) => api.startReview(spaceId, branchId, publicationId),
    onSuccess: async (state: PublicationQueueState) => {
      setMessages([])
      queryClient.setQueryData(['publication-queue', spaceId, branchId], state)
      await queryClient.invalidateQueries()
    },
    onError: (err) => setMessages(errorMessages(t, err)),
  })
  const data = queue.data
  if (!data || (data.items.length === 0 && !data.review)) return null
  const first = data.items[0]
  const blocked = data.review ? [] : data.review_blocked
  return (
    <div className={data.review ? 'publish-review-layout' : undefined}>
      <section className="stack stack-tight" aria-label={t('queueTitle', { base: data.base })}>
        <h2 className="section-title">{t('queueTitle', { base: data.base })}</h2>
        <ErrorList messages={messages} />
        <ol className="list-plain stack stack-tight">
          {data.items.map((item) => (
            <QueueRow
              key={item.id}
              item={item}
              first={first}
              busy={start.isPending}
              onProcess={() => start.mutate(item.id)}
            />
          ))}
        </ol>
        {blocked.length > 0 ? (
          <p className="muted small">{blocked.map((r) => t(`queueBlocked_${r}`)).join(' ')}</p>
        ) : null}
      </section>
      {data.review ? (
        <ReviewPanel spaceId={spaceId} branchId={branchId} base={data.base} review={data.review} onDone={onNotes} />
      ) : null}
    </div>
  )
}
