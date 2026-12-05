import { useCallback, useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { DomainDataset, DomainDetail, DomainDiagram, DomainRelationship } from '../apiClient'
import { errorMessages } from '../errors'
import { ClassDiagram, withCurrentPositions } from '../components/ClassDiagram'
import { ErrorList } from '../components/ErrorList'
import type { ClassItem, ClassReference, UrbanClassElement } from '../urbanClass'

// Diagramme entité-relation d'un domaine (tickets docflow ca36a0b8 et 5d908702, epic
// dfd37035). Le domaine fait foi : le texte est généré par le serveur à chaque ouverture, il
// n'est jamais stocké, et le diagramme n'est qu'une vue. Les entités sont « par
// référence » : leurs colonnes viennent du dataset au moment du chargement.
//
// Pendant que le diagramme est ouvert, la page redemande le diagramme au serveur et compare
// son empreinte (`revision`) à celle du dessin affiché : dès qu'un dataset, un champ ou une
// relationship a changé ailleurs, un bandeau le dit et propose de recharger. Recharger
// redessine depuis le domaine, les boîtes restant à leur place.
//
// Lecture seule : le composant 0.1.0 ne fait pas déplacer une boîte et n'applique pas le
// mode où l'hôte tient la structure ; ouvert en écriture, il laisserait renommer une entité
// hors du domaine. Rien ne s'écrit donc depuis ce dessin.

/** Délai entre deux vérifications de l'empreinte, onglet visible. */
const WATCH_INTERVAL_MS = 15_000

type Selection = { kind: 'dataset'; dataset: DomainDataset } | { kind: 'relationship'; relationship: DomainRelationship } | null

/** Clés d'un champ, comme sur le dessin : PK (clé primaire), FK (colonne d'une
 * relationship), UK (clé unique). */
function fieldKeys(domain: DomainDetail, dataset: DomainDataset, field: string): string[] {
  const keys: string[] = []
  if (dataset.primary_key.includes(field)) keys.push('PK')
  if (domain.relationships.some((r) => r.from_dataset === dataset.name && r.from_columns.includes(field))) keys.push('FK')
  if (dataset.unique_keys.some((key) => key.includes(field))) keys.push('UK')
  return keys
}

function DatasetProperties({ domain, dataset }: { domain: DomainDetail; dataset: DomainDataset }) {
  const { t } = useTranslation()
  return (
    <div className="stack stack-tight">
      <h4 className="mono">{dataset.name}</h4>
      <div className="row">
        <span className="pill">{dataset.consultable ? t('domainDiagramConsultable') : t('domainDiagramVirtual')}</span>
        <span className="pill">{dataset.derived ? t('domainDerived') : t('domainManual')}</span>
      </div>
      {dataset.description ? <p className="small">{dataset.description}</p> : null}
      {dataset.source ? (
        <p className="muted small">
          {t('domainDiagramSource')} <span className="mono">{dataset.source}</span>
        </p>
      ) : null}
      {dataset.fields.length === 0 ? (
        <p className="muted small">{t('domainDiagramNoField')}</p>
      ) : (
        <table className="table" aria-label={t('domainFieldsOf', { name: dataset.name })}>
          <thead>
            <tr>
              <th>{t('domainDiagramField')}</th>
              <th>{t('domainDiagramType')}</th>
              <th>{t('domainDiagramKeys')}</th>
            </tr>
          </thead>
          <tbody>
            {dataset.fields.map((f) => (
              <tr key={f.name}>
                <td className="mono">{f.name}</td>
                <td>{f.datatype || <span className="muted">—</span>}</td>
                <td>{fieldKeys(domain, dataset, f.name).join(', ') || <span className="muted">—</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

function RelationshipProperties({ relationship }: { relationship: DomainRelationship }) {
  const { t } = useTranslation()
  return (
    <div className="stack stack-tight">
      <h4 className="mono">{relationship.name}</h4>
      <p className="small">
        {t('domainDiagramRelationFrom')} <span className="mono">{relationship.from_dataset}</span> ({relationship.from_columns.join(', ')})
      </p>
      <p className="small">
        {t('domainDiagramRelationTo')} <span className="mono">{relationship.to_dataset}</span> ({relationship.to_columns.join(', ')})
      </p>
    </div>
  )
}

export function DomainDiagramView({ spaceId, branchId, name, domain }: { spaceId: string; branchId: string; name: string; domain: DomainDetail }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  // Le diagramme tel que le serveur le génère maintenant ; redemandé régulièrement.
  const watched = useQuery({
    queryKey: ['domainDiagram', spaceId, branchId, name],
    queryFn: () => api.getDomainDiagram(spaceId, branchId, name),
    refetchInterval: WATCH_INTERVAL_MS,
    refetchOnWindowFocus: true,
    staleTime: 0,
  })
  // Le diagramme affiché : celui de l'ouverture, puis celui de chaque rechargement demandé.
  const [shown, setShown] = useState<DomainDiagram | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const element = useRef<UrbanClassElement | null>(null)
  const latest = watched.isFetchedAfterMount ? watched.data : undefined
  useEffect(() => {
    // À l'ouverture : la première réponse reçue pour cet écran, pas une copie gardée.
    if (shown === null && latest) setShown(latest)
  }, [shown, latest])
  const changed = shown !== null && latest !== undefined && latest.revision !== shown.revision

  const resolver = useCallback(
    (reference: ClassReference) => api.getDomainDiagramSchema(spaceId, branchId, name, reference.cle),
    [spaceId, branchId, name],
  )
  const reload = () => {
    if (!latest) return
    // Les boîtes gardent leur place : celle qu'elles ont à l'écran en ce moment.
    const extend = element.current ? withCurrentPositions(element.current, latest.extend) : latest.extend
    setShown({ ...latest, extend })
    setSelected(null)
    // Les propriétés affichées à côté viennent du domaine : relu lui aussi.
    void queryClient.invalidateQueries({ queryKey: ['domain', spaceId, branchId, name] })
  }
  const onSelect = (items: ClassItem[]) => {
    // Un attribut (`<boîte>#<rang>`) montre son dataset.
    const id = items[0]?.id
    setSelected(id ? id.split('#')[0] : null)
  }

  const selection: Selection = (() => {
    if (!shown || selected === null) return null
    const entity = shown.entities.find((e) => e.id === selected)
    const dataset = entity ? domain.datasets.find((d) => d.name === entity.dataset) : undefined
    if (dataset) return { kind: 'dataset', dataset }
    const relation = shown.relations.find((r) => r.id === selected)
    const relationship = relation ? domain.relationships.find((r) => r.name === relation.relationship) : undefined
    return relationship ? { kind: 'relationship', relationship } : null
  })()

  if (watched.error && !shown) return <ErrorList messages={errorMessages(t, watched.error)} />
  if (!shown) return <p className="muted">{t('loading')}</p>
  if (shown.entities.length === 0 && !changed) {
    return (
      <div className="empty-note">
        {t('domainDiagramEmpty')} <Link to="/curation">{t('domainGoCuration')}</Link>
      </div>
    )
  }
  return (
    <div className="stack stack-tight">
      {changed ? (
        <div className="banner row" role="status">
          <span>{t('domainDiagramChanged')}</span>
          <button type="button" className="btn btn-sm btn-primary" onClick={reload}>
            {t('domainDiagramReload')}
          </button>
        </div>
      ) : null}
      {shown.skipped.length > 0 ? (
        <p className="banner" role="status">
          {t('domainDiagramSkipped', { count: shown.skipped.length, names: shown.skipped.join(', ') })}
        </p>
      ) : null}
      <div className="domain-diagram">
        <section className="panel domain-diagram-canvas">
          <ClassDiagram
            mermaid={shown.mermaid}
            extend={shown.extend}
            version={shown.revision}
            label={t('domainDiagram')}
            readOnly
            resolver={resolver}
            onSelect={onSelect}
            onReady={(created) => {
              element.current = created
            }}
          />
        </section>
        <aside className="panel stack stack-tight domain-diagram-props" aria-label={t('domainDiagramProperties')}>
          <h3>{t('domainDiagramProperties')}</h3>
          {selection === null ? <p className="muted small">{t('domainDiagramSelectHint')}</p> : null}
          {selection?.kind === 'dataset' ? <DatasetProperties domain={domain} dataset={selection.dataset} /> : null}
          {selection?.kind === 'relationship' ? <RelationshipProperties relationship={selection.relationship} /> : null}
        </aside>
      </div>
    </div>
  )
}
