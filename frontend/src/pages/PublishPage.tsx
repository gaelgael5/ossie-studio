import { useEffect, useRef, useState } from 'react'
import type { TFunction } from 'i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BranchHistory } from '../components/BranchHistory'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { api } from '../apiClient'
import type {
  PendingPublication,
  PublicationFilter,
  PublishReadiness,
  PublishResult,
  RecallResult,
  RestoreResult,
} from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { CredentialBlock } from '../components/CredentialBlock'
import { DraftBlocks } from '../components/DraftTree'
import { DraftLabels } from '../components/FileIdentity'
import { DraftDiagrams } from '../components/DraftDiagrams'
import { DraftRevertProvider, RevertButton } from '../components/DraftRevert'
import { SourceChanges } from '../components/SourceChanges'
import { ErrorList } from '../components/ErrorList'
import { LeftoverRawNotice } from '../components/LeftoverRawNotice'
import { OrphanAssetsNotice } from '../components/OrphanAssetsNotice'
import { ImpactsSection } from '../components/ImpactsSection'
import { MergeDialog } from '../components/MergeDialog'
import { PageHeader } from '../components/PageHeader'
import { PublicationQueue } from '../components/PublicationQueue'
import { SnapshotSyncSection } from '../snapshots/SnapshotSyncSection'
import { useCommitMessage } from './useCommitMessage'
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
// Ticket e1825225 : « Mettre de côté (N) » quand une publication en attente bloque
// « Publier », « Rappeler mes modifications » une fois la voie libre (un objet changé
// sur la base entre-temps ouvre la fenêtre de fusion), « Retirer ma publication ».
// Ticket 64a91c1c : sous la mise de côté, la file des publications en attente ; la
// première se traite dans ma vue (base + branche), avec la validation ci-dessous.
// « Sauvegarder mon brouillon (.zip) » : mon brouillon seul, en archive (fichiers créés
// ou modifiés et `brouillon.json`, suppressions comprises), sans rien publier ni effacer.
// « Restaurer une sauvegarde (.zip) » redépose ses objets dans mon brouillon (refusé si
// elle touche un domaine où je n'ai pas le droit d'écrire), puis le circuit ordinaire : la version sauvegardée remplace la mienne pour un même fichier, et
// un objet changé sur la base depuis ouvre la fenêtre de fusion, comme au rappel.

// Relecture de l'avancement pendant que « Publier » attend sa réponse (ticket cae6084d).
const PROGRESS_POLL_MS = 500
const NO_LABELS = {}

/** Décision de Gael (ticket 15183a72) : la publication attend les sources déclarées
 * seulement dans le brouillon d'une autre personne ; le message nomme chacune. */
function pendingSourcesText(t: TFunction, sources: string[]): string {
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

/** Refus de « Publier ». Décision de Gael (ticket db72c656) : le serveur arrête la
 * publication quand le brouillon a changé entre la vérification et la lecture des objets
 * (`publish_not_ready`, raison `draft_changed`) ; l'écran le dit par un message dédié, pas
 * par le texte général « voir ce qui bloque », qui ne montrerait rien de bloquant. */
function publishErrorMessages(t: TFunction, err: unknown): string[] {
  if (err instanceof ApiRequestError && err.body.error === 'publish_not_ready') {
    const reasons = err.body.error_args?.reasons
    if (Array.isArray(reasons) && reasons.includes('draft_changed')) return [t('publishDraftChanged')]
    const sources = err.body.error_args?.pending_sources
    if (Array.isArray(sources) && sources.length > 0) return [pendingSourcesText(t, sources as string[])]
  }
  return errorMessages(t, err)
}

/** Les fiches jointes au lot (epic bc81f597, ticket cae6084d) : écrites et supprimées ; rien
 * quand la publication n'en change aucune. */
function fichesText(t: TFunction, fiches: PublishResult['fiches']): string | null {
  const parts = [
    fiches?.written.length ? t('publishFichesWritten', { count: fiches.written.length }) : null,
    fiches?.removed.length ? t('publishFichesRemoved', { count: fiches.removed.length }) : null,
  ].filter((part): part is string => part !== null)
  return parts.length > 0 ? t('publishFiches', { parts: parts.join(', ') }) : null
}

/** Ce que la publication a donné : fusionnée, PR ouverte (avec son lien), prête pour la fusion. */
function PublishOutcome({ result }: { result: PublishResult }) {
  const { t } = useTranslation()
  const fiches = fichesText(t, result.fiches)
  return (
    <div className="banner stack stack-tight" role="status">
      <span>{t(`publishDone_${result.outcome}`, { count: result.published, branch: result.branch })}</span>
      {fiches ? <span>{fiches}</span> : null}
      {result.merge_refused ? <span>{t('publishMergeRefused', { reason: result.merge_refused })}</span> : null}
      {result.pull_request ? (
        <a href={result.pull_request.url} target="_blank" rel="noreferrer" className="link-strong">
          {t('publishOpenPr', { number: result.pull_request.number })}
        </a>
      ) : null}
    </div>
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
    <p className="muted" role="status">
      {step === 'fiches'
        ? t('publishProgress_fiches', { done: progress.data?.done ?? 0, total: progress.data?.total ?? 0 })
        : t('publishProgressRunning')}
    </p>
  )
}

/** Ma publication en attente : ce qui a été publié reste figé dans mon brouillon. */
function PendingPublicationPanel({
  publication,
  onWithdraw,
  onMerge,
  busy,
}: {
  publication: PendingPublication
  onWithdraw: () => void
  onMerge: () => void
  busy: boolean
}) {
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
      <div className="row">
        {/* « Fusionner maintenant » (Gael, 07/12/2026 : « fais en sorte que Ossie repropose
            la publication ») : la fusion de la PR est redemandée à la forge, qui applique
            ses règles (contournement des politiques autorisé ou non). */}
        {publication.outcome === 'pr' && publication.pr_id ? (
          <button type="button" className="btn btn-primary" disabled={busy} onClick={onMerge}>
            {t('mergeNowButton')}
          </button>
        ) : null}
        <button
          type="button"
          className="btn"
          disabled={busy}
          onClick={() => {
            if (window.confirm(t('withdrawConfirm'))) onWithdraw()
          }}
        >
          {t('withdrawButton')}
        </button>
      </div>
    </section>
  )
}

/** Ma mise de côté (ticket e1825225) : la mettre de côté, la rappeler, et pourquoi pas encore. */
function ShelfPanel({
  readiness,
  onShelve,
  onRecall,
  busy,
}: {
  readiness: PublishReadiness
  onShelve: () => void
  onRecall: () => void
  busy: boolean
}) {
  const { t, i18n } = useTranslation()
  const shelf = readiness.shelf
  const allowed = readiness.shelve_allowed ?? false
  if (!allowed && !shelf) return null
  const blocked = (readiness.recall_blocked ?? []).filter((r) => r !== 'shelf_empty')
  return (
    <section className="panel stack stack-tight" aria-label={t('shelfTitle')}>
      <h2 className="section-title">{t('shelfTitle')}</h2>
      {allowed ? <p className="muted small">{t('shelfIntro')}</p> : null}
      {shelf ? (
        <p>
          {t('shelfBanner', {
            count: shelf.count,
            date: new Date(shelf.updated_at).toLocaleString(i18n.language),
          })}
        </p>
      ) : null}
      <div className="row">
        {allowed ? (
          <button type="button" className="btn" disabled={busy || !readiness.shelvable} onClick={onShelve}>
            {t('shelveButton', { count: readiness.shelvable ?? 0 })}
          </button>
        ) : null}
        {shelf ? (
          <button type="button" className="btn btn-primary" disabled={busy || blocked.length > 0} onClick={onRecall}>
            {t('recallButton')}
          </button>
        ) : null}
      </div>
      {shelf && blocked.length > 0 ? (
        <p className="muted small">{blocked.map((r) => t(`recallBlocked_${r}`)).join(' ')}</p>
      ) : null}
    </section>
  )
}

/** Ce que la restauration d'une sauvegarde a donné, en phrases. */
function restoreNotes(t: TFunction, res: RestoreResult): string[] {
  const notes = [t('restoreDone', { count: res.restored.length })]
  if (res.replaced.length) notes.push(t('restoreReplaced', { count: res.replaced.length }))
  if (res.identical.length) notes.push(t('restoreIdentical', { count: res.identical.length }))
  if (res.changed_upstream.length) notes.push(t('restoreChanged', { count: res.changed_upstream.length }))
  return notes
}

/** Ce que le rappel a donné, en phrases. */
function recallNotes(t: TFunction, res: RecallResult): string[] {
  const notes = [t('recallDone', { count: res.recalled.length })]
  if (res.identical.length) notes.push(t('recallIdentical', { count: res.identical.length }))
  if (res.kept_newer.length) notes.push(t('recallKeptNewer', { count: res.kept_newer.length }))
  if (res.changed_upstream.length) notes.push(t('recallChanged', { count: res.changed_upstream.length }))
  return notes
}

export function PublishPage() {
  const { t } = useTranslation()
  const { spaceId = '', branchId = '' } = useParams()
  // Même clé que le contexte d'espace : la liste est partagée, pas relue.
  const branchList = useQuery({ queryKey: ['branches', spaceId], queryFn: () => api.listBranches(spaceId), retry: false })
  const branches = branchList.data?.branches ?? []
  const queryClient = useQueryClient()
  const [opened, setOpened] = useState<string | null>(null)
  const [messages, setMessages] = useState<string[]>([])
  const [result, setResult] = useState<PublishResult | null>(null)
  const [notes, setNotes] = useState<string[]>([])
  const [filter, setFilter] = useState<PublicationFilter>('problems')
  const [query, setQuery] = useState('')
  // L'historique de la branche, déplié sur demande (Gael, 08/12/2026) : le diagramme
  // relit tout le dépôt, il n'est calculé qu'à l'ouverture.
  const [history, setHistory] = useState(false)
  const draft = useQuery({ queryKey: ['draft', spaceId, branchId], queryFn: () => api.myDraft(spaceId, branchId) })
  const comment = useCommitMessage(spaceId, branchId, draft.data)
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
    mutationFn: () => api.publishDraft(spaceId, branchId, comment.text.trim()),
    onSuccess: async (res) => {
      setMessages([])
      comment.reset()
      setResult(res)
      await queryClient.invalidateQueries()
    },
    onError: async (err) => {
      setResult(null)
      setMessages(publishErrorMessages(t, err))
      await comment.flush()
      await queryClient.invalidateQueries({ queryKey: ['readiness', spaceId, branchId] })
    },
  })

  // Mettre de côté, rappeler, retirer (ticket e1825225) : tout se relit ensuite.
  const shelfAction = useMutation({
    mutationFn: async (action: 'shelve' | 'recall' | 'withdraw' | 'merge') => {
      if (action === 'merge') {
        const res = await api.mergePublication(spaceId, branchId)
        return [res.result === 'merged' ? t('mergeNowDone') : t('mergeNowRefused', { reason: res.reason ?? '' })]
      }
      if (action === 'shelve') {
        const res = await api.shelveDraft(spaceId, branchId)
        return [t('shelfDone', { count: res.shelved })]
      }
      if (action === 'withdraw') {
        await api.withdrawPublication(spaceId, branchId)
        return [t('withdrawDone')]
      }
      const res = await api.recallShelf(spaceId, branchId)
      // Un objet changé sur la base entre-temps se règle dans la fenêtre de fusion.
      if (res.changed_upstream.length) setOpened(res.changed_upstream[0])
      return recallNotes(t, res)
    },
    onSuccess: async (lines) => {
      setMessages([])
      setResult(null)
      setNotes(lines)
      await queryClient.invalidateQueries()
    },
    onError: async (err) => {
      setNotes([])
      setMessages(errorMessages(t, err))
      await queryClient.invalidateQueries({ queryKey: ['readiness', spaceId, branchId] })
    },
  })

  // Restaurer une sauvegarde du brouillon : même traitement des résultats que le rappel.
  const restoreInput = useRef<HTMLInputElement>(null)
  const restore = useMutation({
    mutationFn: (file: File) => api.restoreDraftArchive(spaceId, branchId, file),
    onSuccess: async (res) => {
      setMessages([])
      setResult(null)
      setNotes(restoreNotes(t, res))
      if (res.changed_upstream.length) setOpened(res.changed_upstream[0])
      await queryClient.invalidateQueries()
    },
    onError: (err) => {
      setNotes([])
      setMessages(errorMessages(t, err))
    },
  })
  const pickBackup = (file: File | undefined) => {
    if (file && window.confirm(t('restoreConfirm', { name: file.name }))) restore.mutate(file)
  }

  const reasons = readiness.data?.reasons ?? []
  const conflicts = new Set(readiness.data?.conflicts ?? [])
  const objects = draft.data?.objects ?? []
  // Les noms des fichiers du brouillon (ticket 7027bd01), relus quand il change ou que la
  // validation avance ; en attendant, l'arbre montre les chemins.
  const labels = useQuery({
    queryKey: ['draft-labels', spaceId, branchId, draft.data?.revision, stamp],
    queryFn: () => api.draftLabels(spaceId, branchId),
    placeholderData: (previous) => previous,
    enabled: objects.length > 0,
  })
  const credentialIssue = reasons.includes('credential_missing') || reasons.includes('credential_not_valid')
  // La branche n'est plus dans l'en-tête (Gael, 07/12/2026) : elle se lit ici, où elle compte.
  const branchLabel = branches.find((b) => b.id === branchId)?.label

  return (
    <main>
      <PageHeader
        breadcrumb={
          <>
            <Link to="/">{t('home')}</Link> › <Link to={`/spaces/${spaceId}`}>{t('manageSpaces')}</Link>
          </>
        }
        title={t('publishTitle')}
        subtitle={
          <>
            {t('publishIntro')}
            {branchLabel ? (
              <>
                <br />
                <span className="publish-branch">
                  {t('publishBranchLabel')} <strong>{branchLabel}</strong>
                  {branches.length > 1 ? (
                    <>
                      {' · '}
                      <Link to={`/spaces/${spaceId}`}>{t('publishBranchChange')}</Link>
                    </>
                  ) : null}
                </span>
              </>
            ) : null}
          </>
        }
        actions={
          <>
            <button
              type="button"
              className="btn"
              aria-expanded={history}
              aria-controls="historique-branche"
              onClick={() => setHistory((open) => !open)}
            >
              {t(history ? 'publishHideHistory' : 'publishShowHistory')}
            </button>
            {objects.length > 0 ? (
              <>
                <a className="btn" href="#mes-modifications">
                  {t('publishSeeChanges', { count: objects.length })}
                </a>
                <a className="btn" href={api.draftArchiveUrl(spaceId, branchId)} download title={t('publishBackupDraftHint')}>
                  {t('publishBackupDraft')}
                </a>
              </>
            ) : null}
            <button
              type="button"
              className="btn"
              disabled={restore.isPending}
              title={t('publishRestoreDraftHint')}
              onClick={() => restoreInput.current?.click()}
            >
              {t('publishRestoreDraft')}
            </button>
            <input
              ref={restoreInput}
              type="file"
              accept=".zip,application/zip"
              className="sr-only"
              tabIndex={-1}
              aria-label={t('publishRestoreDraft')}
              onChange={(e) => {
                const file = e.target.files?.[0]
                e.target.value = ''
                pickBackup(file)
              }}
            />
          </>
        }
      />
      <ErrorList messages={messages} />
      {result ? <PublishOutcome result={result} /> : null}
      {notes.length > 0 ? (
        <div className="banner stack stack-tight" role="status">
          {notes.map((n) => (
            <span key={n}>{n}</span>
          ))}
        </div>
      ) : null}
      <div className="page-body stack">
        {history ? (
          <section id="historique-branche" className="page-section" aria-label={t('railmapTitle')}>
            <div className="section-head">
              <h2 className="section-title">{t('railmapTitle')}</h2>
            </div>
            <p className="muted">{t('railmapIntro')}</p>
            {/* Décision de Gael du 11/12/2026 (ticket 37b89b0f) : l'historique porte sur la
                branche de la page, comme celui de la fiche de l'espace. */}
            <BranchHistory spaceId={spaceId} branchId={branchId} />
          </section>
        ) : null}
        {readiness.data?.pending_publication ? (
          <PendingPublicationPanel
            publication={readiness.data.pending_publication}
            onWithdraw={() => shelfAction.mutate('withdraw')}
            onMerge={() => shelfAction.mutate('merge')}
            busy={shelfAction.isPending}
          />
        ) : null}
        {readiness.data ? (
          <ShelfPanel
            readiness={readiness.data}
            onShelve={() => shelfAction.mutate('shelve')}
            onRecall={() => shelfAction.mutate('recall')}
            busy={shelfAction.isPending}
          />
        ) : null}
        <PublicationQueue spaceId={spaceId} branchId={branchId} onNotes={setNotes} />
        <OrphanAssetsNotice spaceId={spaceId} branchId={branchId} />
        <LeftoverRawNotice spaceId={spaceId} branchId={branchId} />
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
        <DraftRevertProvider
          spaceId={spaceId}
          branchId={branchId}
          files={objects}
          frozen={Boolean(readiness.data?.pending_publication)}
          onDone={(lines) => {
            setMessages([])
            setResult(null)
            setNotes(lines)
          }}
        >
        <div className="row">
          <h2 id="mes-modifications" className="section-title">
            {t('publishMyChanges')}
          </h2>
          {objects.length > 0 ? <RevertButton selection={{ all: true }} name="" text={t('draftRevertAll')} /> : null}
        </div>
        {objects.length === 0 ? (
          <div className="empty-note">{t('draftEmpty')}</div>
        ) : (
          <DraftLabels.Provider value={labels.data?.labels ?? NO_LABELS}>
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
          </DraftLabels.Provider>
        )}
        </DraftRevertProvider>
        {/* « Consulter » chaque diagramme tel qu'il sera publié (ticket 9ef5b36e). */}
        <DraftDiagrams spaceId={spaceId} branchId={branchId} files={objects} />
        {opened ? <MergeDialog spaceId={spaceId} branchId={branchId} path={opened} onClose={() => setOpened(null)} /> : null}
        <ImpactsSection spaceId={spaceId} branchId={branchId} />
        {/* Images exposées sur des sites tiers à recalculer avant de publier (ticket 417b9411). */}
        <SnapshotSyncSection spaceId={spaceId} branchId={branchId} />
        {credentialIssue ? (
          <div className="stack stack-tight">
            <p className="text-warn">{t('publishCredentialHint')}</p>
            <CredentialBlock spaceId={spaceId} />
          </div>
        ) : null}
        <div className="publish-bottom">
        <form
          className="panel panel-form publish-comment-form stack"
          onSubmit={(e) => {
            e.preventDefault()
            setMessages([])
            comment.hold()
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
              rows={9}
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
          {/* Un brouillon vide n'est pas une erreur : rien à publier, dit sans l'encadré rouge
              des blocages (Gael, 20/12/2026 : « un peu bizarre l'erreur pour dire qu'il n'y a
              rien à livrer »). Les autres raisons ne comptent pas tant qu'il n'y a rien. */}
          {reasons.includes('empty_draft') ? (
            <p className="muted publish-nothing" role="status">
              {t('publishNothing')}
            </p>
          ) : reasons.length > 0 ? (
            <div className="publish-blocked">
              <p className="publish-blocked-title">{t('publishBlocked')}</p>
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
              disabled={reasons.length > 0 || !comment.text.trim() || publish.isPending}
            >
              {t('publishButton')}
            </button>
          </div>
          {publish.isPending ? <PublishProgressNote spaceId={spaceId} branchId={branchId} /> : null}
        </form>
        <aside className="panel stack stack-tight publish-golden-rule">
          <h2 className="section-title">{t('publishGoldenRuleTitle')}</h2>
          <p>{t('publishGoldenRule')}</p>
          <p className="muted">{t('publishGoldenRuleTypes')}</p>
        </aside>
        </div>
      </div>
    </main>
  )
}
