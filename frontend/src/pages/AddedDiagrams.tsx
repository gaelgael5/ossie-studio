import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { useSearchParams } from 'react-router-dom'
import { api } from '../apiClient'
import type { AddedDiagram, AddedDiagramInput, AddedDiagramLink, AddedDiagramList, DiagramDatasetRef, DiagramPositions } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { DIAGRAM_CLASSES, DOMAIN, UPDATE, diagramKind, useKindRights } from '../kindRights'
import { UnsavedProvider } from '../referentiels/unsaved'
import { DatasetDiagramView, DomainDiagramView, ModelDiagramView } from './DomainDiagram'

// Les diagrammes d'un domaine (onglet « Diagramme » de la page du domaine) : le domaine
// entier (ticket ca36a0b8), celui d'un dataset et de ses voisins (947f7416, ouvert depuis
// la liste des datasets) et les diagrammes ajoutés au domaine (579e0064). La vue est dans
// l'adresse (`?vue=diagramme&dataset=…` ou `&diagramme=<slug>`) : elle se partage.
//
// Un diagramme ajouté ne range que les datasets choisis (du domaine et des autres
// domaines), leur position et ses liens propres ; les liens Ossie sont reconstruits à chaque
// ouverture. Tout y est en lecture seule (décision de Gael du 6 décembre 2026) : rien ne
// s'écrit dans un domaine depuis ce diagramme. Un lien propre s'ajoute par un formulaire
// (choix des deux datasets et d'un libellé) ; dans le dessin, seules les boîtes se
// déplacent (ticket 2edcc93e) et leurs places se rangent à part (`…/layout`), sans renvoyer
// le reste du document. Les trois vues partagent la garde des modifications non
// enregistrées (`UnsavedProvider`) : changer de vue avec une mise en page non enregistrée
// le demande.

/** Les messages d'erreur d'une requête, aucun quand elle n'a pas échoué. */
function failure(t: TFunction, error: unknown): string[] {
  return error ? errorMessages(t, error) : []
}

function refKey(ref: DiagramDatasetRef): string {
  return `${ref.domain}/${ref.dataset}`
}

function sameRef(a: DiagramDatasetRef, b: DiagramDatasetRef): boolean {
  return a.domain === b.domain && a.dataset === b.dataset
}

/** Le document entier à ranger, d'après ce qui est rangé : le serveur remplace tout. */
function documentOf(diagram: AddedDiagram): Required<AddedDiagramInput> {
  return {
    name: diagram.name,
    objects: diagram.objects.map((o) => ({ domain: o.domain, dataset: o.dataset, position: o.position })),
    links: diagram.links,
  }
}

function RefLabel({ value, home }: { value: DiagramDatasetRef; home: string }) {
  const { t } = useTranslation()
  return (
    <>
      <strong>{value.dataset}</strong>
      {value.domain !== home ? (
        <>
          {' '}
          <span className="pill pill-domain" title={t('domainDiagramDomainOf', { name: value.domain })}>
            {value.domain}
          </span>
        </>
      ) : null}
    </>
  )
}

function ObjectPicker({ list, chosen, home, onAdd, pending }: { list: AddedDiagramList; chosen: DiagramDatasetRef[]; home: string; onAdd: (ref: DiagramDatasetRef) => void; pending: boolean }) {
  const { t } = useTranslation()
  const [query, setQuery] = useState('')
  const wanted = query.trim().toLowerCase()
  const offered = list.datasets.filter(
    (d) =>
      !chosen.some((c) => sameRef(c, d)) &&
      (wanted === '' || d.dataset.toLowerCase().includes(wanted) || d.domain.toLowerCase().includes(wanted) || d.domain_label.toLowerCase().includes(wanted)),
  )
  return (
    <div className="stack stack-tight">
      <label className="stack stack-tight">
        <span className="small">{t('addedDiagramSearch')}</span>
        <input className="input" type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t('addedDiagramSearchPlaceholder')} />
      </label>
      {offered.length === 0 ? <p className="muted small">{t('addedDiagramNothingToAdd')}</p> : null}
      <ul className="list-plain stack stack-tight added-diagram-offer" aria-label={t('addedDiagramOffered')}>
        {offered.slice(0, 50).map((d) => (
          <li key={refKey(d)} className="row">
            <button type="button" className="btn btn-sm" disabled={pending} onClick={() => onAdd({ domain: d.domain, dataset: d.dataset })} aria-label={t('addedDiagramAddNamed', { name: d.dataset, domain: d.domain })}>
              {t('addedDiagramAdd')}
            </button>
            <RefLabel value={d} home={home} />
            {!d.consultable ? <span className="muted small">{t('domainDiagramVirtual')}</span> : null}
          </li>
        ))}
      </ul>
      {offered.length > 50 ? <p className="muted small">{t('addedDiagramMore', { count: offered.length - 50 })}</p> : null}
    </div>
  )
}

function LinkForm({ objects, home, onAdd, pending }: { objects: DiagramDatasetRef[]; home: string; onAdd: (link: AddedDiagramLink) => void; pending: boolean }) {
  const { t } = useTranslation()
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [label, setLabel] = useState('')
  const pick = (key: string) => objects.find((o) => refKey(o) === key)
  const source = pick(from)
  const target = pick(to)
  const option = (o: DiagramDatasetRef) => (
    <option key={refKey(o)} value={refKey(o)}>
      {o.domain === home ? o.dataset : `${o.dataset} (${o.domain})`}
    </option>
  )
  return (
    <form
      className="row added-diagram-link-form"
      aria-label={t('addedDiagramLinkForm')}
      onSubmit={(e) => {
        e.preventDefault()
        if (!source || !target) return
        // Un bout de lien ne nomme que son dataset (le serveur refuse tout le reste).
        onAdd({ from: { domain: source.domain, dataset: source.dataset }, to: { domain: target.domain, dataset: target.dataset }, label: label.trim() })
        setLabel('')
      }}
    >
      <label className="stack stack-tight">
        <span className="small">{t('domainDiagramRelationFrom')}</span>
        <select className="select" value={from} onChange={(e) => setFrom(e.target.value)}>
          <option value="">—</option>
          {objects.map(option)}
        </select>
      </label>
      <label className="stack stack-tight">
        <span className="small">{t('domainDiagramRelationTo')}</span>
        <select className="select" value={to} onChange={(e) => setTo(e.target.value)}>
          <option value="">—</option>
          {objects.map(option)}
        </select>
      </label>
      <label className="stack stack-tight">
        <span className="small">{t('addedDiagramLinkLabel')}</span>
        <input className="input" value={label} maxLength={200} onChange={(e) => setLabel(e.target.value)} />
      </label>
      <button type="submit" className="btn btn-sm btn-primary" disabled={pending || !source || !target}>
        {t('addedDiagramAddLink')}
      </button>
    </form>
  )
}

function AddedDiagramEditor({ spaceId, branchId, name, slug, canWrite, onRenamed, onDeleted }: { spaceId: string; branchId: string; name: string; slug: string; canWrite: boolean; onRenamed: (slug: string) => void; onDeleted: () => void }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const key = ['classDiagram', spaceId, branchId, name, slug]
  const stored = useQuery({ queryKey: key, queryFn: () => api.getClassDiagram(spaceId, branchId, name, slug) })
  const list = useQuery({ queryKey: ['classDiagrams', spaceId, branchId, name], queryFn: () => api.listClassDiagrams(spaceId, branchId, name), enabled: canWrite })
  const [stamp, setStamp] = useState(0)
  const [renaming, setRenaming] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const save = useMutation({
    mutationFn: (body: AddedDiagramInput) => api.saveClassDiagram(spaceId, branchId, name, slug, body),
    onSuccess: (saved) => {
      void queryClient.invalidateQueries({ queryKey: ['classDiagrams', spaceId, branchId, name] })
      setRenaming(null)
      if (saved.slug !== slug) {
        onRenamed(saved.slug)
        return
      }
      queryClient.setQueryData(key, saved)
      queryClient.setQueryData([...key, 'diagram'], saved.diagram)
      setStamp((n) => n + 1)
    },
  })
  const remove = useMutation({
    mutationFn: () => api.deleteClassDiagram(spaceId, branchId, name, slug),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['classDiagrams', spaceId, branchId, name] })
      onDeleted()
    },
  })
  const diagram = stored.data
  const fetchDiagram = useMemo(() => () => api.getClassDiagram(spaceId, branchId, name, slug).then((d) => d.diagram), [spaceId, branchId, name, slug])
  // Les places seules (2edcc93e) ; le document rangé est mis à jour aussitôt, pour qu'un
  // geste du formulaire qui suit renvoie ces places-là.
  const saveLayout = (positions: DiagramPositions) =>
    api.saveClassDiagramLayout(spaceId, branchId, name, slug, positions).then((saved) => {
      queryClient.setQueryData(key, saved)
      queryClient.setQueryData([...key, 'diagram'], saved.diagram)
    })
  if (stored.error) return <ErrorList messages={failure(t, stored.error)} />
  if (!diagram) return <p className="muted">{t('loading')}</p>
  const doc = documentOf(diagram)
  const change = (patch: Partial<AddedDiagramInput>) => save.mutate({ ...doc, ...patch })
  const removeObject = (ref: DiagramDatasetRef) =>
    change({
      objects: doc.objects.filter((o) => !sameRef(o, ref)),
      // Ses liens propres partent avec lui (le serveur le ferait aussi).
      links: doc.links.filter((l) => !sameRef(l.from, ref) && !sameRef(l.to, ref)),
    })
  return (
    <div className="stack stack-tight">
      <div className="row">
        {renaming === null ? (
          <h3>{diagram.name}</h3>
        ) : (
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault()
              change({ name: renaming.trim() })
            }}
          >
            <input className="input" aria-label={t('addedDiagramNewName')} value={renaming} maxLength={120} onChange={(e) => setRenaming(e.target.value)} autoFocus />
            <button type="submit" className="btn btn-sm btn-primary" disabled={save.isPending || renaming.trim() === ''}>
              {t('addedDiagramRenameSave')}
            </button>
            <button type="button" className="btn btn-sm" onClick={() => setRenaming(null)}>
              {t('cancelEdit')}
            </button>
          </form>
        )}
        {canWrite && renaming === null ? (
          <>
            <button type="button" className="btn btn-sm" onClick={() => setRenaming(diagram.name)}>
              {t('addedDiagramRename')}
            </button>
            <button type="button" className="btn btn-sm" onClick={() => setConfirmDelete(true)}>
              {t('addedDiagramDelete')}
            </button>
          </>
        ) : null}
        <span className="muted small mono">{`domaines/${name}.${diagram.slug}.diagram.class.yaml`}</span>
      </div>
      {confirmDelete ? (
        <div className="banner row" role="alertdialog" aria-label={t('addedDiagramDelete')}>
          <span>{t('addedDiagramDeleteConfirm', { name: diagram.name })}</span>
          <button type="button" className="btn btn-sm" onClick={() => setConfirmDelete(false)}>
            {t('cancelEdit')}
          </button>
          <button type="button" className="btn btn-sm btn-primary" disabled={remove.isPending} onClick={() => remove.mutate()}>
            {t('addedDiagramDelete')}
          </button>
        </div>
      ) : null}
      <ErrorList messages={[...failure(t, save.error), ...failure(t, remove.error)]} />
      {!canWrite ? <p className="muted small">{t('addedDiagramReadOnly')}</p> : null}
      <ModelDiagramView
        key={slug}
        spaceId={spaceId}
        branchId={branchId}
        home={name}
        queryKey={[...key, 'diagram']}
        fetch={fetchDiagram}
        label={t('addedDiagramLabel', { name: diagram.name })}
        empty={canWrite ? t('addedDiagramEmpty') : t('addedDiagramEmptyReadOnly')}
        resetKey={stamp}
        saveLayout={canWrite ? saveLayout : undefined}
        expose={{ target: { kind: 'added', domain: name, slug }, name: diagram.name }}
      />
      <div className="added-diagram-panels">
        <section className="panel stack stack-tight">
          <h4>{t('addedDiagramObjects', { count: doc.objects.length })}</h4>
          <ul className="list-plain stack stack-tight">
            {doc.objects.map((o) => {
              const entity = diagram.diagram.entities.find((e) => e.key === refKey(o))
              return (
                <li key={refKey(o)} className="row">
                  {canWrite ? (
                    <button type="button" className="btn btn-sm" disabled={save.isPending} onClick={() => removeObject(o)} aria-label={t('addedDiagramRemoveNamed', { name: o.dataset })}>
                      {t('addedDiagramRemove')}
                    </button>
                  ) : null}
                  <RefLabel value={o} home={name} />
                  {entity && !entity.found ? <span className="badge badge-warn">{t('addedDiagramMissing')}</span> : null}
                </li>
              )
            })}
          </ul>
          {canWrite && list.data ? <ObjectPicker list={list.data} chosen={doc.objects} home={name} pending={save.isPending} onAdd={(ref) => change({ objects: [...doc.objects, { ...ref, position: null }] })} /> : null}
          <ErrorList messages={failure(t, list.error)} />
        </section>
        <section className="panel stack stack-tight">
          <h4>{t('addedDiagramLinks', { count: doc.links.length })}</h4>
          <p className="muted small">{t('addedDiagramLinksHint')}</p>
          <ul className="list-plain stack stack-tight">
            {doc.links.map((l, index) => (
              <li key={`${refKey(l.from)}>${refKey(l.to)}#${index}`} className="row">
                {canWrite ? (
                  <button type="button" className="btn btn-sm" disabled={save.isPending} onClick={() => change({ links: doc.links.filter((_, i) => i !== index) })} aria-label={t('addedDiagramRemoveLinkNamed', { from: l.from.dataset, to: l.to.dataset })}>
                    {t('addedDiagramRemove')}
                  </button>
                ) : null}
                <RefLabel value={l.from} home={name} /> → <RefLabel value={l.to} home={name} />
                {l.label ? <span className="muted small">« {l.label} »</span> : null}
              </li>
            ))}
          </ul>
          {canWrite && doc.objects.length > 0 ? <LinkForm objects={doc.objects} home={name} pending={save.isPending} onAdd={(link) => change({ links: [...doc.links, link] })} /> : null}
        </section>
      </div>
    </div>
  )
}

function NewDiagramForm({ spaceId, branchId, name, onCreated }: { spaceId: string; branchId: string; name: string; onCreated: (slug: string) => void }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [value, setValue] = useState('')
  const create = useMutation({
    mutationFn: () => api.createClassDiagram(spaceId, branchId, name, { name: value.trim() }),
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ['classDiagrams', spaceId, branchId, name] })
      setValue('')
      onCreated(created.slug)
    },
  })
  return (
    <form
      className="stack stack-tight"
      aria-label={t('addedDiagramNew')}
      onSubmit={(e) => {
        e.preventDefault()
        if (value.trim()) create.mutate()
      }}
    >
      <div className="row">
        <input className="input" aria-label={t('addedDiagramName')} placeholder={t('addedDiagramName')} value={value} maxLength={120} onChange={(e) => setValue(e.target.value)} />
        <button type="submit" className="btn btn-sm btn-primary" disabled={create.isPending || value.trim() === ''}>
          {t('addedDiagramNew')}
        </button>
      </div>
      <ErrorList messages={failure(t, create.error)} />
    </form>
  )
}

/** L'onglet « Diagramme » du domaine : choix du diagramme et diagramme choisi. */
export function DomainDiagrams({ spaceId, branchId, name }: { spaceId: string; branchId: string; name: string }) {
  const { t } = useTranslation()
  const can = useKindRights(spaceId)
  // Créer, modifier et supprimer un diagramme ajouté : « modifier » sur le type de
  // diagramme « classes » (ticket 6aee9bd6) ; sans lui, lecture seule.
  const canWrite = can(diagramKind(DIAGRAM_CLASSES), UPDATE)
  // Tracer, modifier et retirer une relation depuis le diagramme du domaine (ticket 9493835b)
  // ou d'un dataset (92480ae3) écrit le domaine : le droit de modifier les domaines, comme
  // l'onglet des datasets. Pas depuis un diagramme ajouté (il mêle plusieurs domaines).
  const canEditRelations = can(DOMAIN, UPDATE)
  const [search, setSearch] = useSearchParams()
  const dataset = search.get('dataset')
  const slug = search.get('diagramme')
  const go = (params: Record<string, string>) => setSearch({ vue: 'diagramme', ...params }, { replace: true })
  const list = useQuery({ queryKey: ['classDiagrams', spaceId, branchId, name], queryFn: () => api.listClassDiagrams(spaceId, branchId, name) })
  const diagrams = list.data?.diagrams ?? []
  return (
    <UnsavedProvider>
      <div className="domain-diagrams">
        <nav className="panel stack stack-tight domain-diagrams-nav" aria-label={t('addedDiagramsTitle')}>
          <h3>{t('addedDiagramsTitle')}</h3>
          <ul className="list-plain stack stack-tight">
            <li>
              <button type="button" className={`btn-link${!dataset && !slug ? ' active' : ''}`} aria-current={!dataset && !slug ? 'page' : undefined} onClick={() => go({})}>
                {t('addedDiagramWhole')}
              </button>
            </li>
            {dataset ? (
              <li>
                <button type="button" className="btn-link active" aria-current="page">
                  {t('domainDatasetDiagramOf', { name: dataset })}
                </button>
              </li>
            ) : null}
            {diagrams.map((d) => (
              <li key={d.slug}>
                <button type="button" className={`btn-link${slug === d.slug ? ' active' : ''}`} aria-current={slug === d.slug ? 'page' : undefined} onClick={() => go({ diagramme: d.slug })}>
                  {d.name}
                </button>{' '}
                <span className="muted small">{t('addedDiagramCount', { count: d.objects })}</span>
                {d.error ? <span className="badge badge-danger">{t('addedDiagramUnreadable')}</span> : null}
              </li>
            ))}
          </ul>
          {list.data && diagrams.length === 0 ? <p className="muted small">{t('addedDiagramNone')}</p> : null}
          <ErrorList messages={failure(t, list.error)} />
          {canWrite ? <NewDiagramForm spaceId={spaceId} branchId={branchId} name={name} onCreated={(created) => go({ diagramme: created })} /> : null}
        </nav>
        <div className="domain-diagrams-main">
          {dataset ? <DatasetDiagramView key={`dataset:${dataset}`} spaceId={spaceId} branchId={branchId} name={name} dataset={dataset} canWrite={canWrite} canEditRelations={canEditRelations} /> : null}
          {!dataset && slug ? (
            <AddedDiagramEditor key={`added:${slug}`} spaceId={spaceId} branchId={branchId} name={name} slug={slug} canWrite={canWrite} onRenamed={(next) => go({ diagramme: next })} onDeleted={() => go({})} />
          ) : null}
          {!dataset && !slug ? <DomainDiagramView key="whole" spaceId={spaceId} branchId={branchId} name={name} canWrite={canWrite} canEditRelations={canEditRelations} /> : null}
        </div>
      </div>
    </UnsavedProvider>
  )
}
