import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DomainDetail, DomainMetric } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { WikiHelp } from '../components/WikiHelp'
import { refreshAfterDraftWrite } from '../draftRefresh'

// Métriques de modèle d'un domaine (ticket 68acadff ; Gael, 29/11 : métriques de
// modèle seulement). Une métrique : un nom, les datasets sur lesquels elle porte (un
// ou plusieurs, d'un même document Ossie), une expression SQL, un type facultatif et
// une description. Modifiable même sur des datasets dérivés. Le serveur contrôle tout
// (nom unique, expression, type, même document) ; l'écran propose les datasets.

function blank(domain: DomainDetail): DomainMetric {
  const first = domain.datasets[0]?.name
  return { name: '', expression: '', datasets: first ? [first] : [], datatype: '', description: '' }
}

function MetricForm({
  spaceId,
  branchId,
  domain,
  current,
  onDone,
}: {
  spaceId: string
  branchId: string
  domain: DomainDetail
  current: DomainMetric | null
  onDone: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [draft, setDraft] = useState<DomainMetric>(current ?? blank(domain))
  const toggle = (name: string) =>
    setDraft({
      ...draft,
      datasets: draft.datasets.includes(name) ? draft.datasets.filter((d) => d !== name) : [...draft.datasets, name],
    })
  const body = {
    name: draft.name,
    expression: draft.expression,
    datasets: draft.datasets,
    datatype: draft.datatype,
    description: draft.description,
  }
  const save = useMutation({
    mutationFn: () =>
      current
        ? api.saveDomainMetric(spaceId, branchId, domain.name, current.name, body)
        : api.createDomainMetric(spaceId, branchId, domain.name, body),
    onSuccess: async () => {
      await refreshAfterDraftWrite(queryClient, ['domain']) // compteur du brouillon (ticket aa63e0f2)
      onDone()
    },
  })
  return (
    <form
      className="panel stack stack-tight"
      aria-label={current ? t('domainMetricEdit', { name: current.name }) : t('domainMetricNew')}
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate()
      }}
    >
      <label className="field">
        <span className="field-label">{t('domainMetricName')}</span>
        <input className="input" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} required />
      </label>
      <fieldset className="field">
        <legend className="field-label">{t('domainMetricDatasets')}</legend>
        <div className="row">
          {domain.datasets.map((d) => (
            <label key={d.name} className="check">
              <input type="checkbox" checked={draft.datasets.includes(d.name)} onChange={() => toggle(d.name)} />
              <span>{d.name}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <label className="field">
        <span className="field-label">{t('domainMetricExpression')}</span>
        <textarea
          className="input mono"
          rows={3}
          value={draft.expression}
          onChange={(e) => setDraft({ ...draft, expression: e.target.value })}
          required
        />
      </label>
      <label className="field">
        <span className="field-label">{t('domainMetricDatatype')}</span>
        <select className="input" value={draft.datatype} onChange={(e) => setDraft({ ...draft, datatype: e.target.value })}>
          <option value="">{t('domainMetricNoType')}</option>
          {domain.datatypes.map((type) => (
            <option key={type} value={type}>
              {type}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span className="field-label">{t('domainMetricDescription')}</span>
        <textarea
          className="input"
          rows={2}
          value={draft.description}
          onChange={(e) => setDraft({ ...draft, description: e.target.value })}
        />
      </label>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      <div className="row">
        <button type="button" className="btn" onClick={onDone}>
          {t('cancelEdit')}
        </button>
        <BusyButton type="submit" className="btn btn-primary" busy={save.isPending} busyText={t('refSaveBusy')}>
          {t('refSave')}
        </BusyButton>
      </div>
    </form>
  )
}

export function DomainMetrics({
  spaceId,
  branchId,
  domain,
  canWrite,
}: {
  spaceId: string
  branchId: string
  domain: DomainDetail
  canWrite: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState<DomainMetric | 'new' | null>(null)
  const metrics = domain.metrics ?? []
  const drop = useMutation({
    mutationFn: (name: string) => api.deleteDomainMetric(spaceId, branchId, domain.name, name),
    onSuccess: () => refreshAfterDraftWrite(queryClient, ['domain']),
  })
  return (
    <section className="panel stack stack-tight" aria-label={t('domainMetricsTitle', { count: metrics.length })}>
      <div className="row">
        <h3>{t('domainMetricsTitle', { count: metrics.length })}</h3>
        {canWrite && editing === null && domain.datasets.length > 0 ? (
          <button type="button" className="btn btn-sm btn-primary" onClick={() => setEditing('new')}>
            {t('domainMetricNew')}
          </button>
        ) : null}
        {/* À côté de « + Nouvelle métrique », visible aussi en lecture seule. */}
        <WikiHelp topic="domainMetrics" className="btn btn-sm" />
      </div>
      <p className="muted small">{t('domainMetricsHint')}</p>
      {editing !== null ? (
        <MetricForm
          // Un formulaire par ligne (ticket 8c15da0a) : `draft` ne lit `current` qu'au montage ;
          // sans clé, le crayon d'une autre métrique gardait l'ancien contenu et l'enregistrait
          // sous le nouveau nom. Préfixe : une métrique peut s'appeler « new ».
          key={editing === 'new' ? 'new' : `edit:${editing.name}`}
          spaceId={spaceId}
          branchId={branchId}
          domain={domain}
          current={editing === 'new' ? null : editing}
          onDone={() => setEditing(null)}
        />
      ) : null}
      {metrics.length === 0 ? <p className="muted">{t('domainNoMetrics')}</p> : null}
      <ul className="list-plain small stack stack-tight">
        {metrics.map((m) => (
          <li key={m.name} className="row">
            {canWrite ? (
              <>
                <IconButton icon="edit" className="btn-icon-primary" label={t('domainMetricEdit', { name: m.name })} onClick={() => setEditing(m)} />
                <IconButton icon="delete" className="btn-icon-primary" label={t('domainMetricDelete', { name: m.name })} onClick={() => drop.mutate(m.name)} />
              </>
            ) : null}
            <span>
              <strong>{m.name}</strong>
              {m.datatype ? <span className="pill">{m.datatype}</span> : null}{' '}
              <span className="muted">{t('domainMetricOn', { datasets: m.datasets.join(', ') })}</span>{' '}
              <code>{m.expression}</code>
              {m.description ? <span className="muted"> · {m.description}</span> : null}
            </span>
          </li>
        ))}
      </ul>
      <ErrorList messages={drop.error ? errorMessages(t, drop.error) : []} />
    </section>
  )
}
