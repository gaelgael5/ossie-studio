import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { useSession } from '../hooks'
import { useWorkspace } from '../workspace'
import { AttachDecisionDialog } from './DecisionDialogs'
import { DecisionPreview } from './DecisionPreview'
import { DECISIONS_TAB_PATH } from './DecisionsTab'
import { cartoObjectPath } from './ObjectsTab'

// Page d'une décision DMN (on y arrive par « Ouvrir », par l'import ou par « Ouvrir le
// détail DMN » de la fiche d'un objet ; ticket c5a78542) : l'aperçu du dessin avec ses
// libellés, l'objet détaillé, les nombres, les problèmes et le fichier tel qu'il est rangé.
// L'éditeur urban-dmn viendra s'y installer (ticket 370d1409).

export function CartoDecisionPage() {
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
  return <DecisionScreen key={key} spaceId={ws.spaceId} branchId={ws.branchId} decisionKey={key} />
}

function DecisionScreen({ spaceId, branchId, decisionKey }: { spaceId: string; branchId: string; decisionKey: string }) {
  const { t } = useTranslation()
  const session = useSession()
  const canWrite = sessionCapabilities(session.data).includes('cartographie:write')
  const [attaching, setAttaching] = useState(false)
  const decision = useQuery({
    queryKey: ['carto-decision', spaceId, branchId, decisionKey],
    queryFn: () => api.getCartoDecision(spaceId, branchId, decisionKey),
  })
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
    enabled: attaching,
  })
  const data = decision.data
  const detail = data?.detail_of ?? null
  const choices = (objects.data?.objects ?? [])
    .filter((o) => o.details === 'dmn')
    .map((o) => ({ key: o.key, ref: o.ref, name: o.name }))
  return (
    <main>
      <div className="breadcrumb">
        {t('cartoTitle')} › <Link to={DECISIONS_TAB_PATH}>{t('cartoTabDecisions')}</Link> › {data?.name ?? decisionKey}
      </div>
      <ErrorList messages={decision.error ? errorMessages(t, decision.error) : []} />
      {data ? (
        <>
          <div className="page-head">
            <div>
              <h1 className="page-title">{data.name}</h1>
              <p className="page-sub">
                <span className="pill carto-key">{data.key}</span> <span className="mono muted small">{data.path}</span>
                {data.version ? <span className="muted small">{` · DMN ${data.version}`}</span> : null}
              </p>
            </div>
            <div className="row">
              {canWrite ? (
                <button type="button" className="btn" onClick={() => setAttaching(true)}>
                  {detail ? t('cartoDecisionChangeDetail') : t('cartoProcessAttach')}
                </button>
              ) : null}
              <Link to={DECISIONS_TAB_PATH} className="btn">
                {t('cartoBackToDecisions')}
              </Link>
            </div>
          </div>
          <section className="panel carto-section" aria-label={t('cartoDecisionDetailField')}>
            {detail ? (
              <p className="carto-process-detail">
                {t('cartoDecisionDetailOf')}{' '}
                <Link to={cartoObjectPath(detail.ref)}>{detail.name ?? detail.key}</Link>
              </p>
            ) : (
              <p className="carto-model-warn">{t('cartoDecisionUnattached')}</p>
            )}
            <div className="carto-chips">
              <span className="carto-prop-chip">{t('cartoDmnDecisionsCount', { count: data.decisions })}</span>
              <span className="carto-prop-chip">{t('cartoDmnInputsCount', { count: data.inputs })}</span>
              <span className="carto-prop-chip">{t('cartoDmnSourcesCount', { count: data.sources })}</span>
              <span className="carto-prop-chip">{t('cartoDmnKnowledgeCount', { count: data.knowledge_models })}</span>
              <span className="carto-prop-chip">{t('cartoDmnTablesCount', { count: data.tables })}</span>
              {data.unattached_inputs > 0 ? (
                <span className="carto-prop-chip carto-chip-warn">
                  {t('cartoDmnUnattachedInputs', { count: data.unattached_inputs })}
                </span>
              ) : null}
            </div>
          </section>
          {data.problems.length > 0 ? (
            <section className="panel carto-section" aria-label={t('cartoDecisionProblems')}>
              <h2 className="carto-detail-title">{t('cartoDecisionProblems')}</h2>
              <ul className="carto-problems">
                {data.problems.map((p) => (
                  <li key={`${p.code}-${p.field}-${p.detail}`}>
                    {t(`cartoProblem_${p.code}`, { detail: p.detail, defaultValue: p.code })}
                    {p.field ? <span className="mono muted small">{` · ${p.field}`}</span> : null}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
          <section className="panel carto-section" aria-label={t('cartoImportPreview')}>
            <h2 className="carto-detail-title">{t('cartoImportPreview')}</h2>
            <div className="carto-import-preview">
              <DecisionPreview preview={data.preview} width={900} height={380} labels />
            </div>
            <p className="info-note">{t('cartoDecisionEditorLater')}</p>
          </section>
          <section className="panel carto-section" aria-label={t('cartoFile')}>
            <h2 className="carto-detail-title">{t('cartoFile')}</h2>
            <pre className="carto-file">{data.content}</pre>
          </section>
        </>
      ) : null}
      {attaching && data ? (
        <AttachDecisionDialog
          spaceId={spaceId}
          branchId={branchId}
          decision={data}
          choices={choices}
          onClose={() => setAttaching(false)}
        />
      ) : null}
    </main>
  )
}
