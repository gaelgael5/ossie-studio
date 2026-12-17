import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { DefinitionDatasetLink, DefinitionFieldLink, DefinitionSummary } from '../apiClient'
import { IconButton } from '../components/IconButton'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { asciiLower } from '../slug'
import { DEFINITIONS_QUERY } from './DefinitionsPage'
import { definitionPath } from './paths'

// Rattacher une définition à des datasets de domaine et à des champs d'assets (epic
// b4ec4298, ticket 68678a0d). Sur la fiche de la définition, la rubrique « Données » ;
// en édition, on choisit dans les domaines et les assets existants de l'espace (il faut
// lire les données, `curation:read`). Côté données, la fiche d'un domaine (ses datasets)
// et la curation (les champs d'un asset) montrent les définitions qui les citent.

const SHOWN = 30

function domainPage(domain: string): string {
  return `/domaines/${encodeURIComponent(domain)}`
}

function assetPage(source: string, asset: string): string {
  return `/curation?${new URLSearchParams({ source, path: asset }).toString()}`
}

function Missing() {
  const { t } = useTranslation()
  return <span className="badge badge-warn">{t('definitionDataMissing')}</span>
}

function DatasetItem({ link }: { link: DefinitionDatasetLink }) {
  const { t } = useTranslation()
  const name = `${link.domain} / ${link.dataset}`
  if (link.found === null) return <span className="mono">{name}</span>
  if (!link.found) {
    return (
      <>
        <span className="mono">{name}</span> <Missing />
      </>
    )
  }
  return (
    <>
      {t('definitionDataset', { dataset: link.dataset })} —{' '}
      <Link to={domainPage(link.domain)}>{link.domain_label || link.domain}</Link>
    </>
  )
}

function FieldItem({ link }: { link: DefinitionFieldLink }) {
  const { t } = useTranslation()
  const where = `${link.source}/${link.asset}`
  if (link.found === null) {
    return (
      <span className="mono">
        {where} · {link.field}
      </span>
    )
  }
  if (!link.found) {
    return (
      <>
        <span className="mono">
          {where} · {link.field}
        </span>{' '}
        <Missing />
      </>
    )
  }
  return (
    <>
      {t('definitionField', { field: link.field_label || link.field })}
      {link.field_label ? <span className="muted small"> ({link.field})</span> : null} —{' '}
      <Link to={assetPage(link.source, link.asset)}>{link.asset_title || link.asset}</Link>{' '}
      <span className="muted small">{link.source}</span>
    </>
  )
}

/** La rubrique « Données », en lecture. */
export function DefinitionDataReading({ datasets, fields }: { datasets: DefinitionDatasetLink[]; fields: DefinitionFieldLink[] }) {
  const { t } = useTranslation()
  return (
    <section className="panel carto-section" aria-label={t('definitionData')}>
      <h2 className="carto-detail-title">{t('definitionData')}</h2>
      {datasets.length === 0 && fields.length === 0 ? <p className="muted">{t('definitionDataNone')}</p> : null}
      {datasets.length > 0 || fields.length > 0 ? (
        <ul className="carto-model-uses">
          {datasets.map((d) => (
            <li key={`d:${d.domain}/${d.dataset}`}>
              <DatasetItem link={d} />
            </li>
          ))}
          {fields.map((f) => (
            <li key={`f:${f.source}/${f.asset}#${f.field}`}>
              <FieldItem link={f} />
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}

/** La rubrique « Données », en édition : retirer ; ajouter un dataset (domaine puis dataset)
 *  ou un champ (asset puis champ), choisis dans ce qui existe. */
export function DefinitionDataEditor({
  spaceId,
  branchId,
  datasets,
  fields,
  onDatasets,
  onFields,
}: {
  spaceId: string
  branchId: string
  datasets: DefinitionDatasetLink[]
  fields: DefinitionFieldLink[]
  onDatasets: (next: DefinitionDatasetLink[]) => void
  onFields: (next: DefinitionFieldLink[]) => void
}) {
  const { t } = useTranslation()
  // Choisir demande de lire les données DANS cet espace ; sans ce droit (ou tant qu'il n'est
  // pas lu), on retire seulement.
  const canPick = useSpaceCapabilities(spaceId).can('curation:read')
  return (
    <div className="field">
      <span className="field-label">{t('definitionData')}</span>
      {datasets.length === 0 && fields.length === 0 ? <p className="muted small">{t('definitionDataNone')}</p> : null}
      {datasets.length > 0 || fields.length > 0 ? (
        <ul className="carto-model-uses">
          {datasets.map((d) => (
            <li key={`d:${d.domain}/${d.dataset}`}>
              <DatasetItem link={d} />{' '}
              <IconButton
                icon="remove"
                plain
                label={t('definitionDataRemove', { name: `${d.domain} / ${d.dataset}` })}
                onClick={() => onDatasets(datasets.filter((x) => x !== d))}
              />
            </li>
          ))}
          {fields.map((f) => (
            <li key={`f:${f.source}/${f.asset}#${f.field}`}>
              <FieldItem link={f} />{' '}
              <IconButton
                icon="remove"
                plain
                label={t('definitionDataRemove', { name: `${f.asset} · ${f.field}` })}
                onClick={() => onFields(fields.filter((x) => x !== f))}
              />
            </li>
          ))}
        </ul>
      ) : null}
      {canPick ? (
        <div className="stack stack-tight">
          <DatasetPicker spaceId={spaceId} branchId={branchId} taken={datasets} onAdd={(d) => onDatasets([...datasets, d])} />
          <FieldPicker spaceId={spaceId} branchId={branchId} taken={fields} onAdd={(f) => onFields([...fields, f])} />
        </div>
      ) : null}
    </div>
  )
}

function DatasetPicker({
  spaceId,
  branchId,
  taken,
  onAdd,
}: {
  spaceId: string
  branchId: string
  taken: DefinitionDatasetLink[]
  onAdd: (link: DefinitionDatasetLink) => void
}) {
  const { t } = useTranslation()
  const [domain, setDomain] = useState('')
  const [dataset, setDataset] = useState('')
  const domains = useQuery({ queryKey: ['domains', spaceId, branchId], queryFn: () => api.listDomains(spaceId, branchId) })
  const detail = useQuery({
    queryKey: ['domain', spaceId, branchId, domain],
    queryFn: () => api.getDomain(spaceId, branchId, domain),
    enabled: domain !== '',
  })
  const chosen = domains.data?.domains.find((d) => d.name === domain)
  const free = (detail.data?.datasets ?? []).filter((d) => !taken.some((x) => x.domain === domain && x.dataset === d.name))
  return (
    <div className="row" role="group" aria-label={t('definitionDatasetAdd')}>
      <select
        className="select"
        aria-label={t('definitionDataDomain')}
        value={domain}
        onChange={(e) => {
          setDomain(e.target.value)
          setDataset('')
        }}
      >
        <option value="">{t('definitionDataDomainChoose')}</option>
        {(domains.data?.domains ?? []).map((d) => (
          <option key={d.name} value={d.name}>
            {d.label || d.name}
          </option>
        ))}
      </select>
      <select
        className="select"
        aria-label={t('definitionDataDataset')}
        value={dataset}
        disabled={!domain}
        onChange={(e) => setDataset(e.target.value)}
      >
        <option value="">{t('definitionDataDatasetChoose')}</option>
        {free.map((d) => (
          <option key={d.name} value={d.name}>
            {d.name}
          </option>
        ))}
      </select>
      <button
        type="button"
        className="btn btn-sm"
        disabled={!domain || !dataset}
        onClick={() => {
          onAdd({ domain, dataset, domain_label: chosen?.label || domain, found: true })
          setDataset('')
        }}
      >
        {t('definitionDatasetAdd')}
      </button>
    </div>
  )
}

function FieldPicker({
  spaceId,
  branchId,
  taken,
  onAdd,
}: {
  spaceId: string
  branchId: string
  taken: DefinitionFieldLink[]
  onAdd: (link: DefinitionFieldLink) => void
}) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [asset, setAsset] = useState('')
  const [field, setField] = useState('')
  const assets = useQuery({
    queryKey: ['curationAssets', spaceId, branchId],
    queryFn: () => api.listCurationAssets(spaceId, branchId),
  })
  const [source, path] = asset ? [asset.slice(0, asset.indexOf('/')), asset.slice(asset.indexOf('/') + 1)] : ['', '']
  const detail = useQuery({
    queryKey: ['curationAsset', spaceId, branchId, source, path],
    queryFn: () => api.getCurationAsset(spaceId, branchId, source, path),
    enabled: asset !== '',
  })
  const needle = asciiLower(search.trim())
  const matching = (assets.data?.assets ?? [])
    .filter((a) => !needle || asciiLower(`${a.title} ${a.source} ${a.path}`).includes(needle))
    .slice(0, SHOWN)
  const summary = assets.data?.assets.find((a) => `${a.source}/${a.path}` === asset)
  const free = (detail.data?.properties ?? []).filter(
    (p) => !taken.some((x) => x.source === source && x.asset === path && x.field === p.name),
  )
  return (
    <div className="row" role="group" aria-label={t('definitionFieldAdd')}>
      <input
        type="search"
        className="input"
        aria-label={t('definitionDataAssetSearch')}
        placeholder={t('definitionDataAssetSearch')}
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      <select
        className="select"
        aria-label={t('definitionDataAsset')}
        value={asset}
        onChange={(e) => {
          setAsset(e.target.value)
          setField('')
        }}
      >
        <option value="">{t('definitionDataAssetChoose')}</option>
        {matching.map((a) => (
          <option key={`${a.source}/${a.path}`} value={`${a.source}/${a.path}`}>
            {a.title} ({a.source})
          </option>
        ))}
      </select>
      <select
        className="select"
        aria-label={t('definitionDataField')}
        value={field}
        disabled={!asset}
        onChange={(e) => setField(e.target.value)}
      >
        <option value="">{t('definitionDataFieldChoose')}</option>
        {free.map((p) => (
          <option key={p.name} value={p.name}>
            {p.business_name ? `${p.business_name} (${p.name})` : p.name}
          </option>
        ))}
      </select>
      <button
        type="button"
        className="btn btn-sm"
        disabled={!asset || !field}
        onClick={() => {
          const property = detail.data?.properties.find((p) => p.name === field)
          onAdd({
            source,
            asset: path,
            field,
            asset_title: summary?.title ?? path,
            field_label: property?.business_name ?? '',
            found: true,
          })
          setField('')
        }}
      >
        {t('definitionFieldAdd')}
      </button>
    </div>
  )
}

// --- Côté données --------------------------------------------------------------------------

function useAllowed(spaceId: string): boolean {
  return useSpaceCapabilities(spaceId).can('definitions:read')
}

/** Les définitions qui citent les datasets d'un domaine, par dataset (fiche du domaine).
 *  Rien sans `definitions:read`. */
export function useDatasetDefinitions(spaceId: string, branchId: string, domain: string): (dataset: string) => DefinitionSummary[] {
  const allowed = useAllowed(spaceId)
  const citing = useQuery({
    queryKey: [DEFINITIONS_QUERY, spaceId, branchId, 'dataset_domain', domain],
    queryFn: () => api.listDefinitions(spaceId, branchId, { datasetDomain: domain }),
    enabled: allowed,
  })
  const list = allowed ? (citing.data?.definitions ?? []) : []
  return (dataset) => list.filter((d) => d.cited_datasets?.includes(dataset))
}

/** Les définitions qui citent les champs d'un asset, par champ (curation). Rien sans
 *  `definitions:read`. */
export function useFieldDefinitions(spaceId: string, branchId: string, source: string, path: string): (field: string) => DefinitionSummary[] {
  const allowed = useAllowed(spaceId)
  const citing = useQuery({
    queryKey: [DEFINITIONS_QUERY, spaceId, branchId, 'asset', source, path],
    queryFn: () => api.listDefinitions(spaceId, branchId, { assetSource: source, assetPath: path }),
    enabled: allowed,
  })
  const list = allowed ? (citing.data?.definitions ?? []) : []
  return (field) => list.filter((d) => d.cited_fields?.includes(field))
}

/** « Définition : Client actif », liens vers les fiches ; rien s'il n'y en a pas. */
export function CitingDefinitions({ definitions }: { definitions: DefinitionSummary[] }) {
  const { t } = useTranslation()
  if (definitions.length === 0) return null
  return (
    <div className="small">
      {t('definitionsCiting', { count: definitions.length })}{' '}
      {definitions.map((d, i) => (
        <span key={d.key}>
          {i > 0 ? ', ' : ''}
          <Link to={definitionPath(d.key)} title={d.excerpt || undefined}>
            {d.term}
          </Link>
        </span>
      ))}
    </div>
  )
}
