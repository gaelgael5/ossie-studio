import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { SnapshotGenre, SnapshotSyncItem } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { rasterize as rasterizeSvg, snapshotImage } from './snapshotFrame'
import type { FrameSize } from './snapshotFrame'
import { documentDrawing } from './snapshotSources'
import type { At, DrawFn } from './snapshotSources'

// Les clichés que la publication du brouillon concerne (ticket 417b9411), dans l'esprit de la
// section « Impacts » : une image exposée sur un site tiers dont le document a changé bloque
// la publication tant qu'elle n'est pas recalculée. « Resynchroniser » la recalcule dans le
// navigateur, sur le contenu qui va être publié, avec les paramètres de son index (vue, cadre,
// format) ; elle attend alors la fusion, et la nouvelle image se montre à la demande. Le lien
// ne change pas. Un document supprimé : son lien est listé, il disparaîtra à la fusion. La
// même section sert au relecteur, dans sa vue « base + branche ».

export function snapshotSyncKey(spaceId: string, branchId: string) {
  return ['snapshot-sync', spaceId, branchId]
}

function draftDrawing(genre: SnapshotGenre, at: At): DrawFn {
  return documentDrawing(genre, at, 'merged')
}

export function SnapshotSyncSection({
  spaceId,
  branchId,
  id,
  drawingFor = draftDrawing,
  rasterize = rasterizeSvg,
}: {
  spaceId: string
  branchId: string
  /** Pour y mener par un lien. */
  id?: string
  /** Pour les tests : le dessin d'un document ; par défaut son composant, sur le brouillon. */
  drawingFor?: (genre: SnapshotGenre, at: At) => DrawFn
  rasterize?: (svg: string, size: FrameSize) => Promise<Blob>
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [shown, setShown] = useState<Set<string>>(new Set())
  const [messages, setMessages] = useState<string[]>([])
  const sync = useQuery({
    queryKey: snapshotSyncKey(spaceId, branchId),
    queryFn: () => api.draftSnapshots(spaceId, branchId),
  })
  const resync = useMutation({
    mutationFn: async (items: SnapshotSyncItem[]) => {
      const scale = sync.data?.scale ?? 2
      // Un document se charge une fois pour tous ses clichés.
      const drawings = new Map<string, DrawFn>()
      const done: string[] = []
      for (const item of items) {
        if (!item.fingerprint) continue
        const document = `${item.genre}/${item.key}`
        let draw = drawings.get(document)
        if (!draw) {
          draw = drawingFor(item.genre, { spaceId, branchId, key: item.key })
          drawings.set(document, draw)
        }
        const drawing = await draw(item.view ?? undefined)
        const image = await snapshotImage(drawing.svg, item.frame, scale, item.format, rasterize)
        await api.resyncSnapshot(spaceId, branchId, item.id, item.fingerprint, image, item.format)
        done.push(item.id)
      }
      return done
    },
    onSuccess: (done) => {
      setMessages([])
      // Le système propose d'afficher les images recalculées (décision de Gael).
      setShown(new Set(done))
    },
    onError: (err) => setMessages(errorMessages(t, err)),
    // Ce qui bloque la publication (ou la fusion, pour le relecteur) se relit.
    onSettled: () =>
      Promise.all(
        ['snapshot-sync', 'readiness', 'publication-state', 'publication-queue'].map((key) =>
          queryClient.invalidateQueries({ queryKey: [key, spaceId, branchId] }),
        ),
      ),
  })

  const items = sync.data?.items ?? []
  if (items.length === 0) return null
  const stale = items.filter((i) => i.state === 'stale')
  const toggle = (id: string) =>
    setShown((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  return (
    <section id={id} className="stack stack-tight" aria-label={t('snapshotSyncTitle')}>
      <p className="panel-label">{t('snapshotSyncTitle')}</p>
      <p className="muted small">{t('snapshotSyncIntro')}</p>
      <ErrorList messages={messages} />
      <ul className="list-plain stack stack-tight">
        {items.map((item) => (
          <li key={item.id} className="stack stack-tight">
            <div className="row">
              <code>{item.document}</code>
              <span className="muted small">
                {t('snapshotSyncParams', { format: item.format.toUpperCase(), view: item.view ?? '—' })}
              </span>
              <span className={item.state === 'synced' ? 'text-ok' : 'text-warn'}>{t(`snapshotSyncState_${item.state}`)}</span>
              {item.state === 'synced' ? (
                <button type="button" className="btn btn-sm" aria-expanded={shown.has(item.id)} onClick={() => toggle(item.id)}>
                  {t(shown.has(item.id) ? 'snapshotSyncHide' : 'snapshotSyncShow')}
                </button>
              ) : null}
            </div>
            {item.state === 'removed' ? <span className="mono small">{`${window.location.origin}${item.path}`}</span> : null}
            {item.state === 'synced' && item.fingerprint && shown.has(item.id) ? (
              <img
                className="snapshot-sync-preview"
                src={api.snapshotImageUrl(spaceId, branchId, item.id, item.fingerprint)}
                alt={t('snapshotSyncPreviewAlt', { document: item.document })}
              />
            ) : null}
          </li>
        ))}
      </ul>
      {stale.length > 0 ? (
        <div>
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={resync.isPending}
            busyText={t('snapshotSyncRunning')}
            onClick={() => resync.mutate(stale)}
          >
            {t('snapshotSyncRun', { count: stale.length })}
          </BusyButton>
        </div>
      ) : null}
    </section>
  )
}
