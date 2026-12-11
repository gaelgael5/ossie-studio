import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, sessionCapabilities } from '../apiClient'
import type { DiagramPositions, RawClassDiagramClass, RawExplorerMode } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ClassDiagram } from '../components/ClassDiagram'
import { ErrorList } from '../components/ErrorList'
import { downloadText } from '../components/downloadText'
import { refreshAfterDraftWrite } from '../draftRefresh'
import { errorMessages } from '../errors'
import { useSession } from '../hooks'
import { UnsavedProvider, useSaveShortcut, useSwitchGuard, useUnsaved } from '../referentiels/unsaved'
import { slugify } from '../slug'
import type { ClassItem, ClassSchemaResolver, UrbanClassElement } from '../urbanClass'
import { useRawViewsReadOnly } from './rawReadOnly'

// Explorateur raw : diagramme de classes de l'objet ouvert et de son voisinage (ticket docflow
// 3e4c5040, epic dfd37035). Le serveur l'écrit à la demande depuis l'index (mêmes objets, même
// profondeur, même plafond et mêmes droits que la vue graphe) ; chaque classe collectée est une
// boîte par référence (décision de Gael du 5 décembre 2026) dont le composant demande le
// schéma au délégué, ici `…/class-diagram/schema`. Un clic sur une classe ouvre l'objet, comme
// un clic dans la vue graphe. Les boîtes se déplacent (ticket 2edcc93e, critère 7) : le
// composant est en mode « host » (urban-class 1.1.0), il ne change rien d'autre que leur place.
// La sélection que le composant fait de la boîte qu'on vient de glisser n'ouvre pas l'objet.
//
// Mise en page (ticket d3011223, décisions de Gael du 11 décembre 2026) : qui peut collecter
// (`sources:collect`, comme les ancres de la vue « Application ») l'enregistre par « Enregistrer
// la mise en page » ou Ctrl+S, comme sur les diagrammes d'un domaine. Elle part dans le brouillon
// (`sources/<source>/views/<clé>.class.yaml`), par clé de boîte (`place`, stable d'une collecte à
// l'autre), et les autres la voient après publication. Le serveur la rejoue dans l'annexe : les
// boîtes connues gardent leur place, les nouvelles se placent seules, les disparues s'effacent.
// Sans ce droit, ou sur une source que la vue ne déclare pas, les boîtes se déplacent pour lire
// et rien ne s'enregistre. Changer de profondeur ou quitter le diagramme avec une mise en page non
// enregistrée pose la question.

interface Props {
  spaceId: string
  branchId: string
  mode: RawExplorerMode
  center: { slug: string; file: string }
  /** Ouvre l'objet d'une classe collectée (sélection, comme un clic dans le graphe). */
  onOpen: (cls: RawClassDiagramClass) => void
  /** Les paramètres de l'adresse qui désignent ce diagramme : en changer avec une mise en page
   *  non enregistrée, c'est le quitter (garde commune des modifications non enregistrées). */
  leaveParams?: readonly string[]
}

const DEPTHS = [1, 2, 3]

/** Les places des boîtes à l'écran, par clé de boîte (`place`), en entiers. */
export function rawLayoutOf(element: UrbanClassElement, classes: RawClassDiagramClass[]): DiagramPositions {
  const boxes = new Map(element.getModel().boxes.map((box) => [box.id, box.position]))
  const positions: DiagramPositions = {}
  for (const cls of classes) {
    const place = boxes.get(cls.id)
    if (cls.place && place) positions[cls.place] = { x: Math.round(place.x), y: Math.round(place.y) }
  }
  return positions
}

// La page des sources n'a pas de garde des modifications non enregistrées : le diagramme porte la
// sienne, active tant qu'il est affiché (comme les diagrammes ajoutés d'un domaine).
export function RawClassDiagram(props: Props) {
  return (
    <UnsavedProvider>
      <RawClassDiagramView {...props} />
    </UnsavedProvider>
  )
}

function RawClassDiagramView({ spaceId, branchId, mode, center, onOpen, leaveParams }: Props) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [depth, setDepth] = useState(1)
  const [notice, setNotice] = useState<string | null>(null)
  const element = useRef<UrbanClassElement | null>(null)
  // Mise en page (d3011223) : enregistrable par qui peut collecter, sur une source déclarée.
  const session = useSession()
  const readOnly = useRawViewsReadOnly()
  const canSave = !readOnly && sessionCapabilities(session.data).includes('sources:collect')
  const [moved, setMoved] = useState(false)
  // Nombre de déplacements : un déplacement fait pendant l'enregistrement reste à enregistrer.
  const moves = useRef(0)

  const diagram = useQuery({
    queryKey: ['rawClassDiagram', spaceId, branchId, mode, center.slug, center.file, depth],
    queryFn: () => api.getRawClassDiagram(spaceId, branchId, center.slug, mode, center.file, depth),
    staleTime: 30_000,
    retry: false,
  })
  const data = diagram.data
  const byId = useMemo(() => new Map((data?.classes ?? []).map((c) => [c.id, c])), [data])

  // Un autre objet au centre, ou un autre mode : un autre diagramme, rien à enregistrer.
  const shownKey = `${center.slug}/${center.file}/${mode}`
  const lastKey = useRef(shownKey)
  useEffect(() => {
    if (lastKey.current === shownKey) return
    lastKey.current = shownKey
    moves.current = 0
    setMoved(false)
  }, [shownKey])
  const save = useMutation({
    mutationFn: async () => {
      const current = element.current
      if (!current || !data) return moves.current
      const at = moves.current
      await api.saveRawClassLayout(spaceId, branchId, center.slug, center.file, rawLayoutOf(current, data.classes))
      return at
    },
    onSuccess: (at) => {
      if (at === moves.current) setMoved(false)
      // Le diagramme affiché porte déjà ces places ; la prochaine ouverture les relira.
      void queryClient.invalidateQueries({ queryKey: ['rawClassDiagram', spaceId, branchId], refetchType: 'none' })
      void refreshAfterDraftWrite(queryClient)
    },
  })
  const dirty = canSave && moved
  const title = data ? (byId.get(data.center)?.title ?? center.file) : center.file
  const unsavedId = `raw-class-layout:${center.slug}/${center.file}`
  useUnsaved(
    unsavedId,
    { label: t('rawClassDiagramLayoutLabel', { title }), dirty, saveable: true, leaveParams },
    () => save.mutateAsync(),
    () => setMoved(false),
  )
  useSaveShortcut(() => unsavedId)
  const { guard, dialog } = useSwitchGuard()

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

  return (
    <div className="raw-class-diagram">
      <p className="raw-graph-banner">{t('rawGraphBanner')}</p>
      <div className="raw-graph-controls">
        <label>
          {t('rawGraphDepth')}{' '}
          <select
            className="select"
            value={depth}
            onChange={(e) => {
              const next = Number(e.target.value)
              guard([unsavedId], () => setDepth(next))
            }}
          >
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
      {canSave ? (
        <div className="row">
          <BusyButton
            type="button"
            className="btn btn-sm btn-primary"
            busy={save.isPending}
            busyText={t('domainDiagramLayoutSaving')}
            disabled={!dirty || !data}
            onClick={() => save.mutate()}
          >
            {t('domainDiagramLayoutSave')}
          </BusyButton>
          {dirty ? (
            <span className="badge badge-warn">{t('domainDiagramLayoutChanged')}</span>
          ) : (
            <span className="muted small">{t('rawClassDiagramLayoutHint')}</span>
          )}
        </div>
      ) : null}
      {save.error ? <ErrorList messages={errorMessages(t, save.error)} /> : null}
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
          onChange={() => {
            moves.current += 1
            setMoved(true)
          }}
          onReady={(ready) => {
            element.current = ready
          }}
        />
      )}
      <p className="muted">{t(canSave ? 'rawClassDiagramHint' : 'rawClassDiagramHintReadOnly')}</p>
      {dialog}
    </div>
  )
}
