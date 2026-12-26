import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { SnapshotGenre, SnapshotItem, SnapshotList } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { refreshAfterDraftWrite } from '../draftRefresh'
import { BusyButton } from '../components/BusyButton'
import { CopyButton } from '../components/CopyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import {
  displayScale,
  drawingPlacement,
  imageSize,
  initialFrame,
  pan,
  parseViewBox,
  presetFrame,
  rasterize as rasterizeSvg,
  resize,
  snapshotImage,
  zoomBy,
} from './snapshotFrame'
import type { Edge, Frame, FrameLimits, FrameSize } from './snapshotFrame'
import { documentDrawing } from './snapshotSources'
import type { DrawFn, Drawing } from './snapshotSources'

// Le cadre d'un cliché (epic be2785a7, ticket 713ea657). La personne voit le dessin de la version
// publiée du document sous un cadre fixe au centre de la scène : elle glisse le dessin pour le
// centrer, zoome (molette, boutons, clavier), tire les bords du cadre pour le redimensionner
// (sans ratio imposé), ou prend une des tailles proposées à côté, qui centre le cadre sur le
// centre de gravité du dessin. Elle choisit PNG ou SVG et prend le cliché : l'image est calculée
// ici, dans son navigateur, envoyée au serveur, et le lien à copier s'affiche.
//
// Recadrer (ticket 9ad67d49) : la même fenêtre s'ouvre sur les paramètres enregistrés du cliché
// (vue, cadre) ; le format est celui du lien et ne change pas ; le cliché repris garde son GUID,
// donc son lien.

export const snapshotsKey = (spaceId: string, branchId: string, genre: SnapshotGenre, key: string) =>
  ['snapshots', spaceId, branchId, genre, key] as const

/** Taille de la scène quand elle ne se mesure pas (rendu hors page, tests). */
const STAGE_FALLBACK: FrameSize = { width: 900, height: 560 }
const STAGE_PADDING = 24
const ZOOM_STEP = 1.2
const PAN_STEP = 20
const EDGES: Edge[] = ['top', 'right', 'bottom', 'left', 'top-left', 'top-right', 'bottom-right', 'bottom-left']

type Format = 'png' | 'svg'

/** Le dessin montré, et la vue demandée qui n'est pas dans la version publiée (ticket G7). */
type Shown = Drawing & { missing?: string }

/** La vue demandée n'existe pas dans la version publiée (`EXPORT_VIEW_UNKNOWN` du composant). */
function isViewUnknown(error: unknown): boolean {
  return error instanceof ApiRequestError && error.body.error === 'export_view_unknown'
}

/** Le dessin de la vue demandée ; si elle n'est pas dans la version publiée (une vue ajoutée
 * dans le brouillon, ou retirée depuis le cliché), celui de la vue par défaut de la version
 * publiée, qui donne la liste des vues à choisir (ticket G7). Toute autre erreur est montrée. */
async function drawOrFallback(produce: DrawFn, view: string | undefined): Promise<Shown> {
  try {
    return await produce(view)
  } catch (error) {
    if (!view || !isViewUnknown(error)) throw error
    return { ...(await produce(undefined)), missing: view }
  }
}

interface Gesture {
  kind: 'pan' | Edge
  x: number
  y: number
  frame: Frame
  k: number
}

export function ExposeDialog({
  spaceId,
  branchId,
  genre,
  docKey,
  name,
  list,
  initialView,
  existing,
  draw,
  rasterize = rasterizeSvg,
  onClose,
}: {
  spaceId: string
  branchId: string
  genre: SnapshotGenre
  docKey: string
  name: string
  list: SnapshotList
  /** La vue affichée dans l'éditeur : celle que l'on cadre d'abord. */
  initialView?: string
  /** Le cliché à recadrer (ticket 9ad67d49) ; absent, un nouveau cliché. */
  existing?: SnapshotItem
  /** Produit le dessin (injecté par les tests ; sinon le composant du genre). */
  draw?: DrawFn
  rasterize?: (svg: string, size: FrameSize) => Promise<Blob>
  onClose: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const settings = list.frame
  const limits: FrameLimits = { min: settings.min, max: settings.max, zoomMin: settings.zoom_min, zoomMax: settings.zoom_max }
  const firstSize = settings.presets[0] ?? { width: 800, height: 600 }
  const produce = useMemo<DrawFn>(
    () => draw ?? documentDrawing(genre, { spaceId, branchId, key: docKey }, 'published'),
    [draw, genre, spaceId, branchId, docKey],
  )
  const [view, setView] = useState<string | undefined>(existing?.view ?? initialView)
  // Recadrer : le cadre enregistré vaut pour sa vue, tant que la personne n'en change pas.
  const viewChanged = useRef(false)
  const drawing = useQuery({
    queryKey: ['snapshot-drawing', spaceId, branchId, genre, docKey, list.fingerprint, view ?? ''],
    queryFn: () => drawOrFallback(produce, view),
    staleTime: Infinity,
    retry: false,
  })
  const box = useMemo(() => (drawing.data ? parseViewBox(drawing.data.svg) : null), [drawing.data])
  const [frame, setFrame] = useState<Frame | null>(null)
  const [format, setFormat] = useState<Format>(existing?.format ?? 'png')
  const [created, setCreated] = useState<SnapshotItem | null>(null)

  // Un dessin neuf (ouverture, autre vue) : le cadre reprend la première taille, tout visible ;
  // pour un recadrage, le cadre enregistré tant que la vue est la sienne.
  useEffect(() => {
    if (!box) return
    const saved = existing?.frame
    const ownView = (drawing.data?.view ?? null) === (existing?.view ?? null)
    setFrame(saved && ownView && !viewChanged.current ? saved : initialFrame(box, firstSize, limits))
    // Les réglages du serveur ne changent pas pendant la fenêtre : seul le dessin compte.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [box])

  // Le dessin montré sous le cadre : une adresse `data:`, rien à libérer.
  const imageUrl = useMemo(
    () => (drawing.data ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(drawing.data.svg)}` : null),
    [drawing.data],
  )

  // La scène : sa taille mesurée, pour l'échelle d'affichage d'un grand cadre.
  const stageRef = useRef<HTMLDivElement | null>(null)
  const [stage, setStage] = useState<FrameSize>(STAGE_FALLBACK)
  useLayoutEffect(() => {
    const element = stageRef.current
    if (!element) return
    const measure = () => {
      const { clientWidth: width, clientHeight: height } = element
      setStage(width > 0 && height > 0 ? { width, height } : STAGE_FALLBACK)
    }
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])
  const k = frame ? displayScale(frame, stage, STAGE_PADDING) : 1

  // La molette zoome autour du centre du cadre ; écouteur non passif pour garder la page fixe.
  useEffect(() => {
    const element = stageRef.current
    if (!element) return
    const onWheel = (event: WheelEvent) => {
      event.preventDefault()
      setFrame((current) => (current ? zoomBy(current, Math.exp(-event.deltaY * 0.0015), limits) : current))
    }
    element.addEventListener('wheel', onWheel, { passive: false })
    return () => element.removeEventListener('wheel', onWheel)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const gesture = useRef<Gesture | null>(null)
  const start = (kind: Gesture['kind']) => (event: ReactPointerEvent<HTMLElement>) => {
    if (!frame || event.button !== 0) return
    event.preventDefault()
    event.stopPropagation()
    event.currentTarget.setPointerCapture?.(event.pointerId)
    gesture.current = { kind, x: event.clientX, y: event.clientY, frame, k }
  }
  const move = (event: ReactPointerEvent<HTMLElement>) => {
    const g = gesture.current
    if (!g) return
    const dx = event.clientX - g.x
    const dy = event.clientY - g.y
    setFrame(g.kind === 'pan' ? pan(g.frame, dx, dy, g.k) : resize(g.frame, g.kind, dx, dy, g.k, limits))
  }
  const end = () => {
    gesture.current = null
  }
  const onKey = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (!frame) return
    const step: Record<string, [number, number]> = {
      ArrowLeft: [PAN_STEP, 0],
      ArrowRight: [-PAN_STEP, 0],
      ArrowUp: [0, PAN_STEP],
      ArrowDown: [0, -PAN_STEP],
    }
    const delta = step[event.key]
    if (delta) setFrame(pan(frame, delta[0], delta[1], k))
    else if (event.key === '+' || event.key === '=') setFrame(zoomBy(frame, ZOOM_STEP, limits))
    else if (event.key === '-') setFrame(zoomBy(frame, 1 / ZOOM_STEP, limits))
    else return
    event.preventDefault()
  }

  const take = useMutation({
    mutationFn: async () => {
      if (!drawing.data || !frame || !list.fingerprint) throw new Error('snapshot')
      const image = await snapshotImage(drawing.data.svg, frame, settings.scale, format, rasterize)
      const sent = { view: drawing.data.view, format, frame, fingerprint: list.fingerprint, image }
      if (existing) return api.reframeSnapshot(spaceId, branchId, existing.id, sent)
      return api.createSnapshot(spaceId, branchId, { ...sent, genre, key: docKey })
    },
    onSuccess: (item) => {
      setCreated(item)
      // La prise écrit le pointeur dans le brouillon : son compteur se relit aussi. Un
      // recadrage retire l'image recalculée pour la publication (ticket 417b9411).
      void refreshAfterDraftWrite(queryClient, ['snapshots', 'snapshot-sync', 'readiness'])
    },
  })

  const title = existing ? t('snapshotReframeTitle', { name }) : t('snapshotDialogTitle', { name })
  const placement = box && frame ? drawingPlacement(box, frame, k, stage) : null
  const shown = frame ? { width: frame.width * k, height: frame.height * k } : null
  const size = frame ? imageSize(frame, settings.scale) : null
  const link = created?.path ? `${window.location.origin}${created.path}` : ''
  const views = drawing.data?.views ?? []
  const errors = [
    ...(drawing.error ? errorMessages(t, drawing.error) : []),
    ...(drawing.data && !box ? [t('snapshotDrawingUnreadable')] : []),
    ...(take.error ? errorMessages(t, take.error) : []),
  ]

  return (
    <div role="dialog" aria-label={title} className="dialog-backdrop">
      <div className="panel dialog-panel stack snapshot-dialog">
        <div className="row dialog-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        {list.draft_changed ? <p className="muted small">{t('snapshotDraftChanged')}</p> : null}
        {drawing.data?.missing ? (
          <p className="muted small">
            {t('snapshotViewNotPublished', { view: drawing.data.missing })}
          </p>
        ) : null}
        <p className="muted small">{t('snapshotHelp')}</p>
        <ErrorList messages={errors} />
        <div className="snapshot-body">
          <div
            ref={stageRef}
            className="snapshot-stage"
            role="application"
            aria-label={t('snapshotStage')}
            tabIndex={0}
            onPointerDown={start('pan')}
            onPointerMove={move}
            onPointerUp={end}
            onPointerCancel={end}
            onKeyDown={onKey}
          >
            {drawing.isLoading ? <p className="muted snapshot-loading">{t('snapshotLoading')}</p> : null}
            {imageUrl && placement ? (
              <img
                className="snapshot-drawing"
                src={imageUrl}
                alt=""
                draggable={false}
                style={{ left: placement.left, top: placement.top, width: placement.width, height: placement.height }}
              />
            ) : null}
            {shown ? (
              <div
                className="snapshot-frame"
                style={{
                  width: shown.width,
                  height: shown.height,
                  left: (stage.width - shown.width) / 2,
                  top: (stage.height - shown.height) / 2,
                }}
              >
                {EDGES.map((edge) => (
                  <span
                    key={edge}
                    className={`snapshot-handle snapshot-handle-${edge}`}
                    aria-hidden="true"
                    onPointerDown={start(edge)}
                    onPointerMove={move}
                    onPointerUp={end}
                    onPointerCancel={end}
                  />
                ))}
              </div>
            ) : null}
          </div>
          <aside className="stack snapshot-side">
            <div className="stack-tight">
              <span className="field-label">{t('snapshotSizes')}</span>
              <div className="row snapshot-presets">
                {settings.presets.map((preset) => (
                  <button
                    key={`${preset.width}x${preset.height}`}
                    type="button"
                    className="btn btn-sm"
                    disabled={!frame || !box}
                    onClick={() => frame && box && setFrame(presetFrame(frame, box, preset))}
                  >
                    {t('snapshotPreset', preset)}
                  </button>
                ))}
              </div>
              {frame && size ? (
                <p className="muted small" role="status">
                  {t('snapshotFrameSize', {
                    width: frame.width,
                    height: frame.height,
                    imageWidth: size.width,
                    imageHeight: size.height,
                  })}
                </p>
              ) : null}
            </div>
            <div className="row snapshot-zoom">
              <span className="field-label">{t('snapshotZoom')}</span>
              <button type="button" className="btn btn-sm" aria-label={t('snapshotZoomOut')} disabled={!frame} onClick={() => frame && setFrame(zoomBy(frame, 1 / ZOOM_STEP, limits))}>
                −
              </button>
              <span className="mono small">{frame ? t('snapshotZoomValue', { percent: Math.round(frame.zoom * 100) }) : '—'}</span>
              <button type="button" className="btn btn-sm" aria-label={t('snapshotZoomIn')} disabled={!frame} onClick={() => frame && setFrame(zoomBy(frame, ZOOM_STEP, limits))}>
                +
              </button>
            </div>
            {views.length > 1 ? (
              <label className="field">
                <span className="field-label">{t('snapshotView')}</span>
                <select
                  className="select"
                  value={drawing.data?.view ?? view ?? ''}
                  onChange={(e) => {
                    viewChanged.current = true
                    setView(e.target.value)
                  }}
                >
                  {views.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.name || v.id}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <fieldset className="snapshot-formats">
              <legend className="field-label">{t('snapshotFormat')}</legend>
              {list.formats.map((f) => (
                <label key={f} className="snapshot-format-option">
                  <input
                    type="radio"
                    name="snapshot-format"
                    value={f}
                    checked={format === f}
                    disabled={Boolean(existing)}
                    onChange={() => setFormat(f)}
                  />
                  {t(`snapshotFormat_${f}`)}
                </label>
              ))}
              {existing ? <p className="muted small">{t('snapshotFormatLocked')}</p> : null}
            </fieldset>
            <BusyButton
              type="button"
              className="btn btn-primary"
              busy={take.isPending}
              busyText={t('snapshotTakeBusy')}
              disabled={!frame || !box || !list.fingerprint}
              onClick={() => take.mutate()}
            >
              {existing ? t('snapshotReframeTake') : t('snapshotTake')}
            </BusyButton>
            {link ? (
              <div className="stack-tight snapshot-result">
                <span className="field-label">{t('snapshotLink')}</span>
                <input className="input mono" readOnly value={link} aria-label={t('snapshotLink')} onFocus={(e) => e.currentTarget.select()} />
                <div className="row">
                  <CopyButton text={link} button label={t('snapshotCopyLink')} />
                  <a className="btn btn-sm" href={link} target="_blank" rel="noreferrer">
                    {t('snapshotOpen')}
                  </a>
                </div>
                <p className="muted small">{existing ? t('snapshotReframed') : t('snapshotLinkHelp')}</p>
              </div>
            ) : null}
          </aside>
        </div>
      </div>
    </div>
  )
}
