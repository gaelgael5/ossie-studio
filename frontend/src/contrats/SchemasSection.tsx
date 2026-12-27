import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '../apiClient'
import { BranchDownloadLink } from '../components/BranchDownloadLink'
import type { ContratDetail, ContratProblem, ContratSchema } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { cartoObjectPath } from '../cartographie/ObjectsTab'
import { useInvalidateContrats as useInvalidate } from './ContratDocumentView'
import { AddSchemaDialog, SchemaVersionDialog } from './SchemaDialogs'
import { SchemaVersionView } from './SchemaVersionView'

// Section « Schémas complémentaires » de la fiche d'un contrat (ticket 91d29a37, epic
// db7fe7e8). Gael : « le système a fait un tuyau générique et j'ai besoin de référencer
// des schémas en plus ». Regroupés par opération ; chaque schéma montre ses versions,
// son signalement éventuel et les relations Flux qui le citent (ticket 3d6e0c06).

/** L'ancre d'une opération dans la section (lien depuis la lecture facile OpenAPI). */
export function schemaAnchor(operation: string): string {
  return `schemas-${operation.replace(/[^A-Za-z0-9]+/g, '-')}`
}

export function scrollToSchemas(operation: string) {
  document.getElementById(schemaAnchor(operation))?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function problemText(t: ReturnType<typeof useTranslation>['t'], p: ContratProblem): string {
  return translateError(t, { error: p.code, error_args: { detail: p.detail } })
}

/** Les schémas par opération, dans l'ordre des opérations du contrat ; une opération
 * disparue (schéma signalé) vient après. */
function byOperation(contract: ContratDetail): [string, ContratSchema[]][] {
  const groups = new Map<string, ContratSchema[]>()
  for (const s of contract.schemas ?? []) groups.set(s.operation, [...(groups.get(s.operation) ?? []), s])
  const known = contract.operations.filter((op) => groups.has(op))
  const gone = [...groups.keys()].filter((op) => !contract.operations.includes(op)).sort()
  return [...known, ...gone].map((op) => [op, groups.get(op)!])
}

type VersionDialog = { schema: ContratSchema; replacing: string | null; byUrl: boolean }

export function SchemasSection({
  spaceId,
  branchId,
  contract,
  editable,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const [adding, setAdding] = useState(false)
  const [versionDialog, setVersionDialog] = useState<VersionDialog | null>(null)
  const [shown, setShown] = useState<{ schema: string; name: string } | null>(null)
  const removeSchema = useMutation({
    mutationFn: (key: string) => api.removeContratSchema(spaceId, branchId, contract.key, key),
    // Comme pour une version (ci-dessous) : une version du schéma retiré ne reste pas
    // affichée (ticket 41590598).
    onSuccess: async (_d, key) => {
      if (shown?.schema === key) setShown(null)
      await invalidate()
    },
  })
  const removeVersion = useMutation({
    mutationFn: (v: { schema: string; name: string }) => api.removeContratSchemaVersion(spaceId, branchId, contract.key, v.schema, v.name),
    onSuccess: async (_d, v) => {
      if (shown?.schema === v.schema && shown.name === v.name) setShown(null)
      await invalidate()
    },
  })
  const groups = byOperation(contract)
  return (
    <section className="panel stack stack-tight" aria-label={t('contratSchemas')}>
      <div className="row">
        <p className="panel-label">{t('contratSchemas')}</p>
        {/* Aussi sans version (08/12/2026) : l'opération se saisit alors à la main. */}
        {editable ? (
          <button type="button" className="btn btn-sm btn-primary" onClick={() => setAdding(true)}>
            {t('contratSchemaAddButton')}
          </button>
        ) : null}
      </div>
      <ErrorList messages={[removeSchema.error, removeVersion.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
      {groups.length === 0 ? <p className="muted">{t('contratNoSchema')}</p> : null}
      {groups.map(([operation, schemas]) => (
        <div key={operation} id={schemaAnchor(operation)} className="stack stack-tight">
          <h3 className="panel-label mono">{operation}</h3>
          {schemas.map((s) => (
            <SchemaBlock
              key={s.key}
              spaceId={spaceId}
              branchId={branchId}
              contractKey={contract.key}
              schema={s}
              editable={editable}
              shown={shown?.schema === s.key ? shown.name : null}
              onShow={(name) => setShown(name ? { schema: s.key, name } : null)}
              onVersion={(replacing, byUrl) => setVersionDialog({ schema: s, replacing, byUrl })}
              onRemove={() => removeSchema.mutate(s.key)}
              removing={removeSchema.isPending && removeSchema.variables === s.key}
              onRemoveVersion={(name) => removeVersion.mutate({ schema: s.key, name })}
            />
          ))}
        </div>
      ))}
      {shown ? (
        <SchemaVersionView spaceId={spaceId} branchId={branchId} contractKey={contract.key} schemaKey={shown.schema} name={shown.name} />
      ) : null}
      {adding ? <AddSchemaDialog spaceId={spaceId} branchId={branchId} contract={contract} onClose={() => setAdding(false)} onDone={() => setAdding(false)} /> : null}
      {versionDialog ? (
        <SchemaVersionDialog
          spaceId={spaceId}
          branchId={branchId}
          contractKey={contract.key}
          schema={versionDialog.schema}
          replacing={versionDialog.replacing}
          byUrl={versionDialog.byUrl}
          onClose={() => setVersionDialog(null)}
          onDone={(name) => {
            setShown({ schema: versionDialog.schema.key, name })
            setVersionDialog(null)
          }}
        />
      ) : null}
    </section>
  )
}

function SchemaBlock({
  spaceId,
  branchId,
  contractKey,
  schema,
  editable,
  shown,
  onShow,
  onVersion,
  onRemove,
  removing,
  onRemoveVersion,
}: {
  spaceId: string
  branchId: string
  contractKey: string
  schema: ContratSchema
  editable: boolean
  shown: string | null
  onShow: (name: string | null) => void
  onVersion: (replacing: string | null, byUrl: boolean) => void
  onRemove: () => void
  removing: boolean
  onRemoveVersion: (name: string) => void
}) {
  const { t } = useTranslation()
  const [confirming, setConfirming] = useState(false)
  return (
    <article className="stack stack-tight" aria-label={schema.name}>
      <div className="row">
        <strong>{schema.name}</strong>
        <span className="pill mono">{schema.key}</span>
        <span className="badge">{t(`contratSchemaFormatLabel.${schema.format}`, { defaultValue: schema.format })}</span>
        <span className="muted small">{t('contratSchemaVersionsCount', { count: schema.versions.length })}</span>
        {editable ? (
          <span className="row">
            <button type="button" className="btn btn-sm" onClick={() => onVersion(null, false)}>
              {t('contratSchemaDeposit')}
            </button>
            <button type="button" className="btn btn-sm" onClick={() => onVersion(null, true)}>
              {t('contratUrlAddButton')}
            </button>
            {confirming ? (
              <BusyButton type="button" className="btn btn-sm btn-danger" busy={removing} busyText={t('contratDeleting')} onClick={onRemove}>
                {t('contratRemoveConfirm')}
              </BusyButton>
            ) : (
              <button type="button" className="btn btn-sm" onClick={() => setConfirming(true)}>
                {t('contratRemove')}
              </button>
            )}
          </span>
        ) : null}
      </div>
      {schema.recognition ? <p className="muted small">{t('contratSchemaRecognitionShown', { text: schema.recognition })}</p> : null}
      {schema.problems.map((p) => (
        <div key={`${p.code}-${p.detail}`} className="carto-model-warn small">
          {problemText(t, p)}
        </div>
      ))}
      {schema.versions.length > 0 ? (
        <ul className="stack stack-tight">
          {schema.versions.map((v) => (
            <li key={v.name} className="row">
              <span className="mono">{v.name}</span>
              {v.url ? (
                <a className="mono small" href={v.url} target="_blank" rel="noopener noreferrer">
                  {v.url}
                </a>
              ) : null}
              <button type="button" className="btn btn-sm" disabled={!v.available} aria-pressed={shown === v.name} onClick={() => onShow(shown === v.name ? null : v.name)}>
                {shown === v.name ? t('contratHide') : t('contratShow')}
              </button>
              {v.available ? (
                <BranchDownloadLink className="btn btn-sm" path={api.contratSchemaVersionDownloadUrl(spaceId, branchId, contractKey, schema.key, v.name)}>
                  {t('contratDownload')}
                </BranchDownloadLink>
              ) : null}
              {editable ? (
                <>
                  <button type="button" className="btn btn-sm" onClick={() => onVersion(v.name, false)}>
                    {t('contratReplace')}
                  </button>
                  <button type="button" className="btn btn-sm" onClick={() => onRemoveVersion(v.name)}>
                    {t('contratRemove')}
                  </button>
                </>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {schema.flows.length > 0 ? (
        <p className="small">
          {t('contratSchemaFlows')}{' '}
          {schema.flows.map((f, i) => (
            <span key={`${f.ref}-${i}`}>
              {i > 0 ? ', ' : ''}
              <Link to={cartoObjectPath(f.ref)}>{f.name}</Link>
              {f.version ? <span className="mono small muted"> ({f.version})</span> : null}
              {f.broken ? <span className="carto-model-warn small"> {t(`cartoProblem_${f.broken}`, { detail: f.version || schema.key })}</span> : null}
            </span>
          ))}
        </p>
      ) : null}
    </article>
  )
}
