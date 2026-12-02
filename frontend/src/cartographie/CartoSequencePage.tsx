import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import type { CartoProblem, CartoSequenceDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { useSession } from '../hooks'
import { useWorkspace } from '../workspace'
import { longDate } from './dates'
import { cartoObjectPath } from './ObjectsTab'
import { AttachSequenceDialog } from './SequenceDialogs'
import { SEQUENCES_TAB_PATH, SEQUENCE_INVALIDATED } from './SequencesTab'

// Page d'un diagramme de séquence (on y arrive par « Ouvrir », par la création, par
// l'import ou par « Ouvrir le détail séquence » de la fiche d'un objet ; epic
// « Cartographie — diagrammes de séquence »), reprise de celle d'une décision : en-tête
// (nom, clé, objet détaillé, état), rattacher / détacher, supprimer, problèmes trouvés à la
// lecture. L'éditeur graphique viendra avec le composant urban-sequence : en attendant, le
// Mermaid et l'annexe sont montrés tels qu'ils sont rangés, en lecture seule. Sans le droit
// « Cartographie : modifier », aucune action d'écriture n'est proposée.

export function CartoSequencePage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  const { key = '' } = useParams()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>}
      </main>
    )
  }
  return <SequenceScreen key={key} spaceId={ws.spaceId} branchId={ws.branchId} sequenceKey={key} />
}

function SequenceScreen({ spaceId, branchId, sequenceKey }: { spaceId: string; branchId: string; sequenceKey: string }) {
  const { t } = useTranslation()
  const session = useSession()
  const canWrite = sessionCapabilities(session.data).includes('cartographie:write')
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [attaching, setAttaching] = useState(false)
  const summaryKey = ['carto-sequence', spaceId, branchId, sequenceKey]
  const sequence = useQuery({
    queryKey: summaryKey,
    queryFn: () => api.getCartoSequence(spaceId, branchId, sequenceKey),
  })
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
    enabled: canWrite,
  })
  const data = sequence.data
  const detail = data?.detail_of ?? null
  // Une séquence ne détaille qu'un objet dont le type se détaille en séquence.
  const choices = (objects.data?.objects ?? [])
    .filter((o) => o.details === 'sequence')
    .map((o) => ({ key: o.key, ref: o.ref, name: o.name }))
    .sort((a, b) => a.name.localeCompare(b.name))
  const invalidate = () =>
    Promise.all(SEQUENCE_INVALIDATED.map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
  const detach = useMutation({
    mutationFn: () => api.attachCartoSequence(spaceId, branchId, sequenceKey, null),
    onSuccess: () => invalidate(),
  })
  const remove = useMutation({
    mutationFn: () => api.deleteCartoSequence(spaceId, branchId, sequenceKey),
    onSuccess: async () => {
      // La séquence n'existe plus : on ne la relit pas, on revient à la liste.
      queryClient.removeQueries({ queryKey: summaryKey })
      await Promise.all(
        ['carto-sequences', 'carto-object', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
      navigate(SEQUENCES_TAB_PATH)
    },
  })
  const name = data?.name ?? sequenceKey
  return (
    // Pas encore d'éditeur : une page ordinaire (marges et défilement des autres écrans),
    // pas la pleine fenêtre des pages d'un modèle, d'un processus ou d'une décision.
    <main className="stack carto-sequence-page">
      <div className="breadcrumb">
        {t('cartoTitle')} › <Link to={SEQUENCES_TAB_PATH}>{t('cartoTabSequences')}</Link> › {name}
      </div>
      <div className="page-head">
        <div>
          <h1 className="page-title">{name}</h1>
          <div className="carto-type-head">
            <span className="pill carto-key">{sequenceKey}</span>
            {data?.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
            {data?.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
            {!canWrite ? <span className="badge badge-muted">{t('cartoReadOnly')}</span> : null}
            {data ? (
              detail ? (
                <span className="carto-process-detail">
                  {t('cartoDecisionDetailOf')} <Link to={cartoObjectPath(detail.ref)}>{detail.name ?? detail.key}</Link>
                </span>
              ) : (
                <span className="carto-model-warn carto-process-unattached">{t('cartoSequenceUnattached')}</span>
              )
            ) : null}
          </div>
        </div>
        <div className="page-actions">
          <Link to={SEQUENCES_TAB_PATH} className="btn">
            {t('cartoBackToSequences')}
          </Link>
          {canWrite && data ? (
            <>
              <button type="button" className="btn" onClick={() => setAttaching(true)}>
                {detail ? t('cartoDecisionChangeDetail') : t('cartoProcessAttach')}
              </button>
              {detail ? (
                <BusyButton
                  type="button"
                  className="btn"
                  busy={detach.isPending}
                  busyText={t('cartoSequenceDetachBusy')}
                  onClick={() => detach.mutate()}
                >
                  {t('cartoSequenceDetach')}
                </BusyButton>
              ) : null}
              <DeleteSequence busy={remove.isPending} onDelete={() => remove.mutate()} />
            </>
          ) : null}
        </div>
      </div>
      <ErrorList
        messages={[sequence.error, detach.error, remove.error].flatMap((e) => (e ? errorMessages(t, e) : []))}
      />
      {sequence.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {data && data.problems.length > 0 ? <Problems problems={data.problems} /> : null}
      {data ? <SequenceFiles sequence={data} /> : null}
      {attaching && data ? (
        <AttachSequenceDialog
          spaceId={spaceId}
          branchId={branchId}
          sequence={data}
          choices={choices}
          onClose={() => setAttaching(false)}
        />
      ) : null}
    </main>
  )
}

function DeleteSequence({ busy, onDelete }: { busy: boolean; onDelete: () => void }) {
  const { t } = useTranslation()
  const [confirming, setConfirming] = useState(false)
  if (confirming) {
    return (
      <>
        <BusyButton type="button" className="btn btn-danger" busy={busy} busyText={t('cartoDeleteBusy')} onClick={onDelete}>
          {t('cartoDeleteModelYes')}
        </BusyButton>
        <button type="button" className="btn" onClick={() => setConfirming(false)}>
          {t('cancelEdit')}
        </button>
      </>
    )
  }
  return (
    <button type="button" className="btn" onClick={() => setConfirming(true)}>
      {t('cartoDeleteSequence')}
    </button>
  )
}

/** En attendant l'éditeur urban-sequence : le Mermaid et l'annexe tels qu'ils sont rangés,
 * puis les chemins des deux fichiers et les dates de publication. */
function SequenceFiles({ sequence }: { sequence: CartoSequenceDetail }) {
  const { t, i18n } = useTranslation()
  const dates = sequence.dates
  return (
    <>
      <section className="panel carto-section" aria-label={t('cartoSequenceMermaid')}>
        <h2 className="carto-detail-title">{t('cartoSequenceMermaid')}</h2>
        <p className="info-note small">{t('cartoSequenceEditorSoon')}</p>
        <pre className="carto-file" aria-label={sequence.path}>
          {sequence.content}
        </pre>
      </section>
      <section className="panel carto-section" aria-label={t('cartoSequenceAnnex')}>
        <h2 className="carto-detail-title">{t('cartoSequenceAnnex')}</h2>
        {sequence.annex !== null ? (
          <pre className="carto-file" aria-label={sequence.annex_path}>
            {sequence.annex}
          </pre>
        ) : (
          <p className="muted small">{t('cartoSequenceAnnexNone')}</p>
        )}
      </section>
      <section className="panel carto-section" aria-label={t('cartoFile')}>
        <h2 className="carto-detail-title">{t('cartoFile')}</h2>
        <dl className="carto-file-list">
          <dt>{t('cartoFile')}</dt>
          <dd className="mono">{sequence.path}</dd>
          <dt>{t('cartoSequenceAnnex')}</dt>
          <dd className="mono">{sequence.annex_path}</dd>
          {dates ? (
            <>
              <dt>{t('cartoCreated')}</dt>
              <dd>{t('cartoDateBy', { date: longDate(dates.created_at, i18n.resolvedLanguage), author: dates.created_by })}</dd>
              <dt>{t('cartoModified')}</dt>
              <dd>{t('cartoDateBy', { date: longDate(dates.updated_at, i18n.resolvedLanguage), author: dates.updated_by })}</dd>
            </>
          ) : (
            <>
              <dt>{t('cartoCreated')}</dt>
              <dd className="muted">{t('cartoNotPublished')}</dd>
            </>
          )}
        </dl>
      </section>
    </>
  )
}

function Problems({ problems }: { problems: CartoProblem[] }) {
  const { t } = useTranslation()
  return (
    <section className="panel carto-section" aria-label={t('cartoDecisionProblems')}>
      <h2 className="carto-detail-title">{t('cartoDecisionProblems')}</h2>
      <ul className="carto-problems">
        {problems.map((p) => (
          <li key={`${p.code}-${p.field}-${p.detail}`}>
            {t(`cartoProblem_${p.code}`, { detail: p.detail, defaultValue: p.code })}
            {p.field ? <span className="mono muted small">{` · ${p.field}`}</span> : null}
          </li>
        ))}
      </ul>
    </section>
  )
}
