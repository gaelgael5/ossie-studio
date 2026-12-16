import { useImperativeHandle, useState } from 'react'
import type { Ref } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { SnapshotGenre, SnapshotItem } from '../apiClient'
import { IconButton } from '../components/IconButton'
import { withShortcut } from '../components/shortcuts'
import { ExposeDialog, snapshotsKey } from './ExposeDialog'
import { SnapshotListDialog } from './SnapshotListDialog'

// Le bouton « Exposer sur un site tiers » de l'écran d'un diagramme (ticket 713ea657). Il
// n'apparaît qu'à qui a le droit « Diagrammes : exposer » sur l'espace, et pour un diagramme
// de datasets celui de modifier les domaines (ticket d3278ec4) : le serveur le dit
// (`can_expose`) et refuse la création, le recadrage et la suppression sans lui. Un document sans version publiée ne s'expose
// pas encore : le cliché montre la version publiée, le bouton dit pourquoi il est inactif.
//
// À côté, « Clichés exposés (N) » ouvre la liste des clichés du document (ticket 9ad67d49) :
// pour qui peut exposer, toujours (une liste vide dit qu'il n'y en a pas) ; pour qui lit
// seulement, dès qu'il y a un cliché, en lecture seule avec « Copier le lien ». Recadrer
// depuis la liste rouvre le cadre sur les paramètres du cliché, puis revient à la liste.

/** Ce que la page peut demander au bouton : ses deux gestes, pour les raccourcis clavier
 * (ticket fe227f74). Chacun ne fait rien quand le bouton correspondant est absent ou grisé. */
export interface ExposeControls {
  expose: () => void
  openList: () => void
  /** Le bouton « Exposer » est là et utilisable. */
  canExpose: () => boolean
}

export function ExposeButton({
  spaceId,
  branchId,
  genre,
  docKey,
  name,
  currentView,
  icons = false,
  controls,
  exposeShortcut,
  listShortcut,
}: {
  spaceId: string
  branchId: string
  genre: SnapshotGenre
  docKey: string
  name: string
  /** La vue affichée dans l'éditeur, lue à l'ouverture du cadre. */
  currentView?: () => string | undefined
  /** Les boutons en icônes (page d'un modèle, ticket fe227f74) ; le nom accessible ne change pas,
   * le nombre de clichés se lit sur une pastille. */
  icons?: boolean
  /** Les gestes, pour la page qui porte les raccourcis. */
  controls?: Ref<ExposeControls>
  /** Le texte des raccourcis, ajouté aux infobulles. */
  exposeShortcut?: string
  listShortcut?: string
}) {
  const { t } = useTranslation()
  const [opened, setOpened] = useState<{ view?: string; existing?: SnapshotItem } | null>(null)
  const [listing, setListing] = useState(false)
  const list = useQuery({
    queryKey: snapshotsKey(spaceId, branchId, genre, docKey),
    queryFn: () => api.listSnapshots(spaceId, branchId, genre, docKey),
  })
  const data = list.data
  const usable = Boolean(data && Array.isArray(data.items) && data.can_expose && data.published)
  useImperativeHandle(controls, () => ({
    expose: () => {
      if (usable) setOpened({ view: currentView?.() })
    },
    openList: () => {
      if (data && Array.isArray(data.items) && (data.can_expose || data.items.length > 0)) setListing(true)
    },
    canExpose: () => usable,
  }))
  if (!data) return null
  // Une réponse inattendue ne casse pas l'écran du diagramme : pas de liste, pas de bouton.
  const count = Array.isArray(data.items) ? data.items.length : 0
  if (!data.can_expose && count === 0) return null
  const unpublished = !data.published
  return (
    <>
      {data.can_expose ? (
        icons ? (
          <IconButton
            icon="share"
            label={t('snapshotExpose')}
            tooltip={unpublished ? t('snapshotUnpublished') : withShortcut(t('snapshotExpose'), exposeShortcut)}
            disabled={unpublished}
            onClick={() => setOpened({ view: currentView?.() })}
          />
        ) : (
          <button
            type="button"
            className="btn"
            disabled={unpublished}
            title={unpublished ? t('snapshotUnpublished') : undefined}
            onClick={() => setOpened({ view: currentView?.() })}
          >
            {t('snapshotExpose')}
          </button>
        )
      ) : null}
      {icons ? (
        <span className="btn-icon-wrap">
          <IconButton
            icon="snapshots"
            label={t('snapshotListOpen', { count })}
            tooltip={withShortcut(t('snapshotListOpen', { count }), listShortcut)}
            onClick={() => setListing(true)}
          />
          {count > 0 ? (
            <span className="btn-icon-badge" aria-hidden="true">
              {count}
            </span>
          ) : null}
        </span>
      ) : (
        <button type="button" className="btn" onClick={() => setListing(true)}>
          {t('snapshotListOpen', { count })}
        </button>
      )}
      {listing && !opened ? (
        <SnapshotListDialog
          spaceId={spaceId}
          branchId={branchId}
          genre={genre}
          docKey={docKey}
          name={name}
          list={data}
          onReframe={(item) => setOpened({ existing: item })}
          onClose={() => setListing(false)}
        />
      ) : null}
      {opened ? (
        <ExposeDialog
          spaceId={spaceId}
          branchId={branchId}
          genre={genre}
          docKey={docKey}
          name={name}
          list={data}
          initialView={opened.view}
          existing={opened.existing}
          onClose={() => setOpened(null)}
        />
      ) : null}
    </>
  )
}
