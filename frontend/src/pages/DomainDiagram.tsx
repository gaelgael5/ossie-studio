import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { DiagramEntity, DiagramPositions, DiagramRelation, DomainDataset, DomainDetail, DomainDiagram, DomainRelationship } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ClassDiagram, withCurrentPositions } from '../components/ClassDiagram'
import { ErrorList } from '../components/ErrorList'
import { refreshAfterDraftWrite } from '../draftRefresh'
import { useSaveShortcut, useUnsaved } from '../referentiels/unsaved'
import { ExposeButton } from '../snapshots/ExposeButton'
import { classDiagramKey, datasetSchemaResolver } from '../snapshots/snapshotSources'
import type { ClassDiagramTarget } from '../snapshots/snapshotSources'
import type { ClassConnectDetail, ClassItem, ClassRequestDetail, UrbanClassElement } from '../urbanClass'
import { RelationshipForm } from './DomainLinks'
import type { RelationshipEnds } from './DomainLinks'

// Diagrammes entité-relation de datasets (tickets docflow ca36a0b8, 5d908702, 947f7416 et
// 579e0064, epic dfd37035). Le domaine fait foi : le texte est généré par le serveur à
// chaque ouverture, il n'est jamais stocké, et le diagramme n'est qu'une vue. Les entités
// sont « par référence » : leurs colonnes viennent du dataset au moment du chargement. Une
// relation (lien par colonnes de clé) est en trait plein, une référence Ossie en pointillé
// (décision 8 de l'epic) ; le panneau Propriétés dit laquelle on a cliquée.
//
// Pendant que le diagramme est ouvert, la page redemande le diagramme au serveur et compare
// son empreinte (`revision`) à celle du dessin affiché : dès qu'un dataset, un champ ou un
// lien a changé ailleurs, un bandeau le dit et propose de recharger. Recharger redessine
// depuis le domaine, les boîtes restant à leur place.
//
// Mise en page (ticket 2edcc93e) : avec le droit de modifier les diagrammes de classes, les
// boîtes se déplacent. urban-class 1.1.0 applique le mode où l'hôte tient la structure : le
// dessin ne change que la place des boîtes, toute autre tentative (Suppr, renommage…) est
// refusée par `ClassDiagram`. Les places s'enregistrent par un bouton, comme dans les
// éditeurs ArchiMate et BPMN (plutôt qu'à chaque glisser : un seul passage au brouillon, et
// la garde des modifications non enregistrées s'applique), sous la clé de rangement de
// chaque boîte (`DiagramEntity.place`). Seul le fichier de mise en page du diagramme change
// (ticket 05744921). Sans le droit : lecture seule, rien à enregistrer.
//
// Relations du domaine (ticket 9493835b) : avec le droit de modifier les domaines, le
// diagramme du domaine écrit ses relations par le formulaire de l'onglet des datasets
// (`RelationshipForm`). Tracer un lien d'une boîte A vers une boîte B l'ouvre prérempli
// (A côté plusieurs, comme `from`) ; un double-clic sur une relation, ou « Modifier » dans
// ses propriétés, l'ouvre en modification ; Suppr (demande `remove` du composant) ou
// « Retirer » demandent confirmation puis retirent la relation du domaine. Chaque écriture
// est suivie d'un rechargement du diagramme, les boîtes gardant leur place à l'écran. Le
// composant n'exécute rien lui-même (`apply()` jamais appelé) ; toute autre demande de
// structure est refusée avec un renvoi à la curation et à la fiche du dataset.

/** Délai entre deux vérifications de l'empreinte, onglet visible. */
const WATCH_INTERVAL_MS = 15_000

/** Les paramètres de l'adresse qui désignent le diagramme ouvert (`DomainDiagrams`) : en
 * changer avec une mise en page non enregistrée, c'est la quitter. */
const LEAVE_PARAMS = ['vue', 'dataset', 'diagramme'] as const

/** Les places des boîtes à l'écran, par clé de rangement, en entiers. Une boîte sans clé
 * n'est pas rangée. */
export function layoutOf(element: UrbanClassElement, entities: DiagramEntity[]): DiagramPositions {
  const boxes = new Map(element.getModel().boxes.map((box) => [box.id, box.position]))
  const positions: DiagramPositions = {}
  for (const entity of entities) {
    const place = boxes.get(entity.id)
    if (entity.place && place) positions[entity.place] = { x: Math.round(place.x), y: Math.round(place.y) }
  }
  return positions
}

/** Le domaine d'une clé de dataset (`<domaine>/<dataset>`). */
export function keyDomain(key: string): string {
  return key.split('/')[0]
}

/** Le nom du dataset d'une clé de dataset. */
export function keyDataset(key: string): string {
  return key.slice(key.indexOf('/') + 1)
}

function useDomainDetail(spaceId: string, branchId: string, name: string | null) {
  return useQuery({
    queryKey: ['domain', spaceId, branchId, name],
    queryFn: () => api.getDomain(spaceId, branchId, name ?? ''),
    enabled: name !== null,
  })
}

/** Clés d'un champ, comme sur le dessin : PK (clé primaire), FK (colonne d'une
 * relationship), UK (clé unique). */
function fieldKeys(domain: DomainDetail, dataset: DomainDataset, field: string): string[] {
  const keys: string[] = []
  if (dataset.primary_key.includes(field)) keys.push('PK')
  if (domain.relationships.some((r) => r.from_dataset === dataset.name && r.from_columns.includes(field))) keys.push('FK')
  if (dataset.unique_keys.some((key) => key.includes(field))) keys.push('UK')
  return keys
}

function DomainPill({ name }: { name: string }) {
  const { t } = useTranslation()
  return <span className="pill pill-domain" title={t('domainDiagramDomainOf', { name })}>{name}</span>
}

function DatasetProperties({ domain, dataset, home }: { domain: DomainDetail; dataset: DomainDataset; home: string }) {
  const { t } = useTranslation()
  return (
    <div className="stack stack-tight">
      <h4 className="mono">{dataset.name}</h4>
      <div className="row">
        {domain.name !== home ? <DomainPill name={domain.name} /> : null}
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

function EntityProperties({ spaceId, branchId, entity, home }: { spaceId: string; branchId: string; entity: DiagramEntity; home: string }) {
  const { t } = useTranslation()
  const detail = useDomainDetail(spaceId, branchId, entity.found ? entity.domain : null)
  const dataset = detail.data?.datasets.find((d) => d.name === entity.dataset)
  if (!entity.found || (detail.data && !dataset)) {
    return (
      <div className="stack stack-tight">
        <h4 className="mono">{entity.dataset}</h4>
        <p className="banner" role="status">
          {t('domainDiagramMissing', { name: entity.dataset, domain: entity.domain })}
        </p>
      </div>
    )
  }
  if (detail.error) return <ErrorList messages={errorMessages(t, detail.error)} />
  if (!detail.data || !dataset) return <p className="muted small">{t('loading')}</p>
  return <DatasetProperties domain={detail.data} dataset={dataset} home={home} />
}

function End({ value, home }: { value: string; home: string }) {
  return (
    <>
      <span className="mono">{keyDataset(value)}</span>
      {keyDomain(value) !== home ? (
        <>
          {' '}
          <DomainPill name={keyDomain(value)} />
        </>
      ) : null}
    </>
  )
}

function RelationProperties({
  spaceId,
  branchId,
  relation,
  home,
  onEdit,
  onRemove,
}: {
  spaceId: string
  branchId: string
  relation: DiagramRelation
  home: string
  /** Présents : la relation se modifie et se retire d'ici (9493835b). */
  onEdit?: (relationship: DomainRelationship) => void
  onRemove?: (relationship: DomainRelationship) => void
}) {
  const { t } = useTranslation()
  const detail = useDomainDetail(spaceId, branchId, relation.kind === 'link' ? null : relation.domain)
  const relationship = relation.kind === 'relationship' ? detail.data?.relationships.find((r) => r.name === relation.name) : undefined
  const reference = relation.kind === 'reference' ? detail.data?.references.find((r) => r.name === relation.name) : undefined
  const kindLabel = {
    relationship: t('domainDiagramKindRelationship'),
    reference: t('domainDiagramKindReference'),
    link: t('domainDiagramKindLink'),
  }[relation.kind]
  return (
    <div className="stack stack-tight">
      <h4 className="mono">{relation.name || t('domainDiagramLinkNoLabel')}</h4>
      <div className="row">
        <span className="pill">{kindLabel}</span>
      </div>
      <p className="small">
        {t('domainDiagramRelationFrom')} <End value={relation.from} home={home} />
        {relationship ? ` (${relationship.from_columns.join(', ')})` : null}
        {reference ? (
          <>
            {' '}
            {t('domainDiagramReferenceField')} <span className="mono">{reference.field}</span>
          </>
        ) : null}
      </p>
      <p className="small">
        {t('domainDiagramRelationTo')} <End value={relation.to} home={home} />
        {relationship ? ` (${relationship.to_columns.join(', ')})` : null}
      </p>
      {reference ? (
        <p className="muted small">
          {t('domainDiagramReferenceKind', { kind: reference.kind, cardinality: reference.cardinality || '—' })}
        </p>
      ) : null}
      <p className="muted small">
        {relation.kind === 'link' ? t('domainDiagramLinkHint') : t('domainDiagramDomainLinkHint')}
      </p>
      {relationship && (onEdit || onRemove) ? (
        <div className="row">
          {onEdit ? (
            <button type="button" className="btn btn-sm" aria-label={t('domainRelEdit', { name: relationship.name })} onClick={() => onEdit(relationship)}>
              {t('domainDiagramRelEdit')}
            </button>
          ) : null}
          {onRemove ? (
            <button type="button" className="btn btn-sm" aria-label={t('domainDiagramRelRemoveNamed', { name: relationship.name })} onClick={() => onRemove(relationship)}>
              {t('domainDiagramRelRemove')}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

interface ModelDiagramProps {
  spaceId: string
  branchId: string
  /** Le domaine de la page : une boîte d'un autre domaine porte le nom du sien. */
  home: string
  queryKey: readonly unknown[]
  fetch: () => Promise<DomainDiagram>
  label: string
  /** Affiché quand le diagramme n'a aucune boîte. */
  empty: ReactNode
  /** Change quand la page a elle-même modifié ce que montre le diagramme : le dessin repart
   *  de la dernière réponse, sans bandeau « le modèle a changé ». */
  resetKey?: string | number
  /** Range la mise en page (places par clé de rangement). Présent : les boîtes se
   *  déplacent et un bouton enregistre ; absent : lecture seule. */
  saveLayout?: (positions: DiagramPositions) => Promise<unknown>
  /** Le diagramme tel qu'il s'expose sur un site tiers (ticket 91a40b5e) : « Exposer sur un
   *  site tiers » et la liste de ses clichés, comme pour les autres diagrammes. `name` : le
   *  nom du diagramme dans la liste et le cadre. */
  expose?: { target: ClassDiagramTarget; name: string }
  /** Les relations du domaine `home` se créent, se modifient et se retirent depuis le
   *  dessin (ticket 9493835b) ; absent : le dessin n'en change aucune. */
  editRelations?: boolean
}

/** Le formulaire de relation ouvert depuis le dessin : une nouvelle (bouts préremplis) ou
 * une existante. */
type RelationEditing = { current: null; ends: RelationshipEnds } | { current: DomainRelationship }

/** Un diagramme de datasets, avec son panneau Propriétés : le diagramme d'un domaine, celui
 * d'un dataset et ses voisins, et les diagrammes ajoutés passent tous par ici. */
export function ModelDiagramView({ spaceId, branchId, home, queryKey, fetch, label, empty, resetKey, saveLayout, expose, editRelations = false }: ModelDiagramProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  // Le diagramme tel que le serveur le génère maintenant ; redemandé régulièrement.
  const watched = useQuery({
    queryKey,
    queryFn: fetch,
    refetchInterval: WATCH_INTERVAL_MS,
    refetchOnWindowFocus: true,
    staleTime: 0,
  })
  // Le diagramme affiché : celui de l'ouverture, puis celui de chaque rechargement demandé.
  const [shown, setShown] = useState<DomainDiagram | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const element = useRef<UrbanClassElement | null>(null)
  const latest = watched.isFetchedAfterMount ? watched.data : undefined
  const reset = useRef(resetKey)
  useEffect(() => {
    if (reset.current === resetKey) return
    reset.current = resetKey
    const data = watched.data
    // Les boîtes restent à leur place à l'écran : une place pas encore enregistrée n'est pas
    // perdue par un geste de la page (2edcc93e).
    setShown(data && element.current ? { ...data, extend: withCurrentPositions(element.current, data.extend) } : (data ?? null))
  }, [resetKey, watched.data])
  useEffect(() => {
    // À l'ouverture : la première réponse reçue pour cet écran, pas une copie gardée.
    if (shown === null && latest) setShown(latest)
  }, [shown, latest])
  const changed = shown !== null && latest !== undefined && latest.revision !== shown.revision

  // Mise en page (2edcc93e) : modifiée dès qu'une boîte a bougé, jusqu'à l'enregistrement.
  const editable = saveLayout !== undefined
  const [moved, setMoved] = useState(false)
  // Nombre de déplacements : un déplacement fait pendant l'enregistrement reste à enregistrer.
  const moves = useRef(0)
  const save = useMutation({
    mutationFn: async () => {
      const current = element.current
      if (!saveLayout || !current || !shown) return moves.current
      const at = moves.current
      await saveLayout(layoutOf(current, shown.entities))
      return at
    },
    onSuccess: (at) => {
      if (at === moves.current) setMoved(false)
      void refreshAfterDraftWrite(queryClient, [String(queryKey[0])])
    },
  })
  const dirty = editable && moved
  const unsavedId = `layout:${JSON.stringify(queryKey)}`
  useUnsaved(unsavedId, { label, dirty, saveable: true, leaveParams: LEAVE_PARAMS }, () => save.mutateAsync())
  useSaveShortcut(() => unsavedId)

  // Le schéma d'un dataset se demande à son domaine : un diagramme ajouté montre aussi des
  // datasets d'autres domaines (ticket 579e0064). Le même délégué dessine un cliché (91a40b5e).
  const resolver = useMemo(() => datasetSchemaResolver(spaceId, branchId, home), [spaceId, branchId, home])
  const reload = () => {
    if (!latest) return
    // Les boîtes gardent leur place : celle qu'elles ont à l'écran en ce moment.
    const extend = element.current ? withCurrentPositions(element.current, latest.extend) : latest.extend
    setShown({ ...latest, extend })
    setSelected(null)
    // Les propriétés affichées à côté viennent des domaines : relus eux aussi.
    void queryClient.invalidateQueries({ queryKey: ['domain', spaceId, branchId] })
  }
  const onSelect = (items: ClassItem[]) => {
    // Un attribut (`<boîte>#<rang>`) montre son dataset.
    const id = items[0]?.id
    setSelected(id ? id.split('#')[0] : null)
  }

  // Relations du domaine (9493835b) : le domaine lu pour le formulaire, le formulaire ouvert,
  // la relation à retirer en attente de confirmation, et ce qui est dit d'un lien refusé.
  const domain = useDomainDetail(spaceId, branchId, editRelations ? home : null)
  const [editing, setEditing] = useState<RelationEditing | null>(null)
  const [removing, setRemoving] = useState<DomainRelationship | null>(null)
  const [refusedLink, setRefusedLink] = useState<string | null>(null)
  /** Redessine depuis le domaine écrit, les boîtes gardant leur place à l'écran. */
  const redraw = async () => {
    const fresh = (await watched.refetch()).data
    if (!fresh) return
    const extend = element.current ? withCurrentPositions(element.current, fresh.extend) : fresh.extend
    setShown({ ...fresh, extend })
    setSelected(null)
  }
  /** La relation du domaine dessinée sous cet identifiant ; undefined pour une boîte, une
   *  référence, un lien propre au diagramme ou une relation d'un autre domaine. */
  const relationshipOf = (id: string): DomainRelationship | undefined => {
    const drawn = shown?.relations.find((r) => r.id === id)
    if (!drawn || drawn.kind !== 'relationship' || drawn.domain !== home) return undefined
    return domain.data?.relationships.find((r) => r.name === drawn.name)
  }
  const onConnect = (link: ClassConnectDetail) => {
    if (!editRelations || !domain.data) return
    const ofHome = (id: string) => shown?.entities.find((e) => e.id === id && e.found && e.domain === home)
    const from = ofHome(link.from)
    const to = ofHome(link.to)
    if (!from || !to) {
      // Une relation relie deux datasets du même domaine : une boîte d'un autre domaine (ou
      // introuvable) n'en est pas un bout.
      const away = from ? link.to : link.from
      const name = shown?.entities.find((e) => e.id === away)?.dataset ?? away
      setRefusedLink(t('domainDiagramRelOtherDomain', { domain: home, name }))
      return
    }
    setRefusedLink(null)
    setRemoving(null)
    setEditing({ current: null, ends: { from_dataset: from.dataset, to_dataset: to.dataset } })
  }
  const onRequest = (request: ClassRequestDetail): boolean => {
    if (!editRelations || request.action !== 'remove') return false
    const ids = request.args.ids
    if (!Array.isArray(ids) || ids.length !== 1 || typeof ids[0] !== 'string') return false
    const found = relationshipOf(ids[0])
    if (!found) return false
    setEditing(null)
    setRemoving(found)
    return true
  }
  const openRelation = (id: string) => {
    const found = editRelations ? relationshipOf(id) : undefined
    if (!found) return
    setRemoving(null)
    setEditing({ current: found })
  }
  const remove = useMutation({
    mutationFn: (name: string) => api.deleteDomainRelationship(spaceId, branchId, home, name),
    onSuccess: async () => {
      setRemoving(null)
      await refreshAfterDraftWrite(queryClient, ['domain'])
      await redraw()
    },
  })

  const entity = shown?.entities.find((e) => e.id === selected)
  const relation = entity ? undefined : shown?.relations.find((r) => r.id === selected)

  if (watched.error && !shown) return <ErrorList messages={errorMessages(t, watched.error)} />
  if (!shown) return <p className="muted">{t('loading')}</p>
  if (shown.entities.length === 0 && !changed) return <div className="empty-note">{empty}</div>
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
      {editable || expose ? (
        <div className="row">
          {editable ? (
            <>
              <BusyButton
                type="button"
                className="btn btn-sm btn-primary"
                busy={save.isPending}
                busyText={t('domainDiagramLayoutSaving')}
                disabled={!dirty}
                onClick={() => save.mutate()}
              >
                {t('domainDiagramLayoutSave')}
              </BusyButton>
              {dirty ? <span className="badge badge-warn">{t('domainDiagramLayoutChanged')}</span> : <span className="muted small">{t('domainDiagramLayoutHint')}</span>}
            </>
          ) : null}
          {/* Exposer sur un site tiers (ticket 91a40b5e) : un cliché de la version publiée. */}
          {expose ? (
            <span className="row domain-diagram-expose">
              <ExposeButton spaceId={spaceId} branchId={branchId} genre="classes" docKey={classDiagramKey(expose.target)} name={expose.name} />
            </span>
          ) : null}
        </div>
      ) : null}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {refusedLink ? (
        <p className="banner" role="status">
          {refusedLink}
        </p>
      ) : null}
      {editing && domain.data ? (
        <RelationshipForm
          key={editing.current ? `edit:${editing.current.name}` : `new:${editing.ends.from_dataset}>${editing.ends.to_dataset}`}
          spaceId={spaceId}
          branchId={branchId}
          domain={domain.data}
          current={editing.current}
          initial={editing.current ? undefined : editing.ends}
          onDone={(saved) => {
            setEditing(null)
            if (saved) void redraw()
          }}
        />
      ) : null}
      {removing ? (
        <div className="banner row" role="alertdialog" aria-label={t('domainDiagramRelRemoveNamed', { name: removing.name })}>
          <span>{t('domainDiagramRelRemoveConfirm', { name: removing.name })}</span>
          <button type="button" className="btn btn-sm" onClick={() => setRemoving(null)}>
            {t('cancelEdit')}
          </button>
          <BusyButton type="button" className="btn btn-sm btn-primary" busy={remove.isPending} busyText={t('domainDiagramRelRemoving')} onClick={() => remove.mutate(removing.name)}>
            {t('domainDiagramRelRemoveAction')}
          </BusyButton>
        </div>
      ) : null}
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <div className="domain-diagram">
        <section className="panel domain-diagram-canvas">
          <ClassDiagram
            mermaid={shown.mermaid}
            extend={shown.extend}
            version={shown.revision}
            label={label}
            readOnly={!editable}
            resolver={resolver}
            onSelect={onSelect}
            onChange={() => {
              if (!editable) return
              moves.current += 1
              setMoved(true)
            }}
            onReady={(created) => {
              element.current = created
            }}
            onConnect={editRelations ? onConnect : undefined}
            onRequest={editRelations ? onRequest : undefined}
            onOpen={editRelations ? openRelation : undefined}
            refusedNote={editRelations ? t('domainDiagramStructureElsewhere') : undefined}
          />
          <p className="muted small">{t('domainDiagramLegend')}</p>
        </section>
        <aside className="panel stack stack-tight domain-diagram-props" aria-label={t('domainDiagramProperties')}>
          <h3>{t('domainDiagramProperties')}</h3>
          {!entity && !relation ? <p className="muted small">{t('domainDiagramSelectHint')}</p> : null}
          {entity ? <EntityProperties spaceId={spaceId} branchId={branchId} entity={entity} home={home} /> : null}
          {relation ? (
            <RelationProperties
              spaceId={spaceId}
              branchId={branchId}
              relation={relation}
              home={home}
              onEdit={editRelations && relation.domain === home ? (found) => setEditing({ current: found }) : undefined}
              onRemove={editRelations && relation.domain === home ? setRemoving : undefined}
            />
          ) : null}
        </aside>
      </div>
    </div>
  )
}

/** Le diagramme du domaine entier (ticket ca36a0b8). `canWrite` : sa mise en page se range
 * (2edcc93e). `canEditRelations` : ses relations se tracent, se modifient et se retirent
 * depuis le dessin (9493835b). */
export function DomainDiagramView({
  spaceId,
  branchId,
  name,
  canWrite = false,
  canEditRelations = false,
}: {
  spaceId: string
  branchId: string
  name: string
  canWrite?: boolean
  canEditRelations?: boolean
}) {
  const { t } = useTranslation()
  return (
    <ModelDiagramView
      spaceId={spaceId}
      branchId={branchId}
      home={name}
      queryKey={['domainDiagram', spaceId, branchId, name]}
      fetch={() => api.getDomainDiagram(spaceId, branchId, name)}
      saveLayout={canWrite ? (positions) => api.saveDomainDiagramLayout(spaceId, branchId, name, positions) : undefined}
      label={t('domainDiagram')}
      expose={{ target: { kind: 'domain', domain: name }, name: t('domainDiagramSnapshotName', { name }) }}
      editRelations={canEditRelations}
      empty={
        <>
          {t('domainDiagramEmpty')} <Link to="/curation">{t('domainGoCuration')}</Link>
        </>
      }
    />
  )
}

/** Le diagramme consultable depuis un dataset : lui et ses voisins directs (ticket
 * 947f7416). Un dataset qui n'est plus dans le domaine (lien périmé) : le refus du serveur
 * est dit, l'écran n'est pas vide. `canEditRelations` : ses relations se tracent, se
 * modifient et se retirent depuis le dessin, comme sur le diagramme du domaine (92480ae3) ;
 * un voisin dont le seul lien est retiré quitte le diagramme au redessin. */
export function DatasetDiagramView({
  spaceId,
  branchId,
  name,
  dataset,
  canWrite = false,
  canEditRelations = false,
}: {
  spaceId: string
  branchId: string
  name: string
  dataset: string
  canWrite?: boolean
  canEditRelations?: boolean
}) {
  const { t } = useTranslation()
  return (
    <ModelDiagramView
      spaceId={spaceId}
      branchId={branchId}
      home={name}
      queryKey={['datasetDiagram', spaceId, branchId, name, dataset]}
      fetch={() => api.getDatasetDiagram(spaceId, branchId, name, dataset)}
      saveLayout={canWrite ? (positions) => api.saveDatasetDiagramLayout(spaceId, branchId, name, dataset, positions) : undefined}
      label={t('domainDatasetDiagramOf', { name: dataset })}
      empty={t('domainDiagramEmpty')}
      expose={{ target: { kind: 'dataset', domain: name, dataset }, name: t('domainDatasetDiagramOf', { name: dataset }) }}
      editRelations={canEditRelations}
    />
  )
}
