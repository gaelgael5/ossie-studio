import { useCallback, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { RawClassDiagramClass, RawExplorerMode } from '../apiClient'
import { ClassDiagram } from '../components/ClassDiagram'
import { ErrorList } from '../components/ErrorList'
import { downloadText } from '../components/downloadText'
import { errorMessages } from '../errors'
import { slugify } from '../slug'
import type { ClassItem, ClassSchemaResolver, UrbanClassElement } from '../urbanClass'

// Explorateur raw : diagramme de classes de l'objet ouvert et de son voisinage (ticket docflow
// 3e4c5040, epic dfd37035). Le serveur l'écrit à la demande depuis l'index (mêmes objets, même
// profondeur, même plafond et mêmes droits que la vue graphe) ; chaque classe collectée est une
// boîte par référence (décision de Gael du 5 décembre 2026) dont le composant demande le
// schéma au délégué, ici `…/class-diagram/schema`. Un clic sur une classe ouvre l'objet, comme
// un clic dans la vue graphe. Les boîtes se déplacent (ticket 2edcc93e, critère 7) : le
// composant est en mode « host » (urban-class 1.1.0), il ne change rien d'autre que leur place,
// et cette place n'est enregistrée nulle part — rouvrir redonne la mise en page générée. La
// sélection que le composant fait de la boîte qu'on vient de glisser n'ouvre pas l'objet.

interface Props {
  spaceId: string
  branchId: string
  mode: RawExplorerMode
  center: { slug: string; file: string }
  /** Ouvre l'objet d'une classe collectée (sélection, comme un clic dans le graphe). */
  onOpen: (cls: RawClassDiagramClass) => void
}

const DEPTHS = [1, 2, 3]

export function RawClassDiagram({ spaceId, branchId, mode, center, onOpen }: Props) {
  const { t } = useTranslation()
  const [depth, setDepth] = useState(1)
  const [notice, setNotice] = useState<string | null>(null)
  const element = useRef<UrbanClassElement | null>(null)

  const diagram = useQuery({
    queryKey: ['rawClassDiagram', spaceId, branchId, mode, center.slug, center.file, depth],
    queryFn: () => api.getRawClassDiagram(spaceId, branchId, center.slug, mode, center.file, depth),
    staleTime: 30_000,
    retry: false,
  })
  const data = diagram.data
  const byId = useMemo(() => new Map((data?.classes ?? []).map((c) => [c.id, c])), [data])

  // `reference.cle` = `<source>/<fichier>` (le fichier peut contenir des « / »).
  const resolver = useCallback<ClassSchemaResolver>(
    (reference) => {
      const at = reference.cle.indexOf('/')
      if (at <= 0) return Promise.reject(new Error(reference.cle))
      return api.getRawClassSchema(spaceId, branchId, reference.cle.slice(0, at), reference.cle.slice(at + 1))
    },
    [spaceId, branchId],
  )

  // Un clic sur une ligne d'attribut sélectionne le membre (`<boîte>#<rang>`) : il ouvre
  // l'objet de sa boîte, comme un clic sur le titre.
  const select = (items: ClassItem[], { afterMove }: { afterMove: boolean }) => {
    if (afterMove) return
    const found = items
      .filter((item) => item.kind === 'class' || item.kind === 'attribute' || item.kind === 'method')
      .map((item) => byId.get(item.kind === 'class' ? item.id : item.id.split('#')[0]))
      .find((c) => c !== undefined)
    if (!found) {
      setNotice(null)
      return
    }
    if (found.external) {
      setNotice(t('rawClassDiagramExternal', { title: found.title }))
      return
    }
    setNotice(null)
    onOpen(found)
  }

  const exportAs = async (format: 'mermaid' | 'svg') => {
    const current = element.current
    if (!current || !data) return
    const base = slugify(byId.get(data.center)?.title ?? '') || 'diagramme'
    try {
      if (format === 'svg') downloadText(`${base}.svg`, await current.exportSvg(), 'image/svg+xml')
      else downloadText(`${base}.mmd`, current.exportMermaid({ withIds: false }))
    } catch (e) {
      setNotice(t('rawClassDiagramExportFailed', { message: e instanceof Error ? e.message : String(e) }))
    }
  }

  const title = data ? (byId.get(data.center)?.title ?? center.file) : center.file
  return (
    <div className="raw-class-diagram">
      <p className="raw-graph-banner">{t('rawGraphBanner')}</p>
      <div className="raw-graph-controls">
        <label>
          {t('rawGraphDepth')}{' '}
          <select className="select" value={depth} onChange={(e) => setDepth(Number(e.target.value))}>
            {DEPTHS.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
        </label>
        <span className="raw-class-diagram-export" role="group" aria-label={t('rawClassDiagramExport')}>
          {t('rawClassDiagramExport')}{' '}
          <button type="button" className="btn btn-sm" disabled={!data} onClick={() => void exportAs('mermaid')}>
            {t('rawClassDiagramExportMermaid')}
          </button>{' '}
          <button type="button" className="btn btn-sm" disabled={!data} onClick={() => void exportAs('svg')}>
            {t('rawClassDiagramExportSvg')}
          </button>
        </span>
      </div>
      {data?.truncated ? (
        <p className="banner" role="status">
          {t('rawClassDiagramTruncated', { count: data.classes.length })}
        </p>
      ) : null}
      {notice ? (
        <p className="muted" role="status">
          {notice}
        </p>
      ) : null}
      {diagram.isLoading ? (
        <div className="panel" aria-busy="true">
          <span className="spinner" aria-hidden="true" /> {t('rawLoading')}
        </div>
      ) : diagram.error || !data ? (
        <ErrorList messages={errorMessages(t, diagram.error)} />
      ) : (
        <ClassDiagram
          mermaid={data.mermaid}
          extend={data.extend}
          label={t('rawClassDiagramLabel', { title })}
          readOnly={false}
          resolver={resolver}
          onSelect={select}
          onReady={(ready) => {
            element.current = ready
          }}
        />
      )}
      <p className="muted">{t('rawClassDiagramHint')}</p>
    </div>
  )
}
