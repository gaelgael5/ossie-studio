import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router-dom'
import { api } from '../apiClient'
import type { PendingPublication, PublicationFilter, PublishReadiness, PublishResult } from '../apiClient'
import { errorMessages } from '../errors'
import { CredentialBlock } from '../components/CredentialBlock'
import { DraftBlocks } from '../components/DraftTree'
import { SourceChanges } from '../components/SourceChanges'
import { ErrorList } from '../components/ErrorList'
import { ImpactsSection } from '../components/ImpactsSection'
import { MergeDialog } from '../components/MergeDialog'
import { PageHeader } from '../components/PageHeader'
import {
  PublicationFiles,
  ValidationProgress,
  stateStamp,
  usePublicationState,
} from '../components/PublicationValidation'

// Écran de publication : la validation de ma vue en direct (progression, filtre,
// fichiers et leurs problèmes, ticket 48618517), les objets de mon brouillon (un clic
// ouvre la fenêtre de fusion), les impacts, mon jeton, un commentaire, et « Publier »
// — actif seulement si rien ne bloque ; chaque raison est dite. L'ouverture de la page
// demande une passe de validation sans l'attendre. Le serveur revérifie tout : le
// bouton n'est jamais la protection.
// Ticket ee6b9813 : publier pousse le brouillon sur la branche personnelle, puis selon
// les droits fusion immédiate, PR ouverte ou « prête pour la fusion » ; une publication
// en attente est montrée, et désactive « Publier ».

type Translate = (key: string, options?: Record<string, unknown>) => string

function reasonText(t: Translate, reason: string, readiness: PublishReadiness | undefined): string {
  const v = readiness?.validation
  if (reason === 'validation_errors' && v)
    return t('publishReason_validation_errors', { count: v.errors, outside: v.errors_outside_draft })
  if (reason === 'validation_pending' && v)
    return v.queue.state
      ? t('publishReason_validation_running', { count: v.to_validate })
      : t('publishReason_validation_pending', { count: v.to_validate })
  if (reason === 'publication_queue') return t('publishReason_publication_queue', { count: readiness?.queue ?? 0 })
  return t(`publishReason_${reason}`)
}

/** Ce que la publication a donné : fusionnée, PR ouverte (avec son lien), prête pour la fusion. */
function PublishOutcome({ result }: { result: PublishResult }) {
  const { t } = useTranslation()
  return (
    <div className="banner stack stack-tight" role="status">
      <span>{t(`publishDone_${result.outcome}`, { count: result.published, branch: result.branch })}</span>
      {result.merge_refused ? <span>{t('publishMergeRefused', { reason: result.merge_refused })}</span> : null}
      {result.pull_request ? (
        <a href={result.pull_request.url} target="_blank" rel="noreferrer" className="link-strong">
          {t('publishOpenPr', { number: result.pull_request.number })}
        </a>
      ) : null}
    </div>
  )
}

/** Ma publication en attente : ce qui a été publié reste figé dans mon brouillon. */
function PendingPublicationPanel({ publication }: { publication: PendingPublication }) {
  const { t, i18n } = useTranslation()
  const date = new Date(publication.created_at).toLocaleString(i18n.language)
  return (
    <section className="panel stack stack-tight" aria-label={t('publishPendingTitle')}>
      <h2 className="section-title">{t('publishPendingTitle')}</h2>
      <p>{t(`publishPending_${publication.outcome}`, { branch: publication.branch, target: publication.target, date })}</p>
      {publication.comment ? <p className="muted">{publication.comment}</p> : null}
      {publication.pr_url ? (
        <a href={publication.pr_url} target="_blank" rel="noreferrer" className="link-strong">
          {t('publishOpenPr', { number: publication.pr_id ?? '' })}
        </a>
      ) : null}
      <p className="muted small">{t('publishPendingFrozen')}</p>
    </section>
  )
}

export function PublishPage() {
  const { t } = useTranslation()
  const { spaceId = '', branchId = '' } = useParams()
  const queryClient = useQueryClient()
  const [comment, setComment] = useState('')
  const [opened, setOpened] = useState<string | null>(null)
  const [messages, setMessages] = useState<string[]>([])
  const [result, setResult] = useState<PublishResult | null>(null)
  const [filter, setFilter] = useState<PublicationFilter>('problems')
  const [query, setQuery] = useState('')
  const draft = useQuery({ queryKey: ['draft', spaceId, branchId], queryFn: () => api.myDraft(spaceId, branchId) })
  const state = usePublicationState(spaceId, branchId, filter, query)
  const stamp = stateStamp(state.data)
  const readiness = useQuery({
    // Relue quand l'état de validation change (fin de passe, fichiers validés…).
    queryKey: ['readiness', spaceId, branchId, stamp],
    queryFn: () => api.publishReadiness(spaceId, branchId),
    placeholderData: (previous) => previous,
  })
  // Ouvrir (ou réafficher) la page demande une passe de validation, sans l'attendre.
  useEffect(() => {
    let live = true
    api
      .requestValidationPass(spaceId, branchId)
      .then(() => {
        if (live) void queryClient.invalidateQueries({ queryKey: ['publication-state', spaceId, branchId] })
      })
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [spaceId, branchId, queryClient])
  const publish = useMutation({
    mutationFn: () => api.publishDraft(spaceId, branchId, comment.trim()),
    onSuccess: async (res) => {
      setMessages([])
      setComment('')
      setResult(res)
      await queryClient.invalidateQueries()
    },
    onError: async (err) => {
      setResult(null)
      setMessages(errorMessages(t, err))
      await queryClient.invalidateQueries({ queryKey: ['readiness', spaceId, branchId] })
    },
  })

  const reasons = readiness.data?.reasons ?? []
  const conflicts = new Set(readiness.data?.conflicts ?? [])
  const objects = draft.data?.objects ?? []
  const credentialIssue = reasons.includes('credential_missing') || reasons.includes('credential_not_valid')

  return (
    <main>
      <PageHeader
        breadcrumb={
          <>
            <Link to="/">{t('home')}</Link> › <Link to={`/spaces/${spaceId}`}>{t('manageSpaces')}</Link>
          </>
        }
        title={t('publishTitle')}
        subtitle={t('publishIntro')}
        actions={
          objects.length > 0 ? (
            <a className="btn" href="#mes-modifications">
              {t('publishSeeChanges', { count: objects.length })}
            </a>
          ) : null
        }
      />
      <ErrorList messages={messages} />
      {result ? <PublishOutcome result={result} /> : null}
      <div className="page-body stack">
        {readiness.data?.pending_publication ? (
          <PendingPublicationPanel publication={readiness.data.pending_publication} />
        ) : null}
        {state.data ? (
          <>
            <ValidationProgress state={state.data} />
            <PublicationFiles
              state={state.data}
              filter={filter}
              onFilter={setFilter}
              query={query}
              onQuery={setQuery}
            />
          </>
        ) : null}
        <h2 id="mes-modifications" className="section-title">
          {t('publishMyChanges')}
        </h2>
        {objects.length === 0 ? (
          <div className="empty-note">{t('draftEmpty')}</div>
        ) : (
          <DraftBlocks
            files={objects}
            conflicts={conflicts}
            onOpen={setOpened}
            content={{
              sources: (tree) => (
                <SourceChanges spaceId={spaceId} branchId={branchId} onOpen={setOpened} fallback={tree} conflicts={conflicts} />
              ),
            }}
          />
        )}
        {opened ? <MergeDialog spaceId={spaceId} branchId={branchId} path={opened} onClose={() => setOpened(null)} /> : null}
        <ImpactsSection spaceId={spaceId} branchId={branchId} />
        {credentialIssue ? (
          <div className="stack stack-tight">
            <p className="text-warn">{t('publishCredentialHint')}</p>
            <CredentialBlock spaceId={spaceId} />
          </div>
        ) : null}
        <div className="pub-bottom">
        <form
          className="panel panel-form stack"
          onSubmit={(e) => {
            e.preventDefault()
            setMessages([])
            publish.mutate()
          }}
        >
          <div className="field">
            <label className="field-label" htmlFor="publish-comment">
              {t('publishComment')}
            </label>
            <textarea
              id="publish-comment"
              className="textarea"
              value={comment}
              onChange={(e) => setComment(e.target.value)}
            />
          </div>
          {reasons.length > 0 ? (
            <div className="pub-blocked">
              <p className="pub-blocked-title">{t('publishBlocked')}</p>
              <ul className="list-plain stack stack-tight" aria-label={t('publishBlocked')}>
                {reasons.map((r) => (
                  <li key={r}>{reasonText(t, r, readiness.data)}</li>
                ))}
              </ul>
            </div>
          ) : null}
          <div>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={reasons.length > 0 || !comment.trim() || publish.isPending}
            >
              {t('publishButton')}
            </button>
          </div>
        </form>
        <aside className="panel stack stack-tight pub-golden-rule">
          <h2 className="section-title">{t('publishGoldenRuleTitle')}</h2>
          <p>{t('publishGoldenRule')}</p>
          <p className="muted">{t('publishGoldenRuleTypes')}</p>
        </aside>
        </div>
      </div>
    </main>
  )
}
