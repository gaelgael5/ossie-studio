import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '../apiClient'
import type {
  CartoCitingObject,
  CartoContractLink,
  CartoDatasetLink,
  CartoDocumentLink,
  CartoObjectLinks,
  CartoObjectLinksBody,
  CartoRef,
} from '../apiClient'
import { FlowContractsEditor } from '../contrats/FlowContractsControl'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { errorMessages } from '../errors'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { DOCUMENTATION_QUERY, documentationDocPath } from '../documentation/paths'
import { cartoObjectPath } from './ObjectsTab'

// Liens d'un objet vers un contrat, un dataset ou une page de l'espace Documentation (epic
// 59fd0084, ticket 0318d40d). Gael, 14/12/2026 : « Je suis dans un flux. Je voudrais
// accrocher un contrat. Et je voudrais que ce soit possible même si l'objet est verrouillé. »
// Les liens sont rangés hors du fichier de l'objet : ces sections restent modifiables sur
// un objet verrouillé, avec le seul droit d'écrire la cartographie. Une section par sorte
// que le type permet ; une sorte décochée depuis garde ses liens, affichés et retirables.

export const OBJECT_LINKS_KEY = 'carto-object-links'

type Kind = 'contrat' | 'dataset' | 'documentation'

/** Un lien de contrat sans la marque « cassé » que la lecture lui ajoute. */
function withoutBroken(link: CartoObjectLinks['contrats'][number]): CartoContractLink {
  const copy: Partial<typeof link> = { ...link }
  delete copy.broken
  return copy as CartoContractLink
}

function body(links: CartoObjectLinks): CartoObjectLinksBody {
  // Ce qui part au serveur : les entrées telles qu'écrites, sans ce que la lecture ajoute.
  return {
    contrats: links.contrats.map(withoutBroken),
    datasets: links.datasets.map(({ domaine, dataset }) => ({ domaine, dataset })),
    documentation: links.documentation.map(({ document }) => ({ document })),
  }
}

/** Une réponse à qui manque une partie (serveur plus ancien que l'écran pendant une
 *  livraison) se lit comme « rien de permis, rien de posé » : la fiche ne casse pas. */
function complete(read: Partial<CartoObjectLinks>): CartoObjectLinks {
  return {
    allowed: { contrat: false, dataset: false, documentation: false, ...read.allowed },
    contrats: read.contrats ?? [],
    datasets: read.datasets ?? [],
    documentation: read.documentation ?? [],
  }
}

function brokenText(t: (key: string, options?: Record<string, unknown>) => string, code: string, detail: string): string {
  return t(`cartoProblem_${code}`, { detail, defaultValue: code })
}

export function ObjectLinksSection({
  spaceId,
  branchId,
  objectRef,
  readOnly,
  locked,
}: {
  spaceId: string
  branchId: string
  objectRef: CartoRef
  /** Pas le droit d'écrire la cartographie : ni retrait ni ajout. */
  readOnly: boolean
  /** L'objet est verrouillé : les liens restent modifiables, la fiche le dit. */
  locked: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const key = [OBJECT_LINKS_KEY, spaceId, branchId, objectRef]
  const current = useQuery({ queryKey: key, queryFn: () => api.getCartoObjectLinks(spaceId, branchId, objectRef) })
  const save = useMutation({
    mutationFn: (next: CartoObjectLinksBody) => api.saveCartoObjectLinks(spaceId, branchId, objectRef, next),
    onSuccess: async (saved) => {
      queryClient.setQueryData(key, saved)
      await Promise.all(['carto-object', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
    },
  })
  if (!current.data) {
    return current.error ? <ErrorList messages={errorMessages(t, current.error)} /> : null
  }
  const links = complete(current.data)
  const shown = (kind: Kind, count: number) => links.allowed[kind] || count > 0
  const kinds = {
    contrat: shown('contrat', links.contrats.length),
    dataset: shown('dataset', links.datasets.length),
    documentation: shown('documentation', links.documentation.length),
  }
  // Critère 1 : un type sans case cochée (et sans lien posé) n'affiche aucune section.
  if (!kinds.contrat && !kinds.dataset && !kinds.documentation) return null
  const write = (patch: Partial<CartoObjectLinksBody>) => save.mutate({ ...body(links), ...patch })
  const editable = !readOnly && !save.isPending
  const notAllowed = (kind: Kind) =>
    links.allowed[kind] ? null : <p className="muted small">{t('cartoObjectLinksNotAllowed')}</p>
  return (
    <section className="panel carto-section stack stack-tight" aria-label={t('cartoObjectLinksTitle')}>
      <h2 className="panel-label">{t('cartoObjectLinksTitle')}</h2>
      {locked && !readOnly ? <p className="muted small">{t('cartoObjectLinksLockedNote')}</p> : null}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {kinds.contrat ? (
        <div className="stack stack-tight" role="group" aria-label={t('cartoObjectLinksContracts')}>
          <h3 className="carto-detail-title">{t('cartoObjectLinksContracts')}</h3>
          {notAllowed('contrat')}
          <FlowContractsEditor
            value={links.contrats.map(withoutBroken)}
            editable={editable}
            onChange={(next) => write({ contrats: (next ?? []) as CartoContractLink[] })}
          />
          <BrokenList
            items={links.contrats.filter((c) => c.broken).map((c) => brokenText(t, c.broken, [c.contrat, c.operation, c.fichier, c.schema, c.version].filter(Boolean).join(' · ')))}
          />
        </div>
      ) : null}
      {kinds.dataset ? (
        <div className="stack stack-tight" role="group" aria-label={t('cartoObjectLinksDatasets')}>
          <h3 className="carto-detail-title">{t('cartoObjectLinksDatasets')}</h3>
          {notAllowed('dataset')}
          <DatasetLinks
            spaceId={spaceId}
            branchId={branchId}
            links={links.datasets}
            editable={editable}
            canAdd={links.allowed.dataset}
            busy={save.isPending}
            onChange={(datasets) => write({ datasets })}
          />
        </div>
      ) : null}
      {kinds.documentation ? (
        <div className="stack stack-tight" role="group" aria-label={t('cartoObjectLinksDocuments')}>
          <h3 className="carto-detail-title">{t('cartoObjectLinksDocuments')}</h3>
          {notAllowed('documentation')}
          <DocumentLinks
            spaceId={spaceId}
            branchId={branchId}
            links={links.documentation}
            editable={editable}
            canAdd={links.allowed.documentation}
            busy={save.isPending}
            onChange={(documentation) => write({ documentation })}
          />
        </div>
      ) : null}
    </section>
  )
}

function BrokenList({ items }: { items: string[] }) {
  if (items.length === 0) return null
  return (
    <ul className="carto-model-warn">
      {items.map((text) => (
        <li key={text}>{text}</li>
      ))}
    </ul>
  )
}

function DatasetLinks({
  spaceId,
  branchId,
  links,
  editable,
  canAdd,
  busy,
  onChange,
}: {
  spaceId: string
  branchId: string
  links: (CartoDatasetLink & { broken: string })[]
  editable: boolean
  canAdd: boolean
  busy: boolean
  onChange: (next: CartoDatasetLink[]) => void
}) {
  const { t } = useTranslation()
  const [domain, setDomain] = useState('')
  const [dataset, setDataset] = useState('')
  const domains = useQuery({
    queryKey: ['domains', spaceId, branchId],
    queryFn: () => api.listDomains(spaceId, branchId),
    enabled: editable && canAdd,
  })
  const detail = useQuery({
    queryKey: ['domain', spaceId, branchId, domain],
    queryFn: () => api.getDomain(spaceId, branchId, domain),
    enabled: editable && canAdd && domain !== '',
  })
  const plain = links.map(({ domaine, dataset: name }) => ({ domaine, dataset: name }))
  const taken = (name: string) => plain.some((l) => l.domaine === domain && l.dataset === name)
  return (
    <>
      {links.length === 0 ? <p className="muted">{t('cartoObjectLinkDatasetsNone')}</p> : null}
      {links.length > 0 ? (
        <ul className="list-plain stack stack-tight">
          {links.map((l, index) => (
            <li key={`${l.domaine}/${l.dataset}`} className="row">
              <Link to={`/domaines/${encodeURIComponent(l.domaine)}`}>
                {l.domaine} · {l.dataset}
              </Link>
              {l.broken ? <span className="badge badge-warn">{brokenText(t, l.broken, `${l.domaine} · ${l.dataset}`)}</span> : null}
              {editable ? (
                <button
                  type="button"
                  className="btn-link small"
                  aria-label={t('cartoObjectLinkRemove', { name: `${l.domaine} · ${l.dataset}` })}
                  onClick={() => onChange(plain.filter((_, i) => i !== index))}
                >
                  ×
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {editable && canAdd ? (
        <div className="row">
          <select
            className="select"
            aria-label={t('cartoObjectLinkDomain')}
            value={domain}
            onChange={(e) => {
              setDomain(e.target.value)
              setDataset('')
            }}
          >
            <option value="">{t('cartoObjectLinkDomainNone')}</option>
            {(domains.data?.domains ?? []).map((d) => (
              <option key={d.name} value={d.name}>
                {d.label || d.name}
              </option>
            ))}
          </select>
          <select
            className="select"
            aria-label={t('cartoObjectLinkDatasetChoose')}
            value={dataset}
            disabled={domain === ''}
            onChange={(e) => setDataset(e.target.value)}
          >
            <option value="">{t('cartoObjectLinkDatasetNone')}</option>
            {(detail.data?.datasets ?? [])
              .filter((d) => !taken(d.name))
              .map((d) => (
                <option key={d.name} value={d.name}>
                  {d.name}
                </option>
              ))}
          </select>
          <BusyButton
            type="button"
            className="btn btn-sm"
            busy={busy}
            busyText={t('refSaveBusy')}
            disabled={!domain || !dataset}
            onClick={() => {
              onChange([...plain, { domaine: domain, dataset }])
              setDataset('')
            }}
          >
            {t('cartoObjectLinkAdd')}
          </BusyButton>
        </div>
      ) : null}
    </>
  )
}

function DocumentLinks({
  spaceId,
  branchId,
  links,
  editable,
  canAdd,
  busy,
  onChange,
}: {
  spaceId: string
  branchId: string
  links: (CartoDocumentLink & { title: string; broken: string })[]
  editable: boolean
  canAdd: boolean
  busy: boolean
  onChange: (next: CartoDocumentLink[]) => void
}) {
  const { t } = useTranslation()
  const [chosen, setChosen] = useState('')
  const tree = useQuery({
    queryKey: [DOCUMENTATION_QUERY, spaceId, branchId],
    queryFn: () => api.getDocumentationTree(spaceId, branchId),
    enabled: editable && canAdd,
  })
  const plain = links.map(({ document }) => ({ document }))
  const choices = (tree.data?.documents ?? []).filter((d) => !plain.some((l) => l.document === d.id))
  return (
    <>
      {links.length === 0 ? <p className="muted">{t('cartoObjectLinkDocumentsNone')}</p> : null}
      {links.length > 0 ? (
        <ul className="list-plain stack stack-tight">
          {links.map((l, index) => (
            <li key={l.document} className="row">
              <Link to={documentationDocPath(l.document)}>{l.title || l.document}</Link>
              <span className="muted small mono">{l.document}</span>
              {l.broken ? <span className="badge badge-warn">{brokenText(t, l.broken, l.document)}</span> : null}
              {editable ? (
                <button
                  type="button"
                  className="btn-link small"
                  aria-label={t('cartoObjectLinkRemove', { name: l.title || l.document })}
                  onClick={() => onChange(plain.filter((_, i) => i !== index))}
                >
                  ×
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {editable && canAdd ? (
        <div className="row">
          <select className="select" aria-label={t('cartoObjectLinkDocumentChoose')} value={chosen} onChange={(e) => setChosen(e.target.value)}>
            <option value="">{t('cartoObjectLinkDocumentNone')}</option>
            {choices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.title} ({d.id})
              </option>
            ))}
          </select>
          <BusyButton
            type="button"
            className="btn btn-sm"
            busy={busy}
            busyText={t('refSaveBusy')}
            disabled={!chosen}
            onClick={() => {
              onChange([...plain, { document: chosen }])
              setChosen('')
            }}
          >
            {t('cartoObjectLinkAdd')}
          </BusyButton>
        </div>
      ) : null}
    </>
  )
}

/** Les objets de la cartographie qui citent une cible, sur la page de la cible (critère 7).
 *  Rien sans le droit de lire la cartographie, ni quand personne ne la cite. */
export function CitingCartoObjects({ objects }: { objects: CartoCitingObject[] }) {
  const { t } = useTranslation()
  if (objects.length === 0) return null
  return (
    <div className="small">
      {t('cartoCitingObjects', { count: objects.length })}{' '}
      {objects.map((o, i) => (
        <span key={o.ref}>
          {i > 0 ? ', ' : ''}
          <Link to={cartoObjectPath(o.ref)} title={o.type_title}>
            {o.name || o.key}
          </Link>
        </span>
      ))}
    </div>
  )
}

// La lecture se décide dans l'espace de la page, pas sur l'union des espaces : lisible
// ailleurs seulement, la requête finirait en 403.
function useCartoReadable(spaceId: string): boolean {
  return useSpaceCapabilities(spaceId).can('cartographie:read')
}

/** Les objets qui citent les datasets d'un domaine, par dataset : une lecture par domaine. */
export function useDomainCitingObjects(spaceId: string, branchId: string, domain: string): (dataset: string) => CartoCitingObject[] {
  const allowed = useCartoReadable(spaceId)
  const citing = useQuery({
    queryKey: [OBJECT_LINKS_KEY, 'domain', spaceId, branchId, domain],
    queryFn: () => api.getCartoObjectsCitingDomain(spaceId, branchId, domain),
    enabled: allowed,
  })
  const list = allowed ? (citing.data?.objects ?? []) : []
  return (dataset) => list.filter((o) => o.datasets.includes(dataset))
}

/** Les objets qui citent une page de l'espace Documentation. */
export function CitingDocumentObjects({ spaceId, branchId, document }: { spaceId: string; branchId: string; document: string }) {
  const allowed = useCartoReadable(spaceId)
  const citing = useQuery({
    queryKey: [OBJECT_LINKS_KEY, 'document', spaceId, branchId, document],
    queryFn: () => api.getCartoObjectsCitingDocument(spaceId, branchId, document),
    enabled: allowed,
  })
  return <CitingCartoObjects objects={allowed ? (citing.data?.objects ?? []) : []} />
}
